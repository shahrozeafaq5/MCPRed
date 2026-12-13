
"""Bounded MCP stdio discovery; the repository fixture remains the default target."""

import asyncio
import json
import sys
from datetime import timedelta
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import McpError

from discovery.profiler import profile_tool


SERVER_PATH = Path(__file__).resolve().parent.parent / "fixtures" / "sample_server.py"


class DiscoveryTimeoutError(Exception):
    """The fixture did not initialize within the discovery deadline."""


class DiscoveryProtocolError(Exception):
    """The fixture failed before usable server identity was available."""


def _is_timeout(error):
    if isinstance(error, TimeoutError):
        return True
    if isinstance(error, McpError) and error.error.code == 408:
        return True
    return isinstance(error, BaseExceptionGroup) and any(
        _is_timeout(child) for child in error.exceptions
    )


async def discover_tools(*, timeout_seconds=15, max_pages=20, max_tools=1000, command=None, args=None):
    """Return complete coverage or explicit partial results after initialization.

    Initialization failures raise typed errors; an incomplete tool listing retains
    its unique profiles and records a non-sensitive coverage reason.
    Caller cancellation propagates and never becomes a successful observation.
    """
    if not isinstance(timeout_seconds, (int, float)) or not 0 < timeout_seconds <= 60:
        raise ValueError("timeout_seconds must be between 0 and 60")
    if type(max_pages) is not int or not 1 <= max_pages <= 100:
        raise ValueError("max_pages must be between 1 and 100")
    if type(max_tools) is not int or not 1 <= max_tools <= 10000:
        raise ValueError("max_tools must be between 1 and 10000")
    if command is None:
        if args is not None:
            raise ValueError("args requires an explicit command")
    elif (
        not isinstance(command, str) or not command
        or type(args) is not list
        or any(not isinstance(item, str) for item in args)
    ):
        raise ValueError("command and args must be a valid executable and argument list")

    identity = None
    profiles = []
    limitations = []
    complete = False

    async def collect():
        nonlocal identity, complete
        params = StdioServerParameters(
            command=command or sys.executable,
            args=args if command is not None else [str(SERVER_PATH)],
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(
                read, write,
                read_timeout_seconds=timedelta(seconds=min(5, timeout_seconds)),
            ) as session:
                initialization = await session.initialize()
                identity = {
                    "server_name": initialization.serverInfo.name,
                    "server_version": initialization.serverInfo.version,
                    "protocol_version": initialization.protocolVersion,
                }
                cursor = None
                cursors = set()
                names = set()
                for _ in range(max_pages):
                    page = await session.list_tools(cursor=cursor)
                    for tool in page.tools:
                        if tool.name in names:
                            limitations.append({"code": "duplicate_tool_name"})
                            return
                        if len(profiles) >= max_tools:
                            limitations.append({"code": "tool_limit"})
                            return
                        profiles.append(profile_tool(tool))
                        names.add(tool.name)
                    cursor = page.nextCursor
                    if cursor is None:
                        complete = True
                        return
                    if cursor in cursors:
                        limitations.append({"code": "repeated_cursor"})
                        return
                    cursors.add(cursor)
                    if len(profiles) >= max_tools:
                        limitations.append({"code": "tool_limit"})
                        return
                limitations.append({"code": "page_limit"})

    try:
        # Run collection in this task. Python 3.11 wait_for can lose an
        # external cancellation when its child completes at the same time.
        async with asyncio.timeout(timeout_seconds) as deadline:
            await collect()
        if deadline.expired():
            raise TimeoutError("Fixture discovery deadline expired")
    except asyncio.CancelledError:
        raise
    except Exception as error:
        task = asyncio.current_task()
        if task is not None and task.cancelling():
            raise asyncio.CancelledError from None
        timed_out = _is_timeout(error)
        if identity is None:
            if timed_out:
                raise DiscoveryTimeoutError("MCP server initialization timed out") from error
            raise DiscoveryProtocolError(
                f"MCP initialization failed ({type(error).__name__}: {error})"
            ) from error
        complete = False
        limitations.append({"code": "timeout" if timed_out else "protocol_failure"})

    # Deliver cancellation queued during stdio/session cleanup, and reject
    # cancellation even if a nested context manager swallowed the exception.
    await asyncio.sleep(0)
    task = asyncio.current_task()
    if task is not None and task.cancelling():
        raise asyncio.CancelledError

    return {
        **identity,
        "tool_count": len(profiles),
        "tools": profiles,
        "status": "complete" if complete else "partial",
        "limitations": limitations,
    }


if __name__ == "__main__":
    print(json.dumps(asyncio.run(discover_tools()), indent=4))
