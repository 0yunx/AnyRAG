"""Pinned local BGE-M3 installation tests use tiny offline fixtures."""

import asyncio
from collections.abc import Sequence
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path

import pytest

from backend.core.contracts import BGE_M3_MODEL_REVISION, MVP_EMBEDDING_MODEL
from backend.embeddings.local_bge_m3.installer import (
    HuggingFaceModelDownloader,
    LocalBgeM3InstallError,
    LocalBgeM3Installer,
    ModelFile,
    resolve_published_model_path,
)
import backend.embeddings.local_bge_m3.installer as installer_module

PAYLOADS = {
    "config.json": b"{}",
    "pytorch_model.bin": b"model",
}
FILES = tuple(
    ModelFile(name, len(payload), hashlib.sha256(payload).hexdigest())
    for name, payload in PAYLOADS.items()
)


class FakeDownloader:
    def __init__(self, payloads: dict[str, bytes] | None = None) -> None:
        self.payloads = payloads or PAYLOADS
        self.calls = 0

    async def download(
        self,
        *,
        repository: str,
        revision: str,
        destination: Path,
        files: Sequence[str],
    ) -> None:
        assert repository == MVP_EMBEDDING_MODEL
        assert revision == BGE_M3_MODEL_REVISION
        self.calls += 1
        for name in files:
            (destination / name).write_bytes(self.payloads[name])


def _installer(root: Path, downloader: FakeDownloader) -> LocalBgeM3Installer:
    return LocalBgeM3Installer(
        destination=root / "models" / "bge-m3",
        allowed_root=root,
        downloader=downloader,
        files=FILES,
    )


def test_install_is_atomic_verified_and_idempotent(tmp_path: Path) -> None:
    async def scenario() -> None:
        downloader = FakeDownloader()
        installer = _installer(tmp_path / ".venv", downloader)

        first = await installer.install()
        second = await installer.install()

        assert first.installed
        assert not second.installed
        assert first.model_path == second.model_path
        assert downloader.calls == 1
        assert resolve_published_model_path(installer.destination) == first.model_path
        manifest = json.loads((first.model_path / "install-manifest.json").read_text("utf-8"))
        assert manifest["repository"] == MVP_EMBEDDING_MODEL
        assert manifest["revision"] == BGE_M3_MODEL_REVISION
        assert [item["path"] for item in manifest["files"]] == list(PAYLOADS)
        assert not list((tmp_path / ".venv" / "models").glob(".bge-m3.install-*"))

    asyncio.run(scenario())


def test_corrupt_download_does_not_publish_or_leave_staging(tmp_path: Path) -> None:
    async def scenario() -> None:
        root = tmp_path / ".venv"
        installer = _installer(
            root,
            FakeDownloader({"config.json": b"{}", "pytorch_model.bin": b"wrong"}),
        )

        with pytest.raises(LocalBgeM3InstallError, match="hash mismatch") as caught:
            await installer.install()

        assert caught.value.code == "hash_mismatch"
        assert resolve_published_model_path(installer.destination) is None
        assert not list((root / "models").glob(".bge-m3.install-*"))

    asyncio.run(scenario())


def test_http_downloader_retries_a_short_content_length_transfer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payloads = iter((b"short", b"complete"))

    class Response(BytesIO):
        def __init__(self, payload: bytes) -> None:
            super().__init__(payload)
            self.headers = {"Content-Length": str(len(b"complete"))}

        def __enter__(self):
            return self

        def __exit__(self, *_: object) -> None:
            self.close()

    calls = 0

    def open_response(*_args: object, **_kwargs: object) -> Response:
        nonlocal calls
        calls += 1
        return Response(next(payloads))

    monkeypatch.setattr(installer_module, "urlopen", open_response)

    HuggingFaceModelDownloader._download_files(
        MVP_EMBEDDING_MODEL,
        BGE_M3_MODEL_REVISION,
        tmp_path,
        ("tokenizer.json",),
    )

    assert calls == 2
    assert (tmp_path / "tokenizer.json").read_bytes() == b"complete"


def test_corrupt_existing_version_is_never_replaced(tmp_path: Path) -> None:
    async def scenario() -> None:
        installer = _installer(tmp_path / ".venv", FakeDownloader())
        version = installer.destination / "versions" / BGE_M3_MODEL_REVISION
        version.mkdir(parents=True)
        (version / "config.json").write_bytes(b"corrupt")

        with pytest.raises(LocalBgeM3InstallError) as caught:
            await installer.install()

        assert caught.value.code == "corrupt_publication"
        assert (version / "config.json").read_bytes() == b"corrupt"

    asyncio.run(scenario())


def test_destination_must_stay_below_allowed_root(tmp_path: Path) -> None:
    installer = LocalBgeM3Installer(
        destination=tmp_path / "outside",
        allowed_root=tmp_path / ".venv",
        downloader=FakeDownloader(),
        files=FILES,
    )

    with pytest.raises(LocalBgeM3InstallError) as caught:
        asyncio.run(installer.install())

    assert caught.value.code == "unsafe_destination"


def test_pointer_publish_failure_removes_only_attempt_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> None:
        installer = _installer(tmp_path / ".venv", FakeDownloader())
        replace = os.replace

        def fail_pointer(source: str | Path, target: str | Path) -> None:
            if Path(target).name == "current.json":
                raise OSError("simulated")
            replace(source, target)

        monkeypatch.setattr("backend.embeddings.local_bge_m3.installer.os.replace", fail_pointer)
        with pytest.raises(LocalBgeM3InstallError) as caught:
            await installer.install()

        assert caught.value.code == "publish_failed"
        assert not (installer.destination / "versions" / BGE_M3_MODEL_REVISION).exists()

    asyncio.run(scenario())
