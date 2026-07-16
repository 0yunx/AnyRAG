"""ASGI entry point; run with `uv run uvicorn main:app`."""

from backend.api.app import create_app

app = create_app()
