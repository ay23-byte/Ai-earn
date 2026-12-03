"""Module entrypoint for `python -m ai_earn.agent`."""

from __future__ import annotations

import os
import sys

from .agent_cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:], os.environ, sys.stdout, sys.stderr))
