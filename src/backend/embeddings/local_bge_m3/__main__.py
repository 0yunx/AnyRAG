"""Operator CLI for the explicit local BGE-M3 installation step."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from backend.embeddings.local_bge_m3.installer import (
    LocalBgeM3Installer,
    project_venv_root,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Install the pinned BGE-M3 model locally.")
    parser.add_argument("command", choices=("install",))
    parser.add_argument(
        "--destination",
        type=Path,
        default=project_venv_root() / "models" / "bge-m3",
    )
    return parser


def main() -> None:
    arguments = _parser().parse_args()
    result = asyncio.run(LocalBgeM3Installer(destination=arguments.destination).install())
    print(
        json.dumps(
            {
                "status": "installed" if result.installed else "ready",
                "repository": result.repository,
                "revision": result.revision,
            },
            ensure_ascii=True,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
