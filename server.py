"""Compatibility entry point for existing MCP client configs.

Prefer one of these instead of pointing at this file:
    uvx --from git+https://github.com/Hinahayata0224/ark-image-mcp ark-image-mcp
    python -m ark_image_mcp.server
    fastmcp run server.py
"""

from ark_image_mcp.server import main, mcp  # noqa: F401

if __name__ == "__main__":
    main()
