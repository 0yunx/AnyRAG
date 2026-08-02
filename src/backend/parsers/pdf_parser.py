"""Offline text-first PDF Parser backed by PyMuPDF."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pymupdf

from backend.core.documents import (
    DocumentParseError,
    ParseDiagnostic,
    ParsedDocument,
    SourceFile,
    SourceSpan,
    TableData,
    TextBlock,
)
from backend.loaders.document_source import PDF_POLICY
from backend.loaders.source_file import derive_document_id
from backend.vision.contracts import (
    IMAGE_FAILURE_PLACEHOLDER,
    IMAGE_TEXT_PREFIX,
    ImageDescriber,
)

PDF_PARSER_ID = "pymupdf"
PDF_PARSER_VERSION = f"pymupdf-{pymupdf.VersionBind}-v1"
MAX_PDF_PAGES = 500
MAX_PDF_EXTRACTED_TEXT_BYTES = 20 * 1024 * 1024
DEFAULT_VISION_BUDGET = 50
DEFAULT_VISION_MAX_IMAGE_BYTES = 4 * 1024 * 1024
_IMAGE_MIME_BY_EXT = {
    "png": "image/png",
    "jpeg": "image/jpeg",
    "jpg": "image/jpeg",
    "webp": "image/webp",
}

pymupdf.no_recommend_layout()


class PdfParserError(DocumentParseError):
    """A safe PDF Parser failure."""


@dataclass(frozen=True)
class _PageBlock:
    x: float
    y: float
    kind: str
    text: str
    table_data: TableData | None = None


def _safe_title(metadata: dict[str, Any], file_name: str) -> str:
    raw = metadata.get("title")
    if (
        isinstance(raw, str)
        # PyMuPDF projects embedded NUL metadata as a middle dot.
        and "·" not in raw
        and not any(unicodedata.category(character).startswith("C") for character in raw)
    ):
        normalized = " ".join(raw.split())
        if normalized and len(normalized) <= 256:
            return normalized
    return Path(file_name).stem


def _center_is_inside(
    block: tuple[float, float, float, float], table: tuple[float, ...]
) -> bool:
    center_x = (block[0] + block[2]) / 2
    center_y = (block[1] + block[3]) / 2
    return table[0] <= center_x <= table[2] and table[1] <= center_y <= table[3]


def _table_page_blocks(page: pymupdf.Page) -> tuple[list[_PageBlock], list[tuple[float, ...]]]:
    output: list[_PageBlock] = []
    rectangles: list[tuple[float, ...]] = []
    try:
        tables = page.find_tables().tables
    except Exception:
        return output, rectangles
    for table in tables:
        extracted = table.extract()
        rows = tuple(
            tuple("" if cell is None else str(cell).strip() for cell in row)
            for row in extracted
        )
        if not rows or not any(any(cell for cell in row) for row in rows):
            continue
        width = len(rows[0])
        rectangular = width > 0 and all(len(row) == width for row in rows)
        headers = rows[0] if rectangular else ()
        reliable = (
            rectangular
            and all(headers)
            and len(set(header.casefold() for header in headers)) == len(headers)
            and all(cell is not None for row in extracted for cell in row)
        )
        faithful = "\n".join(" | ".join(row) for row in rows) + "\n"
        data = (
            TableData(
                state="structured",
                faithful_text=faithful,
                headers=headers,
                rows=rows[1:],
            )
            if reliable
            else TableData(state="text_only", faithful_text=faithful)
        )
        bbox = tuple(float(value) for value in table.bbox)
        rectangles.append(bbox)
        output.append(_PageBlock(bbox[0], bbox[1], "table", faithful, data))
    return output, rectangles


def _page_blocks(page: pymupdf.Page) -> tuple[_PageBlock, ...]:
    table_blocks, table_rectangles = _table_page_blocks(page)
    output = list(table_blocks)
    for item in page.get_text("blocks", sort=True):
        if len(item) < 7 or int(item[6]) != 0:
            continue
        bbox = (
            float(item[0]),
            float(item[1]),
            float(item[2]),
            float(item[3]),
        )
        if any(_center_is_inside(bbox, table_bbox) for table_bbox in table_rectangles):
            continue
        normalized = str(item[4]).replace("\r\n", "\n").replace("\r", "\n").strip()
        if normalized:
            output.append(_PageBlock(bbox[0], bbox[1], "prose", normalized + "\n"))
    return tuple(sorted(output, key=lambda block: (block.y, block.x, block.kind)))


def _downgrade_cross_page_tables(
    pages: list[tuple[int, tuple[_PageBlock, ...], bool]],
) -> list[tuple[int, tuple[_PageBlock, ...], bool]]:
    page_blocks = [list(blocks) for _, blocks, _ in pages]
    for page_index in range(len(page_blocks) - 1):
        left_tables = [
            index for index, block in enumerate(page_blocks[page_index]) if block.kind == "table"
        ]
        right_tables = [
            index
            for index, block in enumerate(page_blocks[page_index + 1])
            if block.kind == "table"
        ]
        if not left_tables or not right_tables:
            continue
        left_index = left_tables[-1]
        right_index = right_tables[0]
        left = page_blocks[page_index][left_index]
        right = page_blocks[page_index + 1][right_index]
        left_data = left.table_data
        right_data = right.table_data
        if (
            left_data is None
            or right_data is None
            or left_data.state != "structured"
            or right_data.state != "structured"
            or tuple(header.casefold() for header in left_data.headers)
            != tuple(header.casefold() for header in right_data.headers)
        ):
            continue
        page_blocks[page_index][left_index] = replace(
            left,
            table_data=TableData(state="text_only", faithful_text=left_data.faithful_text),
        )
        page_blocks[page_index + 1][right_index] = replace(
            right,
            table_data=TableData(state="text_only", faithful_text=right_data.faithful_text),
        )
    return [
        (page_number, tuple(page_blocks[index]), has_image)
        for index, (page_number, _blocks, has_image) in enumerate(pages)
    ]


def _page_images(
    page: pymupdf.Page, document: pymupdf.Document
) -> tuple[tuple[bytes, str], ...]:
    """Extract deduplicated vision-describable embedded images from one page."""
    output: list[tuple[bytes, str]] = []
    seen: set[int] = set()
    for info in page.get_images(full=True):
        xref = int(info[0])
        if xref in seen:
            continue
        seen.add(xref)
        try:
            extracted = document.extract_image(xref)
        except Exception:
            continue
        mime = _IMAGE_MIME_BY_EXT.get(str(extracted.get("ext", "")).casefold())
        image = extracted.get("image")
        if mime is None or not isinstance(image, bytes) or not image:
            continue
        output.append((image, mime))
    return tuple(output)


@dataclass(frozen=True)
class PdfParser:
    image_describer: ImageDescriber | None = None
    vision_budget: int = DEFAULT_VISION_BUDGET
    vision_max_image_bytes: int = DEFAULT_VISION_MAX_IMAGE_BYTES
    vision_concurrency: int = 2
    parser_id: str = PDF_PARSER_ID
    parser_version: str = PDF_PARSER_VERSION
    supported_media_types: tuple[str, ...] = (PDF_POLICY.media_type,)
    supported_extensions: tuple[str, ...] = (PDF_POLICY.extension,)

    def _describe_pages(
        self,
        page_images: list[tuple[tuple[bytes, str], ...]],
        source: SourceFile,
    ) -> tuple[tuple[tuple[str, ...], ...], dict[int, list[str]]]:
        """Describe embedded images with bounded concurrency; failures degrade.

        Returns per-page vision block texts plus per-page-index diagnostic codes.
        The describer runs on a small thread pool because the Parser itself
        already runs inside ``asyncio.to_thread``; ``pool.map`` preserves image
        order so output stays deterministic.
        """
        from concurrent.futures import ThreadPoolExecutor

        assert self.image_describer is not None
        describer = self.image_describer
        jobs: list[tuple[int, bytes, str]] = []
        diagnostics: dict[int, list[str]] = {}
        used = 0
        for page_index, images in enumerate(page_images):
            for image_bytes, mime in images:
                if used >= self.vision_budget or len(image_bytes) > self.vision_max_image_bytes:
                    diagnostics.setdefault(page_index, []).append("VISION_IMAGE_SKIPPED")
                    continue
                used += 1
                jobs.append((page_index, image_bytes, mime))

        def _describe(job: tuple[int, bytes, str]) -> str | None:
            _page_index, image_bytes, mime = job
            try:
                text = describer.describe(
                    image_bytes=image_bytes,
                    mime_type=mime,
                    hint=source.file_name,
                ).strip()
            except Exception:
                return None
            return text or None

        texts: list[list[str]] = [[] for _ in page_images]
        if jobs:
            with ThreadPoolExecutor(
                max_workers=min(self.vision_concurrency, len(jobs))
            ) as pool:
                results = list(pool.map(_describe, jobs))
            for (page_index, _image_bytes, _mime), text in zip(jobs, results):
                if text is None:
                    diagnostics.setdefault(page_index, []).append("VISION_DESCRIBE_FAILED")
                    texts[page_index].append(IMAGE_FAILURE_PLACEHOLDER + "\n")
                else:
                    texts[page_index].append(IMAGE_TEXT_PREFIX + text + "\n")
        return tuple(tuple(page_texts) for page_texts in texts), diagnostics

    def parse(self, source: SourceFile) -> tuple[ParsedDocument, ...]:
        if len(source.content) > PDF_POLICY.max_bytes:
            raise PdfParserError("SOURCE_LIMIT_EXCEEDED", "The PDF byte limit was exceeded.")
        try:
            document = pymupdf.open(stream=source.content, filetype="pdf")
        except Exception as error:
            raise PdfParserError("INVALID_PDF", "The PDF document is invalid.") from error
        try:
            if document.needs_pass:
                raise PdfParserError(
                    "PDF_PASSWORD_REQUIRED",
                    "The PDF requires a password and cannot be opened.",
                )
            if document.page_count > MAX_PDF_PAGES:
                raise PdfParserError("SOURCE_LIMIT_EXCEEDED", "The PDF page limit was exceeded.")
            title = _safe_title(document.metadata, source.file_name)
            page_results: list[tuple[int, tuple[_PageBlock, ...], bool]] = []
            page_images: list[tuple[tuple[bytes, str], ...]] = []
            any_image = False
            for page_index in range(document.page_count):
                page = document.load_page(page_index)
                parsed_page_blocks = _page_blocks(page)
                extracted = _page_images(page, document) if self.image_describer else ()
                has_image = bool(page.get_images(full=True))
                any_image = any_image or has_image
                page_results.append((page_index + 1, parsed_page_blocks, has_image))
                page_images.append(extracted)
            page_results = _downgrade_cross_page_tables(page_results)
        except PdfParserError:
            raise
        except Exception as error:
            raise PdfParserError("INVALID_PDF", "The PDF document is invalid.") from error
        finally:
            document.close()

        vision_texts: tuple[tuple[str, ...], ...] = ()
        vision_diagnostics: dict[int, list[str]] = {}
        if self.image_describer is not None:
            vision_texts, vision_diagnostics = self._describe_pages(page_images, source)

        if not any(blocks for _, blocks, _ in page_results) and not any(
            texts for texts in vision_texts
        ):
            code = "OCR_REQUIRED" if any_image else "EMPTY_DOCUMENT"
            message = (
                "The PDF contains only raster content and requires OCR."
                if any_image
                else "The PDF contains no extractable content."
            )
            raise PdfParserError(code, message)

        document_id = derive_document_id(
            workspace_id=source.workspace_id,
            file_name=source.file_name,
        )
        output_blocks: list[TextBlock] = []
        diagnostics: list[ParseDiagnostic] = []
        cursor = 0
        extracted_bytes = 0
        for page_index, (page_number, page_blocks, has_image) in enumerate(page_results):
            texts = vision_texts[page_index] if vision_texts else ()
            if not page_blocks and not texts:
                diagnostics.append(
                    ParseDiagnostic(
                        code="OCR_SKIPPED_PAGE" if has_image else "EMPTY_PAGE_SKIPPED",
                        severity="warning",
                        source_id=source.source_id,
                        relative_locator=source.relative_path,
                        page_number=page_number,
                    )
                )
                continue
            for code in vision_diagnostics.get(page_index, ()):
                diagnostics.append(
                    ParseDiagnostic(
                        code=code,
                        severity="warning",
                        source_id=source.source_id,
                        relative_locator=source.relative_path,
                        page_number=page_number,
                    )
                )
            for parsed in page_blocks:
                extracted_bytes += len(parsed.text.encode("utf-8"))
                if extracted_bytes > MAX_PDF_EXTRACTED_TEXT_BYTES:
                    raise PdfParserError(
                        "SOURCE_LIMIT_EXCEEDED",
                        "The extracted PDF text limit was exceeded.",
                    )
                end = cursor + len(parsed.text)
                output_blocks.append(
                    TextBlock(
                        block_id=f"{document_id}:b{len(output_blocks)}",
                        block_index=len(output_blocks),
                        kind="table" if parsed.kind == "table" else "prose",
                        text=parsed.text,
                        heading_path=(),
                        spans=(
                            SourceSpan(
                                source_id=source.source_id,
                                relative_locator=source.relative_path,
                                page_number=page_number,
                                start_offset=cursor,
                                end_offset=end,
                                offset_basis="parsed_character",
                            ),
                        ),
                        table_data=parsed.table_data,
                    )
                )
                cursor = end
            for text in texts:
                extracted_bytes += len(text.encode("utf-8"))
                if extracted_bytes > MAX_PDF_EXTRACTED_TEXT_BYTES:
                    raise PdfParserError(
                        "SOURCE_LIMIT_EXCEEDED",
                        "The extracted PDF text limit was exceeded.",
                    )
                end = cursor + len(text)
                output_blocks.append(
                    TextBlock(
                        block_id=f"{document_id}:b{len(output_blocks)}",
                        block_index=len(output_blocks),
                        kind="prose",
                        text=text,
                        heading_path=(),
                        spans=(
                            SourceSpan(
                                source_id=source.source_id,
                                relative_locator=source.relative_path,
                                page_number=page_number,
                                start_offset=cursor,
                                end_offset=end,
                                offset_basis="parsed_character",
                            ),
                        ),
                    )
                )
                cursor = end
        return (
            ParsedDocument(
                document_id=document_id,
                source_id=source.source_id,
                logical_key="root",
                parser_id=self.parser_id,
                parser_version=self.parser_version,
                content_hash=source.content_hash,
                blocks=tuple(output_blocks),
                source_boundaries=tuple(range(cursor + 1)),
                title=title,
                diagnostics=tuple(diagnostics),
            ),
        )
