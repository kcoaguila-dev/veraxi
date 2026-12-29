"""Backward-compatibility forwarding to veraxi.cli.db.

Single source of truth resides in packages/veraxi-cli/src/veraxi/cli/db.py.
"""

import sys

import veraxi.cli.db

sys.modules[__name__] = veraxi.cli.db
