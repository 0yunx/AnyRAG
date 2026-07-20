"""Tests for the executable backend entry point."""

from fastapi import FastAPI

from backend import main as backend_main


def test_main_exposes_fastapi_application() -> None:
    assert isinstance(backend_main.app, FastAPI)


def test_main_starts_documented_local_server(monkeypatch) -> None:
    invocation: dict[str, object] = {}

    def fake_run(app: FastAPI, *, host: str, port: int) -> None:
        invocation.update(app=app, host=host, port=port)

    monkeypatch.setattr(backend_main.uvicorn, "run", fake_run)

    backend_main.main()

    assert invocation == {
        "app": backend_main.app,
        "host": "127.0.0.1",
        "port": 8000,
    }
