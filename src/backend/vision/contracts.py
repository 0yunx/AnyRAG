"""Framework-neutral image understanding contracts for multimodal ingestion.

The vision channel is intentionally isolated from the main LLM channel
(``extractors/``): its own settings, client, and error taxonomy. Parsers call
``ImageDescriber`` synchronously because they already run inside
``asyncio.to_thread`` worker threads; implementations must not start or
require an event loop.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


IMAGE_TEXT_PREFIX = "[图片] "
IMAGE_FAILURE_PLACEHOLDER = "[图片理解失败]"


class VisionError(ValueError):
    """Base class for safe vision-channel failures."""


class VisionTemporaryError(VisionError):
    """A retryable provider failure: timeout, connection, rate limit, HTTP 5xx."""


class VisionPermanentError(VisionError):
    """A non-retryable failure: authentication, configuration, HTTP 4xx, empty content."""


@runtime_checkable
class ImageDescriber(Protocol):
    """Turn one image into faithful retrieval text (transcription + description)."""

    def describe(self, *, image_bytes: bytes, mime_type: str, hint: str) -> str:
        """Return non-empty text for one image or raise a typed VisionError."""
        ...
