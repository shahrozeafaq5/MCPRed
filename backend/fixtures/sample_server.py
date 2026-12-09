
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("MCPRed Test Server")


@mcp.tool()
def add(a: int, b: int) -> int:
    """Add two integers together."""
    return a + b


@mcp.tool()
def echo(message: str) -> str:
    """Return the supplied message."""
    return message


@mcp.tool()
def read_note(note_id: int) -> str:
    """Retrieve a predefined test note."""

    notes = {
        1: "Public test note",
        2: "Synthetic internal test note"
    }

    return notes.get(note_id, "Note not found")


if __name__ == "__main__":
    mcp.run(transport="stdio")
