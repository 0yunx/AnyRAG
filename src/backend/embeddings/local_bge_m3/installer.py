"""Explicit, pinned BGE-M3 installer; runtime code never downloads model files."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Protocol
from urllib.parse import quote
from urllib.request import urlopen
from uuid import uuid4

from backend.core.contracts import BGE_M3_MODEL_REVISION, MVP_EMBEDDING_MODEL

_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_CURRENT_POINTER = "current.json"
_INSTALL_MANIFEST = "install-manifest.json"
_VERSIONS_DIRECTORY = "versions"


@dataclass(frozen=True)
class ModelFile:
    path: str
    size: int
    expected_sha256: str | None = None


MODEL_FILES: tuple[ModelFile, ...] = (
    ModelFile("config.json", 687),
    ModelFile(
        "pytorch_model.bin",
        2_271_145_830,
        "b5e0ce3470abf5ef3831aa1bd5553b486803e83251590ab7ff35a117cf6aad38",
    ),
    ModelFile(
        "sentencepiece.bpe.model",
        5_069_051,
        "cfc8146abe2a0488e9e2a0c56de7952f7c11ab059eca145a0a727afce0db2865",
    ),
    ModelFile(
        "tokenizer.json",
        17_098_108,
        "21106b6d7dab2952c1d496fb21d5dc9db75c28ed361a05f5020bbba27810dd08",
    ),
    ModelFile("tokenizer_config.json", 444),
    ModelFile("special_tokens_map.json", 964),
    ModelFile(
        "sparse_linear.pt",
        3_516,
        "45c93804d2142b8f6d7ec6914ae23a1eee9c6a1d27d83d908a20d2afb3595ad9",
    ),
    ModelFile(
        "colbert_linear.pt",
        2_100_674,
        "19bfbae397c2b7524158c919d0e9b19393c5639d098f0a66932c91ed8f5f9abb",
    ),
)


class LocalBgeM3InstallError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class ModelDownloader(Protocol):
    async def download(
        self,
        *,
        repository: str,
        revision: str,
        destination: Path,
        files: Sequence[str],
    ) -> None: ...


class HuggingFaceModelDownloader:
    async def download(
        self,
        *,
        repository: str,
        revision: str,
        destination: Path,
        files: Sequence[str],
    ) -> None:
        await asyncio.to_thread(
            self._download_files,
            repository,
            revision,
            destination,
            files,
        )

    @staticmethod
    def _download_files(
        repository: str,
        revision: str,
        destination: Path,
        files: Sequence[str],
    ) -> None:
        for name in files:
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            url = (
                f"https://huggingface.co/{quote(repository, safe='/')}/resolve/"
                f"{quote(revision, safe='')}/{quote(name, safe='/')}"
            )
            for attempt in range(3):
                try:
                    downloaded = 0
                    with urlopen(url, timeout=60) as response, target.open("wb") as output:
                        raw_length = response.headers.get("Content-Length")
                        expected_length = int(raw_length) if raw_length is not None else None
                        while block := response.read(1024 * 1024):
                            output.write(block)
                            downloaded += len(block)
                    if expected_length is not None and downloaded != expected_length:
                        raise OSError("Model download ended before Content-Length bytes arrived.")
                    break
                except (OSError, TimeoutError) as error:
                    try:
                        target.unlink()
                    except FileNotFoundError:
                        pass
                    if attempt == 2:
                        raise LocalBgeM3InstallError(
                            "download_failed", "The pinned BGE-M3 files could not be downloaded."
                        ) from error


@dataclass(frozen=True)
class InstallResult:
    model_path: Path
    installed: bool
    repository: str
    revision: str


def project_venv_root() -> Path:
    return Path(__file__).resolve().parents[4] / ".venv"


def resolve_published_model_path(destination: Path) -> Path | None:
    try:
        pointer = json.loads((destination / _CURRENT_POINTER).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None
    if not isinstance(pointer, dict) or pointer.get("revision") != BGE_M3_MODEL_REVISION:
        return None
    published = destination / _VERSIONS_DIRECTORY / BGE_M3_MODEL_REVISION
    return published if published.is_dir() else None


def require_published_model_path(destination: Path) -> Path:
    """Validate the immutable pointer/manifest shape without downloading or hashing at startup."""
    published = resolve_published_model_path(destination)
    if published is None:
        raise LocalBgeM3InstallError(
            "model_not_installed", "The pinned local BGE-M3 model is not installed."
        )
    try:
        manifest = json.loads((published / _INSTALL_MANIFEST).read_text(encoding="utf-8"))
        records = manifest.get("files") if isinstance(manifest, dict) else None
        if (
            not isinstance(manifest, dict)
            or manifest.get("repository") != MVP_EMBEDDING_MODEL
            or manifest.get("revision") != BGE_M3_MODEL_REVISION
            or not isinstance(records, list)
        ):
            raise LocalBgeM3InstallError(
                "model_manifest_invalid", "The local BGE-M3 install manifest is invalid."
            )
        by_path = {
            record.get("path"): record
            for record in records
            if isinstance(record, dict) and isinstance(record.get("path"), str)
        }
        for expected in MODEL_FILES:
            record = by_path.get(expected.path)
            path = published / expected.path
            if (
                record is None
                or record.get("size") != expected.size
                or not isinstance(record.get("sha256"), str)
                or len(record["sha256"]) != 64
                or path.is_symlink()
                or not path.is_file()
                or path.stat().st_size != expected.size
            ):
                raise LocalBgeM3InstallError(
                    "model_manifest_invalid", "The local BGE-M3 publication is incomplete."
                )
    except (FileNotFoundError, json.JSONDecodeError, OSError) as error:
        raise LocalBgeM3InstallError(
            "model_manifest_invalid", "The local BGE-M3 install manifest is unavailable."
        ) from error
    return published


class LocalBgeM3Installer:
    def __init__(
        self,
        *,
        destination: Path,
        allowed_root: Path | None = None,
        downloader: ModelDownloader | None = None,
        files: Sequence[ModelFile] = MODEL_FILES,
    ) -> None:
        self.destination = destination
        self.allowed_root = allowed_root or project_venv_root()
        self._downloader = downloader or HuggingFaceModelDownloader()
        self._files = tuple(files)

    async def install(self) -> InstallResult:
        self._validate_destination()
        existing = self._validated_publication()
        if existing is not None:
            return InstallResult(existing, False, MVP_EMBEDDING_MODEL, BGE_M3_MODEL_REVISION)

        version = self.destination / _VERSIONS_DIRECTORY / BGE_M3_MODEL_REVISION
        if version.exists():
            raise LocalBgeM3InstallError(
                "corrupt_publication",
                "The pinned BGE-M3 version directory exists but failed validation.",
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
            await self._downloader.download(
                repository=MVP_EMBEDDING_MODEL,
                revision=BGE_M3_MODEL_REVISION,
                destination=temporary,
                files=[item.path for item in self._files],
            )
            records = await asyncio.to_thread(self._verify_files, temporary)
            self._write_manifest(temporary, records)
            self._publish(temporary, version)
            published = True
        finally:
            if not published:
                self._cleanup_directory(temporary)
        return InstallResult(version, True, MVP_EMBEDDING_MODEL, BGE_M3_MODEL_REVISION)

    def _validated_publication(self) -> Path | None:
        published = resolve_published_model_path(self.destination)
        if published is None:
            return None
        try:
            manifest = json.loads((published / _INSTALL_MANIFEST).read_text(encoding="utf-8"))
            if not isinstance(manifest, dict):
                return None
            if manifest.get("repository") != MVP_EMBEDDING_MODEL:
                return None
            if manifest.get("revision") != BGE_M3_MODEL_REVISION:
                return None
            recorded_files = manifest.get("files")
            if not isinstance(recorded_files, list):
                return None
            actual = self._verify_files(published)
        except (FileNotFoundError, json.JSONDecodeError, OSError, LocalBgeM3InstallError):
            return None
        return published if recorded_files == actual else None

    def _verify_files(self, root: Path) -> list[dict[str, str | int]]:
        records: list[dict[str, str | int]] = []
        for item in self._files:
            path = root / item.path
            if path.is_symlink() or not path.is_file() or path.stat().st_size != item.size:
                raise LocalBgeM3InstallError(
                    "manifest_mismatch",
                    f"Required BGE-M3 file is missing or has the wrong size: {item.path}",
                )
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                while block := stream.read(1024 * 1024):
                    digest.update(block)
            sha256 = digest.hexdigest()
            if item.expected_sha256 is not None and sha256 != item.expected_sha256:
                raise LocalBgeM3InstallError(
                    "hash_mismatch", f"BGE-M3 file hash mismatch: {item.path}"
                )
            records.append({"path": item.path, "size": item.size, "sha256": sha256})
        return records

    @staticmethod
    def _write_manifest(root: Path, records: Sequence[dict[str, str | int]]) -> None:
        payload = {
            "repository": MVP_EMBEDDING_MODEL,
            "revision": BGE_M3_MODEL_REVISION,
            "files": list(records),
        }
        (root / _INSTALL_MANIFEST).write_text(
            json.dumps(payload, ensure_ascii=True, indent=2, sort_keys=True),
            encoding="utf-8",
        )

    def _publish(self, temporary: Path, version: Path) -> None:
        versions = self.destination / _VERSIONS_DIRECTORY
        versions.mkdir(parents=True, exist_ok=True)
        pointer_temporary = self.destination / f".{_CURRENT_POINTER}.{uuid4().hex}.tmp"
        try:
            os.replace(temporary, version)
            pointer_temporary.write_text(
                json.dumps(
                    {
                        "repository": MVP_EMBEDDING_MODEL,
                        "revision": BGE_M3_MODEL_REVISION,
                    },
                    ensure_ascii=True,
                    sort_keys=True,
                ),
                encoding="utf-8",
            )
            os.replace(pointer_temporary, self.destination / _CURRENT_POINTER)
        except OSError as error:
            self._unlink(pointer_temporary)
            if version.exists():
                self._cleanup_directory(version)
            raise LocalBgeM3InstallError(
                "publish_failed", "The verified BGE-M3 model could not be published."
            ) from error

    def _validate_destination(self) -> None:
        allowed = self.allowed_root.resolve()
        resolved = self.destination.resolve()
        if resolved == allowed or allowed not in resolved.parents:
            raise LocalBgeM3InstallError(
                "unsafe_destination", "BGE-M3 destination must stay below the allowed .venv root."
            )
        current = allowed
        relative_parts = resolved.relative_to(allowed).parts
        for part in relative_parts:
            current = current / part
            if current.exists() and (current.is_symlink() or os.path.isjunction(current)):
                raise LocalBgeM3InstallError(
                    "unsafe_destination", "BGE-M3 destination cannot cross a reparse point."
                )
        if not _COMMIT.fullmatch(BGE_M3_MODEL_REVISION):
            raise LocalBgeM3InstallError(
                "invalid_revision", "BGE-M3 revision must be an immutable commit."
            )

    def _cleanup_directory(self, root: Path) -> None:
        for item in self._files:
            self._unlink(root / item.path)
        self._unlink(root / _INSTALL_MANIFEST)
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
