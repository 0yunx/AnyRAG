"""Executable FastAPI entry point for the AnyRAG backend."""

import asyncio
import os
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_SRC_ROOT = _HERE.parent
_PROJECT_ROOT = _SRC_ROOT.parent
# Drop the script directory from sys.path so sibling subpackages do not
# shadow installed packages when this file is launched directly as a script.
_kept = []
for _entry in sys.path:
    try:
        _resolved = Path(_entry).resolve()
    except OSError:
        _resolved = None
    if _resolved != _HERE:
        _kept.append(_entry)
sys.path[:] = _kept
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))
# Normalize cwd to the project root so relative paths in .env (model assets,
# SQLite, etc.) resolve the same as running uvicorn from the project root.
os.chdir(_PROJECT_ROOT)
# Bypass the system HTTP proxy for loopback so the local Qdrant client
# connects directly; a system proxy (e.g. 127.0.0.1:7890) otherwise returns 502.
_BYPASS = "127.0.0.1,localhost,::1"
for _var in ("NO_PROXY", "no_proxy"):
    _cur = [i for i in os.environ.get(_var, "").split(",") if i]
    _merged = []
    for _i in _cur + _BYPASS.split(","):
        if _i not in _merged:
            _merged.append(_i)
    os.environ[_var] = ",".join(_merged)

# Read .env before any event-loop decision so SQLITE_DATABASE_URL is visible.
# Matches backend.composition.load_settings, which uses python-dotenv the same way.
from dotenv import load_dotenv

load_dotenv()

import uvicorn

from backend.api.app import create_app

app = create_app()


def _postgres_event_loop_setup() -> str:
    """Return the uvicorn loop setting to use, switching the policy on Windows.

    psycopg3's async mode is incompatible with the Windows default
    ``ProactorEventLoop`` (it raises ``InterfaceError: Psycopg cannot use the
    'ProactorEventLoop'`` on the first async connection). On Windows uvicorn
    forces ProactorEventLoop for loop="auto"/"asyncio" via its own loop factory,
    which bypasses the global event-loop policy. The robust fix is to set the
    global policy to ``WindowsSelectorEventLoopPolicy`` AND tell uvicorn to use
    ``loop="none"`` so it falls back to that policy instead of its own factory.
    SQLite (aiosqlite) has no such restriction and keeps the default loop.
    """
    url = os.environ.get("SQLITE_DATABASE_URL", "")
    if sys.platform == "win32" and url.startswith("postgresql"):
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
        return "none"
    return "auto"


def main() -> None:
    """Start the local backend on its documented development address."""
    loop = _postgres_event_loop_setup()
    uvicorn.run(app, host="127.0.0.1", port=8000, loop=loop)


if __name__ == "__main__":
    main()