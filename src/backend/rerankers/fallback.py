"""One-pass remote reranking with installed-local and unreranked fallbacks."""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from importlib import import_module
import json
from pathlib import Path
from typing import Any, Protocol

from backend.core.contracts import RerankerReport
from backend.retrievers.mixed_retriever import RetrievedContext
from backend.rerankers.local_installer import (
    ALLOWED_MODEL_REPOSITORY,
    PINNED_MODEL_REVISION,
    resolve_published_model_path,
)


class Reranker(Protocol):
    async def rerank(
        self, *, question: str, contexts: Sequence[RetrievedContext], top_n: int
    ) -> Sequence[int]: ...


@dataclass(frozen=True)
class RerankOutcome:
    contexts: tuple[RetrievedContext, ...]
    report: RerankerReport


class FallbackReranker:
    def __init__(
        self, *, remote: Reranker | None, local: Reranker | None
    ) -> None:
        self._remote = remote
        self._local = local

    async def rerank(
        self, *, question: str, contexts: Sequence[RetrievedContext], top_n: int
    ) -> RerankOutcome:
        if not contexts:
            return RerankOutcome((), RerankerReport("not_requested"))
        remote_error: Exception | None = None
        if self._remote is not None:
            try:
                ordered = await self._remote.rerank(
                    question=question, contexts=contexts, top_n=top_n
                )
                return RerankOutcome(
                    self._select(contexts, ordered, top_n),
                    RerankerReport("remote"),
                )
            except Exception as error:
                remote_error = error
        if self._local is not None:
            try:
                ordered = await self._local.rerank(
                    question=question, contexts=contexts, top_n=top_n
                )
                return RerankOutcome(
                    self._select(contexts, ordered, top_n),
                    RerankerReport(
                        "local",
                        degraded=remote_error is not None,
                        reason=(
                            f"remote:{type(remote_error).__name__}"
                            if remote_error is not None
                            else None
                        ),
                    ),
                )
            except Exception as local_error:
                reason = f"local:{type(local_error).__name__}"
                if remote_error is not None:
                    reason = f"remote:{type(remote_error).__name__};{reason}"
                return RerankOutcome(
                    tuple(contexts[:top_n]),
                    RerankerReport("unavailable", degraded=True, reason=reason),
                )
        reason = (
            f"remote:{type(remote_error).__name__}"
            if remote_error is not None
            else "reranker_not_configured"
        )
        return RerankOutcome(
            tuple(contexts[:top_n]),
            RerankerReport("unavailable", degraded=True, reason=reason),
        )

    @staticmethod
    def _select(
        contexts: Sequence[RetrievedContext], ordered: Sequence[int], top_n: int
    ) -> tuple[RetrievedContext, ...]:
        selected: list[RetrievedContext] = []
        seen: set[int] = set()
        for index in ordered:
            if index in seen or not 0 <= index < len(contexts):
                raise ValueError("Reranker returned an invalid candidate index.")
            seen.add(index)
            selected.append(contexts[index])
            if len(selected) == top_n:
                break
        return tuple(selected)


class LocalBgeReranker:
    """Load an already-installed CrossEncoder without network access."""

    def __init__(self, *, model_path: Path, device: str = "auto") -> None:
        self._model_path = model_path
        self._device = device
        self._model: Any | None = None
        self._loaded_path: Path | None = None

    def _load(self) -> Any:
        published_path = resolve_published_model_path(self._model_path)
        if published_path is None:
            raise FileNotFoundError("The local reranker installation is incomplete.")
        required = ("config.json", "tokenizer_config.json")
        if any(not (published_path / name).is_file() for name in required):
            raise FileNotFoundError("The local reranker installation is incomplete.")
        if not any(
            (published_path / name).is_file()
            for name in ("model.safetensors", "pytorch_model.bin")
        ):
            raise FileNotFoundError("The local reranker weights are unavailable.")
        try:
            install_record = json.loads(
                (published_path / "install-manifest.json").read_text(encoding="utf-8")
            )
        except (FileNotFoundError, json.JSONDecodeError, OSError) as error:
            raise FileNotFoundError("The local reranker was not published by the installer.") from error
        if not isinstance(install_record, dict) or (
            install_record.get("repository") != ALLOWED_MODEL_REPOSITORY
            or install_record.get("revision") != PINNED_MODEL_REVISION
        ):
            raise FileNotFoundError("The local reranker install manifest is not allowlisted.")
        if self._model is None or self._loaded_path != published_path:
            cross_encoder = getattr(import_module("sentence_transformers"), "CrossEncoder")
            device = None if self._device == "auto" else self._device
            self._model = cross_encoder(
                str(published_path), device=device, local_files_only=True
            )
            self._loaded_path = published_path
        return self._model

    async def rerank(
        self, *, question: str, contexts: Sequence[RetrievedContext], top_n: int
    ) -> Sequence[int]:
        model = await asyncio.to_thread(self._load)
        pairs = [(question, context.chunk.text) for context in contexts]
        scores = await asyncio.to_thread(model.predict, pairs)
        ranked = sorted(range(len(contexts)), key=lambda index: float(scores[index]), reverse=True)
        return ranked[:top_n]

