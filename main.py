"""ASGI entry point; run with `uv run uvicorn main:app`.

The project uses a ``src`` layout (``backend`` lives under ``src/``), so this
module inserts ``src`` onto ``sys.path`` before importing ``backend``. That
mirrors the path setup in ``backend/main.py`` and lets Uvicorn load the app
without a manually-set ``PYTHONPATH``.
"""

import os
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_SRC_ROOT = _HERE / "src"
_SRC_STR = str(_SRC_ROOT)
if _SRC_STR not in sys.path:
    sys.path.insert(0, _SRC_STR)
# Normalize cwd to the project root so relative paths in .env (model assets,
# SQLite, etc.) resolve the same as running ``python -m backend.main``.
os.chdir(_HERE)

from dotenv import load_dotenv

load_dotenv()

from backend.api.app import create_app

app = create_app()
