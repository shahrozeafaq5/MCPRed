
import asyncio
import json
import sys

from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from discovery.profiler import profile_tool


SERVER_PATH = (
    Path(__file__).resolve().parent.parent
    / "fixtures"
    / "sample_server.py"
)


async def discover_tools():

    server_params = StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER_PATH)]
    )

    async with stdio_client(server_params) as (read, write):

        async with ClientSession(read, write) as session:

            initialization = await session.initialize()

            profiles = []
            cursor = None

            while True:

                result = await session.list_tools(cursor=cursor)

                for tool in result.tools:
                    profiles.append(profile_tool(tool))

                cursor = result.nextCursor

                if cursor is None:
                    break

            return {
                "server_name": initialization.serverInfo.name,
                "server_version": initialization.serverInfo.version,
                "protocol_version": initialization.protocolVersion,
                "tool_count": len(profiles),
                "tools": profiles
            }


if __name__ == "__main__":

    discovery_result = asyncio.run(discover_tools())

    print(json.dumps(discovery_result, indent=4))
