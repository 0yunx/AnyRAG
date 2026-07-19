"""Secure local reranker installation tests stay small and fully offline."""

import asyncio
from collections.abc import Sequence
import hashlib
import os
from pathlib import Path
from threading import Event

import pytest

from backend.rerankers.local_installer import (
    ALLOWED_MODEL_REPOSITORY,
    HuggingFaceModelDownloader,
    PINNED_MODEL_REVISION,
    LocalRerankerInstallCancelled,
    LocalRerankerInstallError,
    LocalRerankerManager,
    ManifestFile,
    ModelDownloader,
    SecureLocalRerankerInstaller,
    resolve_published_model_path,
)

PAYLOAD = b"verified model"
TEST_MANIFEST = (
    ManifestFile("model.safetensors", len(PAYLOAD), hashlib.sha256(PAYLOAD).hexdigest()),
)


class FakeDownloader:
    def __init__(self, payload: bytes = PAYLOAD, *, cancel: Event | None = None) -> None:
        self.payload = payload
        self.cancel = cancel
        self.calls = 0

    async def download(
        self,
        *,
        repository: str,
        revision: str,
        destination: Path,
        files: list[str],
        cancel_event: Event,
    ) -> None:
        assert repository == ALLOWED_MODEL_REPOSITORY
        assert revision == PINNED_MODEL_REVISION
        assert files == ["model.safetensors"]
        self.calls += 1
        (destination / "model.safetensors").write_bytes(self.payload)
        if self.cancel is not None:
            self.cancel.set()


class WaitingDownloader:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.stopped = False

    async def download(
        self,
        *,
        repository: str,
        revision: str,
        destination: Path,
        files: Sequence[str],
        cancel_event: Event,
    ) -> None:
        self.started.set()
        while not cancel_event.is_set():
            await asyncio.sleep(0)
        await asyncio.sleep(0)
        self.stopped = True
        raise LocalRerankerInstallCancelled()


def _installer(
    destination: Path,
    downloader: ModelDownloader,
    *,
    enabled: bool = True,
    download_enabled: bool = True,
) -> SecureLocalRerankerInstaller:
    return SecureLocalRerankerInstaller(
        destination=destination,
        feature_enabled=enabled,
        download_enabled=download_enabled,
        configured_admin_token="secret",
        downloader=downloader,
        manifest=TEST_MANIFEST,
    )


async def _install(
    installer: SecureLocalRerankerInstaller,
    cancel_event: Event,
    *,
    token: str = "secret",
    repository: str = ALLOWED_MODEL_REPOSITORY,
    revision: str = PINNED_MODEL_REVISION,
    confirmed: bool = True,
) -> None:
    async def progress(_: int) -> None:
        return None

    await installer.install(
        supplied_admin_token=token,
        repository=repository,
        revision=revision,
        confirmed=confirmed,
        cancel_event=cancel_event,
        progress=progress,
    )


@pytest.mark.parametrize(
    ("token", "repository", "revision", "confirmed", "code"),
    [
        ("wrong", ALLOWED_MODEL_REPOSITORY, PINNED_MODEL_REVISION, True, "admin_unauthorized"),
        ("secret", "other/model", PINNED_MODEL_REVISION, True, "repository_not_allowed"),
        ("secret", ALLOWED_MODEL_REPOSITORY, "main", True, "revision_not_allowed"),
        ("secret", ALLOWED_MODEL_REPOSITORY, PINNED_MODEL_REVISION, False, "confirmation_required"),
    ],
)
def test_invalid_install_requests_fail_before_download(
    tmp_path: Path,
    token: str,
    repository: str,
    revision: str,
    confirmed: bool,
    code: str,
) -> None:
    async def scenario() -> None:
        downloader = FakeDownloader()
        installer = _installer(tmp_path / "model", downloader)
        with pytest.raises(LocalRerankerInstallError) as caught:
            await _install(
                installer,
                Event(),
                token=token,
                repository=repository,
                revision=revision,
                confirmed=confirmed,
            )
        assert caught.value.code == code
        assert downloader.calls == 0

    asyncio.run(scenario())


def test_verified_install_replaces_destination_only_after_validation(tmp_path: Path) -> None:
    async def scenario() -> None:
        destination = tmp_path / "model"
        destination.mkdir()
        (destination / "previous.txt").write_text("previous", encoding="utf-8")
        downloader = FakeDownloader()
        installer = _installer(destination, downloader)

        await _install(installer, Event())

        assert downloader.calls == 1
        published = resolve_published_model_path(destination)
        assert published is not None
        assert (published / "model.safetensors").read_bytes() == PAYLOAD
        assert (destination / "previous.txt").read_text("utf-8") == "previous"
        assert installer.is_installed()
        assert not list(tmp_path.glob(".model.install-*"))

    asyncio.run(scenario())


def test_hash_mismatch_and_cancellation_preserve_previous_install(tmp_path: Path) -> None:
    async def scenario() -> None:
        destination = tmp_path / "model"
        destination.mkdir()
        (destination / "previous.txt").write_text("previous", encoding="utf-8")

        corrupt = _installer(destination, FakeDownloader(b"corrupt-model!"))
        with pytest.raises(LocalRerankerInstallError) as caught:
            await _install(corrupt, Event())
        assert caught.value.code == "hash_mismatch"
        assert (destination / "previous.txt").read_text("utf-8") == "previous"
        assert not list(tmp_path.glob(".model.install-*"))

        cancelled_event = Event()
        cancelled = _installer(
            destination, FakeDownloader(cancel=cancelled_event)
        )
        with pytest.raises(LocalRerankerInstallCancelled):
            await _install(cancelled, cancelled_event)
        assert (destination / "previous.txt").read_text("utf-8") == "previous"
        assert not list(tmp_path.glob(".model.install-*"))

    asyncio.run(scenario())


def test_pointer_publish_failure_keeps_the_previous_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> None:
        destination = tmp_path / "model"
        first = _installer(destination, FakeDownloader())
        await _install(first, Event())
        previous = resolve_published_model_path(destination)
        assert previous is not None

        replace = os.replace

        def fail_pointer_replace(source: str | Path, target: str | Path) -> None:
            if Path(target).name == "current.json":
                raise OSError("simulated pointer failure")
            replace(source, target)

        monkeypatch.setattr(
            "backend.rerankers.local_installer.os.replace", fail_pointer_replace
        )
        with pytest.raises(LocalRerankerInstallError) as caught:
            await _install(_installer(destination, FakeDownloader()), Event())

        assert caught.value.code == "publish_failed"
        assert resolve_published_model_path(destination) == previous
        assert [path for path in (destination / "versions").iterdir()] == [previous]
        assert not list(tmp_path.glob(".model.install-*"))

    asyncio.run(scenario())


def test_hugging_face_download_stops_when_cancelled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cancel_event = Event()

    class Response:
        reads = 0

        def __enter__(self) -> "Response":
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def read(self, _: int) -> bytes:
            self.reads += 1
            cancel_event.set()
            return b"partial"

    response = Response()
    monkeypatch.setattr(
        "backend.rerankers.local_installer.urlopen", lambda *_args, **_kwargs: response
    )

    async def scenario() -> None:
        with pytest.raises(LocalRerankerInstallCancelled):
            await HuggingFaceModelDownloader().download(
                repository=ALLOWED_MODEL_REPOSITORY,
                revision=PINNED_MODEL_REVISION,
                destination=tmp_path,
                files=["model.safetensors"],
                cancel_event=cancel_event,
            )

    asyncio.run(scenario())
    assert response.reads == 1


def test_manager_cancel_waits_until_the_install_task_stops(tmp_path: Path) -> None:
    async def scenario() -> None:
        downloader = WaitingDownloader()
        manager = LocalRerankerManager(_installer(tmp_path / "model", downloader))
        await manager.start(
            supplied_admin_token="secret",
            repository=ALLOWED_MODEL_REPOSITORY,
            revision=PINNED_MODEL_REVISION,
            confirmed=True,
        )
        await downloader.started.wait()

        cancelled = await manager.cancel()

        assert downloader.stopped
        assert cancelled.status == "cancelled"
        restarted = await manager.start(
            supplied_admin_token="secret",
            repository=ALLOWED_MODEL_REPOSITORY,
            revision=PINNED_MODEL_REVISION,
            confirmed=True,
        )
        assert restarted.status == "installing"
        await manager.cancel()

    asyncio.run(scenario())


def test_manager_treats_the_fixed_verified_install_as_idempotent(tmp_path: Path) -> None:
    async def scenario() -> None:
        downloader = FakeDownloader()
        installer = _installer(tmp_path / "model", downloader)
        await _install(installer, Event())
        versions_before = list((tmp_path / "model" / "versions").iterdir())
        manager = LocalRerankerManager(installer)

        status = await manager.start(
            supplied_admin_token="secret",
            repository=ALLOWED_MODEL_REPOSITORY,
            revision=PINNED_MODEL_REVISION,
            confirmed=True,
        )

        assert status.status == "ready"
        assert downloader.calls == 1
        assert list((tmp_path / "model" / "versions").iterdir()) == versions_before

    asyncio.run(scenario())
