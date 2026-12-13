"""Bounded MCP client tests, including controlled subprocess cleanup."""
import asyncio
import os
import tempfile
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


    def test_cancellation_at_collection_cleanup_is_not_success(self):
        async def exercise():
            parent = asyncio.current_task()

            @asynccontextmanager
            async def cancelling_stdio(_params, **_kwargs):
                try:
                    yield "read", "write"
                finally:
                    # Queue cancellation just as collection finishes.
                    parent.cancel()

            session = FakeSession([self.page(["one"])])
            with patch.object(client, "stdio_client", cancelling_stdio), \
                 patch.object(client, "ClientSession", return_value=session):
                return await client.discover_tools()

        async def run():
            task = asyncio.create_task(exercise())
            with self.assertRaises(asyncio.CancelledError):
                await task

        asyncio.run(run())

    @staticmethod
    def _pid_running(pid):
        # os.kill(pid, 0) is not a safe liveness probe on Windows.
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel.OpenProcess.restype = wintypes.HANDLE
            kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            kernel.WaitForSingleObject.restype = wintypes.DWORD
            kernel.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel.CloseHandle.restype = wintypes.BOOL
            handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
            if not handle:
                error = ctypes.get_last_error()
                if error == 87:  # ERROR_INVALID_PARAMETER: no such PID
                    return False
                raise ctypes.WinError(error)
            try:
                status = kernel.WaitForSingleObject(handle, 0)
                if status == 0:  # WAIT_OBJECT_0: exited
                    return False
                if status == 258:  # WAIT_TIMEOUT: still running
                    return True
                raise ctypes.WinError(ctypes.get_last_error())
            finally:
                kernel.CloseHandle(handle)
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True

    async def _assert_fixture_exited(self, marker):
        self.assertTrue(marker.exists(), "Controlled subprocess never started")
        pid = int(marker.read_text())
        for _ in range(100):
            if not self._pid_running(pid):
                return
            await asyncio.sleep(0.05)
        self.fail(f"Controlled subprocess {pid} did not exit")

    def _real_cleanup_case(self, *, cancel):
        async def exercise(server, marker):
            with patch.object(client, "SERVER_PATH", server):
                if not cancel:
                    with self.assertRaises(client.DiscoveryTimeoutError):
                        await client.discover_tools(timeout_seconds=5)
                else:
                    task = asyncio.create_task(client.discover_tools(timeout_seconds=20))
                    try:
                        for _ in range(100):
                            if marker.exists() and marker.read_text().strip().isdigit():
                                break
                            await asyncio.sleep(0.05)
                        else:
                            self.fail("Controlled subprocess never started")
                    finally:
                        task.cancel()
                        with self.assertRaises(asyncio.CancelledError):
                            await task
                await self._assert_fixture_exited(marker)

        with tempfile.TemporaryDirectory() as directory:
            server = Path(directory) / "controlled_stall.py"
            marker = Path(directory) / "pid.txt"
            # Local test-only process. It deliberately stalls initialization,
            # performs no external IO, and exits on its own as a fallback.
            server.write_text(
                "import os, time\nfrom pathlib import Path\n"
                f"Path({str(marker)!r}).write_text(str(os.getpid()))\n"
                "time.sleep(30)\n",
                encoding="utf-8",
            )
            asyncio.run(exercise(server, marker))

    def test_real_fixture_timeout_cleans_up_subprocess(self):
        self._real_cleanup_case(cancel=False)

    def test_real_fixture_cancellation_cleans_up_subprocess(self):
        self._real_cleanup_case(cancel=True)


if __name__ == "__main__":
    unittest.main()
