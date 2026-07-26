"""Deterministic, bounded Redis key construction."""

from hashlib import sha256
import json
from typing import Mapping
from unicodedata import normalize


def normalize_question(question: str) -> str:
    return " ".join(normalize("NFKC", question).split())


def cache_key(*, namespace: str, workspace_id: str, parts: Mapping[str, object]) -> str:
    workspace = sha256(workspace_id.encode("utf-8")).hexdigest()[:16]
    payload = json.dumps(parts, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    digest = sha256(payload.encode("utf-8")).hexdigest()
    return f"anyrag:{namespace}:{workspace}:{digest}"
