import io
import zipfile
from dataclasses import dataclass, field
from typing import List, Optional
import fitz  # PyMuPDF
import docx
import openpyxl


class QuarantineError(Exception):
    """Raised for L4 (encrypted, corrupted, or unsupported proprietary) documents."""
    def __init__(self, reason: str, level: str = "L4"):
        self.reason = reason
        self.level = level
        super().__init__(f"[{level} QUARANTINE] {reason}")


@dataclass
class DocumentProfile:
    filename: str
    extension: str
    level: str                      # L0, L1, L2, L3, L4, L5
    recommended_path: str           # NATIVE, TABLE, OCR, HYBRID, ARCHIVE, QUARANTINE
    pages: int = 1
    has_text_layer: bool = False
    has_tables: bool = False
    has_images: bool = False
    encrypted: bool = False
    corrupted: bool = False
    quarantine_reason: Optional[str] = None
    warning: str | None = None
    page_texts: list[str] = field(default_factory=list)
    page_strategies: List[str] = field(default_factory=list)


IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "bmp", "tiff", "heic"}
NATIVE_TEXT_EXTENSIONS = {"txt", "md", "log", "json", "yaml", "yml", "ini", "conf", "tex"}
WEB_MARKUP_EXTENSIONS = {"html", "htm", "xml"}
EMAIL_EXTENSIONS = {"eml", "msg"}
UNSUPPORTED_PROPRIETARY = {"doc", "dwg", "mobi", "azw", "azw3"}


def _analyze_pdf(file_bytes: bytes, filename: str) -> DocumentProfile:
    try:
        doc = fitz.open(stream=file_bytes, filetype="pdf")
    except Exception as e:
        return DocumentProfile(
            filename=filename, extension="pdf", level="L4", recommended_path="QUARANTINE",
            pages=0, corrupted=True, quarantine_reason=f"Corrupted PDF stream: {str(e)}",
        )

    try:
        if doc.is_encrypted:
            return DocumentProfile(
                filename=filename, extension="pdf", level="L4", recommended_path="QUARANTINE",
                pages=len(doc), encrypted=True, quarantine_reason="Password-protected / encrypted PDF.",
            )

        num_pages = len(doc)
        if num_pages == 0:
            return DocumentProfile(
                filename=filename, extension="pdf", level="L4", recommended_path="QUARANTINE",
                pages=0, corrupted=True, quarantine_reason="PDF contains 0 pages.",
            )

        page_texts: list[str] = []
        page_strategies: list[str] = []
        any_text = any_tables = any_images = False

        for page in doc:
            text = (page.get_text("text") or "").strip()
            images = page.get_images(full=False)
            page_texts.append(text)

            has_page_text = len(text) >= 15
            has_page_images = len(images) > 0
            has_page_grid = has_page_text and len(page.get_cdrawings()) >= 8

            any_text = any_text or has_page_text
            any_images = any_images or has_page_images
            any_tables = any_tables or has_page_grid

            if not has_page_text:
                page_strategies.append("OCR")
            elif has_page_grid:
                page_strategies.append("TABLE")
            else:
                page_strategies.append("NATIVE")

        unique_paths = set(page_strategies)
        if len(unique_paths) > 1:
            level, path = "L5", "HYBRID"
        elif unique_paths == {"OCR"}:
            level, path = "L2", "OCR"
        elif unique_paths == {"TABLE"}:
            level, path = "L1", "TABLE"
        elif any_images:
            level, path = "L3", "HYBRID"
        else:
            level, path = "L0", "NATIVE"

        return DocumentProfile(
            filename=filename, extension="pdf", level=level, recommended_path=path,
            pages=num_pages, has_text_layer=any_text, has_tables=any_tables,
            has_images=any_images, page_strategies=page_strategies, page_texts=page_texts,
        )
    finally:
        doc.close()


def _analyze_docx(file_bytes: bytes, filename: str) -> DocumentProfile:
    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            media_files = [n for n in zf.namelist() if n.startswith("word/media/")]
        doc = docx.Document(io.BytesIO(file_bytes))
    except Exception as e:
        return DocumentProfile(
            filename=filename, extension="docx", level="L4", recommended_path="QUARANTINE",
            corrupted=True, quarantine_reason=f"Malformed or encrypted DOCX: {str(e)}",
        )

    has_tables = len(doc.tables) > 0
    has_images = len(media_files) > 0
    if has_images:
        return DocumentProfile(filename=filename, extension="docx", level="L3", recommended_path="HYBRID", has_text_layer=True, has_tables=has_tables, has_images=True)
    if has_tables:
        return DocumentProfile(filename=filename, extension="docx", level="L1", recommended_path="TABLE", has_text_layer=True, has_tables=True)
    return DocumentProfile(filename=filename, extension="docx", level="L0", recommended_path="NATIVE", has_text_layer=True)


def _analyze_pptx(file_bytes: bytes, filename: str) -> DocumentProfile:
    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            names = zf.namelist()
            slides = [n for n in names if n.startswith("ppt/slides/slide") and n.endswith(".xml")]
            media = [n for n in names if n.startswith("ppt/media/")]
    except Exception as e:
        return DocumentProfile(
            filename=filename, extension="pptx", level="L4", recommended_path="QUARANTINE",
            corrupted=True, quarantine_reason=f"Malformed or encrypted PPTX: {str(e)}",
        )

    has_images = len(media) > 0
    return DocumentProfile(
        filename=filename, extension="pptx",
        level="L3" if has_images else "L1",
        recommended_path="HYBRID" if has_images else "TABLE",
        pages=max(1, len(slides)), has_text_layer=True, has_images=has_images,
    )


def _analyze_xlsx(file_bytes: bytes, filename: str) -> DocumentProfile:
    try:
        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
        sheet_count = len(wb.sheetnames)
        wb.close()
    except Exception as e:
        return DocumentProfile(
            filename=filename, extension="xlsx", level="L4", recommended_path="QUARANTINE",
            corrupted=True, quarantine_reason=f"Malformed or encrypted XLSX: {str(e)}",
        )
    return DocumentProfile(filename=filename, extension="xlsx", level="L1", recommended_path="TABLE", pages=sheet_count, has_text_layer=True, has_tables=True)


def analyze_document(file_bytes: bytes, filename: str) -> DocumentProfile:
    if not file_bytes or len(file_bytes) == 0:
        return DocumentProfile(
            filename=filename, extension="", level="L4", recommended_path="QUARANTINE",
            pages=0, corrupted=True, quarantine_reason="Uploaded file is empty (0 bytes).",
        )

    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""

    if ext == "pdf":
        return _analyze_pdf(file_bytes, filename)
    if ext == "docx":
        return _analyze_docx(file_bytes, filename)
    if ext == "pptx":
        return _analyze_pptx(file_bytes, filename)
    if ext == "xlsx":
        return _analyze_xlsx(file_bytes, filename)
    if ext in {"xls", "csv"}:
        return DocumentProfile(filename=filename, extension=ext, level="L1", recommended_path="TABLE", has_text_layer=True, has_tables=True)
    if ext in NATIVE_TEXT_EXTENSIONS or ext in WEB_MARKUP_EXTENSIONS or ext in {"rtf", "epub"} or ext in EMAIL_EXTENSIONS:
        return DocumentProfile(filename=filename, extension=ext, level="L0", recommended_path="NATIVE", has_text_layer=True)
    if ext in IMAGE_EXTENSIONS:
        return DocumentProfile(filename=filename, extension=ext, level="L2", recommended_path="OCR", has_text_layer=False, has_images=True)
    if ext == "zip":
        return DocumentProfile(filename=filename, extension="zip", level="L5", recommended_path="ARCHIVE", has_text_layer=True)
    if ext in UNSUPPORTED_PROPRIETARY:
        return DocumentProfile(
            filename=filename, extension=ext, level="L4", recommended_path="QUARANTINE",
            quarantine_reason=f"Proprietary format (.{ext}) requires external conversion to PDF/DOCX/EPUB before ingestion.",
        )

    return DocumentProfile(
        filename=filename, extension=ext, level="L4", recommended_path="QUARANTINE",
        corrupted=True, quarantine_reason=f"Unsupported file format: .{ext}",
    )