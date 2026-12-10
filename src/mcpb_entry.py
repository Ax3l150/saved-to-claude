"""Entry point used by the Claude Desktop extension (.mcpb, uv runtime).

Claude Desktop runs: uv run --directory <extension dir> src/mcpb_entry.py
uv installs the dependencies from pyproject.toml, then this starts the MCP server.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from saved_to_claude.server import run  # noqa: E402

run()
