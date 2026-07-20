"""Executable FastAPI entry point for the AnyRAG backend."""

import uvicorn

from backend.api.app import create_app

app = create_app()


def main() -> None:
    """Start the local backend on its documented development address."""

    uvicorn.run(app, host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
