
import asyncio
import json
import sys

from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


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

            print("Connected to MCP server")
            print("Server:", initialization.serverInfo.name)
            print("Protocol:", initialization.protocolVersion)

            tools = []
            cursor = None

            while True:
                result = await session.list_tools(cursor=cursor)
                tools.extend(result.tools)

                cursor = result.nextCursor

                if cursor is None:
                    break

            print(f"\nDiscovered {len(tools)} tools\n")

            for tool in tools:

                print("Tool name:", tool.name)
                print("Description:", tool.description)

                print("Input schema:")
                print(json.dumps(tool.inputSchema, indent=4))

                print("-" * 50)


if __name__ == "__main__":
    asyncio.run(discover_tools())
