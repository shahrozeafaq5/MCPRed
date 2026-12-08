"""Bounded MCP client tests using fake stdio sessions, never subprocesses."""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from mcp.types import Tool

from discovery import client


def tool(name):
    return Tool(
        name=name,
        description=f"Tool {name}",
        inputSchema={"type": "object", "properties": {"value": {"type": "string"}}},
    )


class FakeSession:
    def __init__(self, pages=None, *, initialize_error=None, page_error=None,
                 initialize_wait=False, page_wait=False):
        self.pages = list(pages or [])
        self.initialize_error = initialize_error
        self.page_error = page_error
        self.initialize_wait = initialize_wait
        self.page_wait = page_wait
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def initialize(self):
        if self.initialize_wait:
            await asyncio.Event().wait()
        if self.initialize_error:
            raise self.initialize_error
        return type("Init", (), {
            "serverInfo": type("ServerInfo", (), {"name": "fake", "version": "1"})(),
            "protocolVersion": "2025-03-26",
        })()

    async def list_tools(self, *, cursor=None):
        self.calls.append(cursor)
        if self.page_wait:
            await asyncio.Event().wait()
        if self.page_error:
            raise self.page_error
        return self.pages.pop(0)


class FakeStdio:
    def __init__(self):
        self.entered = False

    async def __aenter__(self):
        self.entered = True
        return "read", "write"

    async def __aexit__(self, *_args):
        return False


class DiscoveryClientTests(unittest.TestCase):
    def run_client(self, fake_session, **kwargs):
        stdio = FakeStdio()
        with patch.object(client, "stdio_client", return_value=stdio), \
             patch.object(client, "ClientSession", return_value=fake_session):
            result = asyncio.run(client.discover_tools(**kwargs))
        self.assertTrue(stdio.entered)
        return result

    @staticmethod
    def page(names, next_cursor=None):
        return type("Page", (), {"tools": [tool(name) for name in names], "nextCursor": next_cursor})()

    def test_paginates_to_completion_and_profiles_tools(self):
        session = FakeSession([self.page(["alpha"], "next"), self.page(["beta"])])
        result = self.run_client(session)
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["limitations"], [])
        self.assertEqual(result["tool_count"], 2)
        self.assertEqual([item["name"] for item in result["tools"]], ["alpha", "beta"])
        self.assertIn("parameter_semantics", result["tools"][0])
        self.assertEqual(session.calls, [None, "next"])

    def test_duplicate_names_and_repeated_cursors_produce_partial_unique_results(self):
        duplicate = FakeSession([self.page(["same"], "next"), self.page(["same", "later"])])
        result = self.run_client(duplicate)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["tool_count"], 1)
        self.assertEqual(result["limitations"], [{"code": "duplicate_tool_name"}])

        repeated = FakeSession([self.page(["one"], "again"), self.page(["two"], "again")])
        result = self.run_client(repeated)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["limitations"], [{"code": "repeated_cursor"}])
        self.assertEqual(result["tool_count"], 2)

    def test_page_and_tool_bounds_return_partial_coverage(self):
        page_limited = FakeSession([self.page(["one"], "next")])
        result = self.run_client(page_limited, max_pages=1)
        self.assertEqual(result["limitations"], [{"code": "page_limit"}])
        self.assertEqual(result["status"], "partial")

        tool_limited = FakeSession([self.page(["one", "two"])])
        result = self.run_client(tool_limited, max_tools=1)
        self.assertEqual(result["limitations"], [{"code": "tool_limit"}])
        self.assertEqual(result["tool_count"], 1)

    def test_pre_initialization_errors_are_typed_and_after_init_errors_are_partial(self):
        with self.assertRaises(client.DiscoveryProtocolError):
            self.run_client(FakeSession(initialize_error=RuntimeError("secret detail")))
        with self.assertRaises(client.DiscoveryTimeoutError):
            self.run_client(FakeSession(initialize_wait=True), timeout_seconds=0.01)

        partial = self.run_client(FakeSession([self.page([])], page_error=RuntimeError("private")))
        self.assertEqual(partial["status"], "partial")
        self.assertEqual(partial["limitations"], [{"code": "protocol_failure"}])
        self.assertEqual(partial["tool_count"], 0)

    def test_post_initialization_timeout_is_partial_and_cancellation_propagates(self):
        partial = self.run_client(FakeSession(page_wait=True), timeout_seconds=0.01)
        self.assertEqual(partial["status"], "partial")
        self.assertEqual(partial["limitations"], [{"code": "timeout"}])

        async def cancel_discovery():
            task = asyncio.create_task(client.discover_tools(timeout_seconds=10))
            await asyncio.sleep(0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        fake_session = FakeSession(page_wait=True)
        stdio = FakeStdio()
        with patch.object(client, "stdio_client", return_value=stdio), \
             patch.object(client, "ClientSession", return_value=fake_session):
            asyncio.run(cancel_discovery())

    def test_argument_bounds_are_validated_before_starting_stdio(self):
        for kwargs in (
            {"timeout_seconds": 0}, {"timeout_seconds": 61},
            {"max_pages": 0}, {"max_pages": 101},
            {"max_tools": 0}, {"max_tools": 10001},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                asyncio.run(client.discover_tools(**kwargs))


if __name__ == "__main__":
    unittest.main()
