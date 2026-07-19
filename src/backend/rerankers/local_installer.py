"""Authorized, pinned, integrity-checked local reranker installation."""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
from threading import Event
from typing import Literal, Protocol
from urllib.parse import quote
from urllib.request import urlopen
from uuid import uuid4

ALLOWED_MODEL_REPOSITORY = "BAAI/bge-reranker-v2-m3"
PINNED_MODEL_REVISION = "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e"
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_VERSION = re.compile(r"^[0-9a-f]{40}-[0-9a-f]{32}$")
_CURRENT_POINTER = "current.json"
_VERSIONS_DIRECTORY = "versions"


@dataclass(frozen=True)
class ManifestFile:
    path: str
    size: int
    sha256: str


MODEL_MANIFEST: tuple[ManifestFile, ...] = (
    ManifestFile(
        "config.json",
        795,
        "13dcd6c31d9fec9d1d8e158702072f62d7fa7d312a64b9fe057bec9a08cfe41a",
    ),
    ManifestFile(
        "model.safetensors",
        2_271_071_852,
        "d9e3e081faff1eefb84019509b2f5558fd74c1a05a2c7db22f74174fcedb5286",
    ),
    ManifestFile(
        "sentencepiece.bpe.model",
        5_069_051,
        "cfc8146abe2a0488e9e2a0c56de7952f7c11ab059eca145a0a727afce0db2865",
    ),
    ManifestFile(
        "special_tokens_map.json",
        964,
        "8c785abebea9ae3257b61681b4e6fd8365ceafde980c21970d001e834cf10835",
    ),
    ManifestFile(
        "tokenizer.json",
        17_098_273,
        "69564b696052886ed0ac63fa393e928384e0f8caada38c1f4864a9bfbf379c15",
    ),
    ManifestFile(
        "tokenizer_config.json",
        1_173,
        "7e4c1cc848840aeccdd763458c18dd525eb0f795c992e00ebe9c28554e7db2d4",
    ),
)


class LocalRerankerInstallError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class LocalRerankerInstallCancelled(LocalRerankerInstallError):
    def __init__(self) -> None:
        super().__init__("install_cancelled", "Local reranker installation was cancelled.")


def resolve_published_model_path(destination: Path) -> Path | None:
    """Resolve the immutable version selected by the atomically replaced pointer."""
    try:
        pointer = json.loads((destination / _CURRENT_POINTER).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None
    version = pointer.get("version") if isinstance(pointer, dict) else None
    if not isinstance(version, str) or not _VERSION.fullmatch(version):
        return None
    published = destination / _VERSIONS_DIRECTORY / version
    return published if published.is_dir() else None


class ModelDownloader(Protocol):
    async def download(
        self,
        *,
        repository: str,
        revision: str,
        destination: Path,
        files: Sequence[str],
        cancel_event: Event,
    ) -> None: ...


class HuggingFaceModelDownloader:
    """Explicit install-time network adapter; normal query code never imports it."""

    async def download(
        self,
        *,
        repository: str,
        revision: str,
        destination: Path,
        files: Sequence[str],
        cancel_event: Event,
    ) -> None:
        await asyncio.to_thread(
            self._download_files,
            repository,
            revision,
            destination,
            files,
            cancel_event,
        )

    @staticmethod
    def _download_files(
        repository: str,
        revision: str,
        destination: Path,
        files: Sequence[str],
        cancel_event: Event,
    ) -> None:
        for name in files:
            if cancel_event.is_set():
                raise LocalRerankerInstallCancelled()
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            url = (
                f"https://huggingface.co/{quote(repository, safe='/')}/resolve/"
                f"{quote(revision, safe='')}/{quote(name, safe='/')}"
            )
            with urlopen(url, timeout=30) as response, target.open("wb") as output:
                while True:
                    if cancel_event.is_set():
                        raise LocalRerankerInstallCancelled()
                    block = response.read(1024 * 1024)
                    if not block:
                        break
                    output.write(block)


ProgressCallback = Callable[[int], Awaitable[None]]


class SecureLocalRerankerInstaller:
    def __init__(
        self,
        *,
        destination: Path,
        feature_enabled: bool,
        download_enabled: bool,
        configured_admin_token: str | None,
        downloader: ModelDownloader | None = None,
        manifest: Sequence[ManifestFile] = MODEL_MANIFEST,
    ) -> None:
        self.destination = destination
        self.feature_enabled = feature_enabled
        self.download_enabled = download_enabled
        self._configured_admin_token = configured_admin_token
        self._downloader = downloader or HuggingFaceModelDownloader()
        self._manifest = tuple(manifest)

    def validate_request(
        self,
        *,
        supplied_admin_token: str | None,
        repository: str,
        revision: str,
        confirmed: bool,
    ) -> None:
        if not self.feature_enabled or not self.download_enabled:
            raise LocalRerankerInstallError(
                "install_disabled", "Local reranker installation is disabled."
            )
        if not (
            supplied_admin_token
            and self._configured_admin_token
            and secrets.compare_digest(supplied_admin_token, self._configured_admin_token)
        ):
            raise LocalRerankerInstallError(
                "admin_unauthorized", "Administrator authorization is required."
            )
        if not confirmed:
            raise LocalRerankerInstallError(
                "confirmation_required", "Explicit installation confirmation is required."
            )
        if repository != ALLOWED_MODEL_REPOSITORY:
            raise LocalRerankerInstallError(
                "repository_not_allowed", "The requested model repository is not allowed."
            )
        if revision != PINNED_MODEL_REVISION or not _COMMIT.fullmatch(revision):
            raise LocalRerankerInstallError(
                "revision_not_allowed", "The requested model revision is not allowed."
            )

    async def install(
        self,
        *,
        supplied_admin_token: str | None,
        repository: str,
        revision: str,
        confirmed: bool,
        cancel_event: Event,
        progress: ProgressCallback,
    ) -> None:
        self.validate_request(
            supplied_admin_token=supplied_admin_token,
            repository=repository,
            revision=revision,
            confirmed=confirmed,
        )
        self.destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = Path(
            tempfile.mkdtemp(
                prefix=f".{self.destination.name}.install-",
                dir=self.destination.parent,
            )
        )
        published = False
        try:
            await progress(5)
            self._raise_if_cancelled(cancel_event)
            await self._downloader.download(
                repository=repository,
                revision=revision,
                destination=temporary,
                files=[item.path for item in self._manifest],
                cancel_event=cancel_event,
            )
            self._raise_if_cancelled(cancel_event)
            await progress(70)
            await asyncio.to_thread(self._verify_directory, temporary, cancel_event)
            self._raise_if_cancelled(cancel_event)
            await progress(95)
            self._write_install_record(temporary, repository=repository, revision=revision)
            self._raise_if_cancelled(cancel_event)
            self._publish(temporary)
            published = True
            await progress(100)
        finally:
            if not published:
                self._cleanup_directory(temporary)

    def is_installed(self) -> bool:
        published = resolve_published_model_path(self.destination)
        if published is None:
            return False
        try:
            for item in self._manifest:
                path = published / item.path
                if not path.is_file() or path.stat().st_size != item.size:
                    return False
            record = json.loads((published / "install-manifest.json").read_text("utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError, LocalRerankerInstallError):
            return False
        return (
            isinstance(record, dict)
            and record.get("repository") == ALLOWED_MODEL_REPOSITORY
            and record.get("revision") == PINNED_MODEL_REVISION
        )

    def _verify_directory(self, root: Path, cancel_event: Event | None = None) -> None:
        for item in self._manifest:
            if cancel_event is not None:
                self._raise_if_cancelled(cancel_event)
            path = root / item.path
            if not path.is_file() or path.stat().st_size != item.size:
                raise LocalRerankerInstallError(
                    "manifest_mismatch", f"Required model file is missing or has the wrong size: {item.path}"
                )
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                while block := stream.read(1024 * 1024):
                    if cancel_event is not None:
                        self._raise_if_cancelled(cancel_event)
                    digest.update(block)
            if not secrets.compare_digest(digest.hexdigest(), item.sha256):
                raise LocalRerankerInstallError(
                    "hash_mismatch", f"Model file hash mismatch: {item.path}"
                )

    def _write_install_record(self, root: Path, *, repository: str, revision: str) -> None:
        payload = {
            "repository": repository,
            "revision": revision,
            "files": [asdict(item) for item in self._manifest],
        }
        (root / "install-manifest.json").write_text(
            json.dumps(payload, ensure_ascii=True, indent=2, sort_keys=True),
            encoding="utf-8",
        )

    def _publish(self, temporary: Path) -> None:
        versions = self.destination / _VERSIONS_DIRECTORY
        versions.mkdir(parents=True, exist_ok=True)
        version_name = f"{PINNED_MODEL_REVISION}-{uuid4().hex}"
        published = versions / version_name
        pointer_temporary = self.destination / f".{_CURRENT_POINTER}.{uuid4().hex}.tmp"
        try:
            os.replace(temporary, published)
            pointer_temporary.write_text(
                json.dumps({"version": version_name}, ensure_ascii=True, sort_keys=True),
                encoding="utf-8",
            )
            os.replace(pointer_temporary, self.destination / _CURRENT_POINTER)
        except OSError as error:
            self._unlink(pointer_temporary)
            self._cleanup_directory(published)
            raise LocalRerankerInstallError(
                "publish_failed", "The verified local reranker could not be published."
            ) from error

    def _cleanup_directory(self, root: Path) -> None:
        for item in self._manifest:
            self._unlink(root / item.path)
        self._unlink(root / "install-manifest.json")
        try:
            root.rmdir()
        except (FileNotFoundError, OSError):
            pass

    @staticmethod
    def _unlink(path: Path) -> None:
        try:
            path.unlink()
        except (FileNotFoundError, OSError):
            pass

    @staticmethod
    def _raise_if_cancelled(cancel_event: Event) -> None:
        if cancel_event.is_set():
            raise LocalRerankerInstallCancelled()


InstallState = Literal[
    "disabled", "not_installed", "installing", "ready", "failed", "cancelled"
]


@dataclass(frozen=True)
class LocalRerankerStatus:
    status: InstallState
    repository: str
    revision: str
    progress: int
    error_code: str | None = None


class LocalRerankerManager:
    def __init__(self, installer: SecureLocalRerankerInstaller) -> None:
        self._installer = installer
        self._cancel_event = Event()
        self._task: asyncio.Task[None] | None = None
        self._status = self._initial_status()

    async def status(self) -> LocalRerankerStatus:
        return self._status

    async def start(
        self,
        *,
        supplied_admin_token: str | None,
        repository: str,
        revision: str,
        confirmed: bool,
    ) -> LocalRerankerStatus:
        self._installer.validate_request(
            supplied_admin_token=supplied_admin_token,
            repository=repository,
            revision=revision,
            confirmed=confirmed,
        )
        if self._task is not None and not self._task.done():
            raise LocalRerankerInstallError(
                "install_in_progress", "A local reranker installation is already running."
            )
        if self._installer.is_installed():
            self._status = LocalRerankerStatus(
                "ready", repository, revision, progress=100
            )
            return self._status
        self._cancel_event = Event()
        self._status = LocalRerankerStatus(
            "installing", repository, revision, progress=0
        )
        self._task = asyncio.create_task(
            self._run(
                supplied_admin_token=supplied_admin_token,
                repository=repository,
                revision=revision,
                confirmed=confirmed,
            )
        )
        return self._status

    async def cancel(self) -> LocalRerankerStatus:
        if self._task is not None and not self._task.done():
            self._cancel_event.set()
            await asyncio.gather(self._task, return_exceptions=True)
        return self._status

    async def aclose(self) -> None:
        self._cancel_event.set()
        if self._task is not None:
            await asyncio.gather(self._task, return_exceptions=True)

    async def _run(
        self,
        *,
        supplied_admin_token: str | None,
        repository: str,
        revision: str,
        confirmed: bool,
    ) -> None:
        try:
            await self._installer.install(
                supplied_admin_token=supplied_admin_token,
                repository=repository,
                revision=revision,
                confirmed=confirmed,
                cancel_event=self._cancel_event,
                progress=self._set_progress,
            )
        except LocalRerankerInstallCancelled as error:
            self._status = LocalRerankerStatus(
                "cancelled", repository, revision, self._status.progress, error.code
            )
        except LocalRerankerInstallError as error:
            self._status = LocalRerankerStatus(
                "failed", repository, revision, self._status.progress, error.code
            )
        except Exception:
            self._status = LocalRerankerStatus(
                "failed", repository, revision, self._status.progress, "install_failed"
            )
        else:
            self._status = LocalRerankerStatus("ready", repository, revision, 100)

    async def _set_progress(self, value: int) -> None:
        if self._cancel_event.is_set():
            return
        self._status = LocalRerankerStatus(
            "installing",
            self._status.repository,
            self._status.revision,
            max(0, min(value, 100)),
        )

    def _initial_status(self) -> LocalRerankerStatus:
        if not self._installer.feature_enabled or not self._installer.download_enabled:
            state: InstallState = "disabled"
        elif self._installer.is_installed():
            state = "ready"
        else:
            state = "not_installed"
        return LocalRerankerStatus(
            state,
            ALLOWED_MODEL_REPOSITORY,
            PINNED_MODEL_REVISION,
            100 if state == "ready" else 0,
        )
