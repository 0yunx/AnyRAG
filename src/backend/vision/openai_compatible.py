"""Synchronous OpenAI-compatible vision describer for multimodal ingestion.

This channel is fully isolated from the main LLM channel: it consumes
``VisionSettings`` (never ``LlmSettings``), builds its own sync client, and
raises the vision-specific error taxonomy from ``backend.vision.contracts``.
The client is synchronous because Parsers already run inside
``asyncio.to_thread`` worker threads.
"""

from __future__ import annotations

import base64
from typing import TYPE_CHECKING

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    OpenAI,
    RateLimitError,
)

from backend.vision.contracts import (
    VisionPermanentError,
    VisionTemporaryError,
)

if TYPE_CHECKING:
    from backend.composition import VisionSettings

_SYSTEM_PROMPT = (
    "You transcribe and describe one image from a business document for a retrieval "
    "knowledge base. Output faithful plain text: first transcribe all legible text in "
    "the image verbatim, then describe charts, diagrams, and visual structure in one "
    "short paragraph. Do not invent content that is not visible."
)
_SUPPORTED_MIME_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}


def _classify_provider_error(error: Exception) -> VisionTemporaryError | VisionPermanentError:
    if isinstance(error, (AuthenticationError, BadRequestError)):
        return VisionPermanentError("The vision endpoint rejected its configuration or content.")
    if isinstance(error, (APIConnectionError, APITimeoutError, RateLimitError)):
        return VisionTemporaryError("The vision endpoint is temporarily unavailable.")
    if isinstance(error, APIStatusError) and error.status_code >= 500:
        return VisionTemporaryError("The vision endpoint is temporarily unavailable.")
    return VisionPermanentError("The vision endpoint failed permanently.")


class OpenAICompatibleVisionDescriber:
    """Describe one image per call through an OpenAI-compatible chat endpoint."""

    def __init__(self, settings: "VisionSettings") -> None:
        self._client = OpenAI(
            api_key=settings.api_key,
            base_url=settings.base_url,
            timeout=settings.timeout_seconds,
            max_retries=0,
        )
        self._model = settings.model

    def describe(self, *, image_bytes: bytes, mime_type: str, hint: str) -> str:
        if not image_bytes:
            raise VisionPermanentError("The image payload is empty.")
        normalized_mime = mime_type.strip().casefold()
        if normalized_mime not in _SUPPORTED_MIME_TYPES:
            raise VisionPermanentError(f"Unsupported image media type: {mime_type}.")
        encoded = base64.b64encode(image_bytes).decode("ascii")
        try:
            response = self._client.chat.completions.create(
                model=self._model,
                messages=[
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "text",
                                "text": f"Image from document: {hint}",
                            },
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:{normalized_mime};base64,{encoded}",
                                },
                            },
                        ],
                    },
                ],
            )
        except (
            APIConnectionError,
            APIStatusError,
            APITimeoutError,
            AuthenticationError,
            BadRequestError,
            RateLimitError,
        ) as error:
            raise _classify_provider_error(error) from error
        content = response.choices[0].message.content if response.choices else None
        if not isinstance(content, str) or not content.strip():
            raise VisionPermanentError("The vision endpoint returned no content.")
        return content.strip()

    def close(self) -> None:
        self._client.close()
