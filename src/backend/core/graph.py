"""Pure identity and evidence contracts for entity/relation graph indexing."""

from dataclasses import dataclass
from hashlib import sha256
import re
import unicodedata
from typing import Iterable

DEFAULT_WORKSPACE_ID = "default"
_WHITESPACE = re.compile(r"\s+")


class GraphValidationError(ValueError):
    """Raised when extracted graph data cannot form a stable logical record."""


def normalize_display_name(value: str) -> str:
    """Normalize presentation text without discarding its human-readable casing."""
    normalized = _WHITESPACE.sub(" ", unicodedata.normalize("NFKC", value).strip())
    if not normalized:
        raise GraphValidationError("Entity names must not be blank.")
    return normalized


def normalize_entity_key(value: str) -> str:
    """Return the conservative identity key used by stable entity IDs."""
    return normalize_display_name(value).casefold()


def stable_hash(value: str) -> str:
    """Return a deterministic, collision-resistant lowercase identifier component."""
    return sha256(value.encode("utf-8")).hexdigest()


def entity_logical_id(name: str) -> str:
    return f"ent-{stable_hash(normalize_entity_key(name))}"


def canonical_relation_endpoints(source: str, target: str) -> tuple[str, str]:
    """Canonicalize the schema-v1 undirected relation endpoint pair."""
    source_key = normalize_entity_key(source)
    target_key = normalize_entity_key(target)
    if source_key == target_key:
        raise GraphValidationError("A relation must connect two distinct entities.")
    if source_key < target_key:
        return source_key, target_key
    return target_key, source_key


def relation_logical_id(source: str, target: str) -> str:
    canonical_source, canonical_target = canonical_relation_endpoints(source, target)
    return f"rel-{stable_hash(canonical_source + '\0' + canonical_target)}"


def normalize_keywords(values: Iterable[str]) -> tuple[str, ...]:
    """Normalize, deduplicate, and deterministically order relation keywords."""
    normalized = {
        _WHITESPACE.sub(" ", unicodedata.normalize("NFKC", value).strip())
        for value in values
    }
    return tuple(sorted((value for value in normalized if value), key=lambda item: item.casefold()))


@dataclass(frozen=True)
class EntityEvidence:
    chunk_id: str
    name: str
    entity_type: str | None
    description: str
    evidence_text: str = ""

    @property
    def entity_id(self) -> str:
        return entity_logical_id(self.name)


@dataclass(frozen=True)
class RelationEvidence:
    chunk_id: str
    source: str
    target: str
    description: str
    keywords: tuple[str, ...] = ()
    weight: int = 1
    evidence_text: str = ""

    def __post_init__(self) -> None:
        if self.weight < 1:
            raise GraphValidationError("Relation evidence weight must be positive.")

    @property
    def relation_id(self) -> str:
        return relation_logical_id(self.source, self.target)
