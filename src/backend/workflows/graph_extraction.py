"""Validated entity/relation extraction contracts for one authoritative chunk."""

from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.core.graph import (
    EntityEvidence,
    RelationEvidence,
    normalize_display_name,
    normalize_entity_key,
    normalize_keywords,
)


class ExtractedEntity(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    name: str = Field(min_length=1)
    entity_type: str | None = None
    description: str = ""
    evidence: str = Field(min_length=1)


class ExtractedRelation(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    source: str = Field(min_length=1)
    target: str = Field(min_length=1)
    description: str = ""
    keywords: list[str] = Field(default_factory=list)
    evidence: str = Field(min_length=1)
    weight: int = Field(default=1, ge=1)


class ChunkGraphExtraction(BaseModel):
    model_config = ConfigDict(extra="ignore")

    entities: list[ExtractedEntity] = Field(default_factory=list)
    relations: list[ExtractedRelation] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_relation_endpoints(self) -> "ChunkGraphExtraction":
        entity_keys = {normalize_entity_key(entity.name) for entity in self.entities}
        for relation in self.relations:
            if (
                normalize_entity_key(relation.source) not in entity_keys
                or normalize_entity_key(relation.target) not in entity_keys
            ):
                raise ValueError(
                    "Every relation endpoint must reference an entity extracted from the same chunk."
                )
        return self

    def evidence(
        self, *, chunk_id: str
    ) -> tuple[tuple[EntityEvidence, ...], tuple[RelationEvidence, ...]]:
        entities = tuple(
            EntityEvidence(
                chunk_id=chunk_id,
                name=normalize_display_name(entity.name),
                entity_type=entity.entity_type or None,
                description=entity.description,
                evidence_text=entity.evidence,
            )
            for entity in self.entities
        )
        relations = tuple(
            RelationEvidence(
                chunk_id=chunk_id,
                source=relation.source,
                target=relation.target,
                description=relation.description,
                keywords=normalize_keywords(relation.keywords),
                weight=relation.weight,
                evidence_text=relation.evidence,
            )
            for relation in self.relations
        )
        return entities, relations


def validate_extraction_payload(payload: Mapping[str, Any]) -> ChunkGraphExtraction:
    """Revalidate provider/cache payloads through the same strict endpoint contract."""
    return ChunkGraphExtraction.model_validate(payload)


def extraction_json_schema() -> Mapping[str, Any]:
    return ChunkGraphExtraction.model_json_schema()


def validate_extraction_batch(
    payloads: Sequence[Mapping[str, Any]],
) -> tuple[ChunkGraphExtraction, ...]:
    return tuple(validate_extraction_payload(payload) for payload in payloads)
