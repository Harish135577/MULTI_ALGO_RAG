import io
import csv
import email
import zipfile
import logging
from email import policy
import fitz  # PyMuPDF
import pdfplumber
import docx
import openpyxl
import xlrd
from bs4 import BeautifulSoup
from pptx import Presentation
from striprtf.striprtf import rtf_to_text
from ebooklib import epub
import extract_msg
from PIL import Image
import pillow_heif

from analyzer import DocumentProfile, QuarantineError, analyze_document

pillow_heif.register_heif_opener()
logger = logging.getLogger("ucel")

_ocr_engine = None
MAX_PDF_OCR_PAGES = 5
MAX_ZIP_FILES = 25
MAX_ZIP_UNCOMPRESSED_BYTES = 50 * 1024 * 1024  # 50 MB zip-bomb cap


def _get_ocr():
    global _ocr_engine
    if _ocr_engine is None:
        from rapidocr_onnxruntime import RapidOCR
        _ocr_engine = RapidOCR()
    return _ocr_engine


def _run_ocr_on_image_bytes(img_bytes: bytes, is_heic: bool = False) -> str:
    if is_heic:
        img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        img_bytes = buf.getvalue()

    ocr = _get_ocr()
    result, _ = ocr(img_bytes)
    if not result:
        return ""
    lines = [item[1].strip() for item in result if item and len(item) > 1 and item[1]]
    return "\n".join(lines)


def _format_table(table: list[list]) -> str:
    lines = []
    for row in table:
        if not row:
            continue
        cleaned = [str(cell).strip().replace("\n", " ") if cell is not None else "" for cell in row]
        if any(cleaned):
            lines.append(" | ".join(cleaned))
    return "\n".join(lines)


def _clean_html(raw_html: str) -> str:
    soup = BeautifulSoup(raw_html, "lxml")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    return soup.get_text(separator="\n", strip=True)


def _extract_pdf_by_plan(file_bytes: bytes, profile: DocumentProfile) -> str:
    page_outputs = []
    ocr_pages = 0
    if profile.page_texts and all(path == "NATIVE" for path in profile.page_strategies):
        return "\n\n".join(profile.page_texts)
    fitz_doc = fitz.open(stream=file_bytes, filetype="pdf")
    plumber_pdf = None

    needs_plumber = "TABLE" in profile.page_strategies
    if needs_plumber:
        try:
            plumber_pdf = pdfplumber.open(io.BytesIO(file_bytes))
        except Exception as e:
            logger.warning(f"pdfplumber open failed for {profile.filename}: {e}")

    try:
        for idx, fitz_page in enumerate(fitz_doc):
            strategy = profile.page_strategies[idx] if idx < len(profile.page_strategies) else "NATIVE"
            page_text = profile.page_texts[idx] if profile.page_texts else fitz_page.get_text("text").strip()
            if strategy == "TABLE" and plumber_pdf and idx < len(plumber_pdf.pages):
                tables = plumber_pdf.pages[idx].extract_tables() or []
                page_text = "\n".join([page_text, *(_format_table(t) for t in tables if t)]).strip()

            if len(page_text) < 15:
                if ocr_pages >= MAX_PDF_OCR_PAGES:
                    profile.page_strategies[idx] = "OCR_SKIPPED"
                    profile.warning = f"OCR limited to {MAX_PDF_OCR_PAGES} pages. Some scanned text may be missing."
                else:
                    ocr_pages += 1
                    longest = max(fitz_page.rect.width, fitz_page.rect.height, 1)
                    dpi = min(150, int(2400 * 72 / longest))
                    if dpi < 1:
                        raise QuarantineError("PDF page exceeds safe OCR dimensions.")
                    pix = fitz_page.get_pixmap(dpi=dpi)
                    ocr_text = _run_ocr_on_image_bytes(pix.tobytes("png"))
                    page_text = f"{page_text}\n{ocr_text}".strip()

            if page_text:
                page_outputs.append(page_text)
    finally:
        fitz_doc.close()
        if plumber_pdf:
            plumber_pdf.close()

    return "\n\n".join(page_outputs).strip()


def _extract_docx(file_bytes: bytes, profile: DocumentProfile) -> str:
    doc = docx.Document(io.BytesIO(file_bytes))
    parts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        rows = [[cell.text.strip() for cell in row.cells] for row in table.rows]
        formatted = _format_table(rows)
        if formatted:
            parts.append(formatted)

    if profile.has_images:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            for name in zf.namelist():
                if name.startswith("word/media/") and name.lower().endswith((".png", ".jpg", ".jpeg", ".bmp", ".webp")):
                    try:
                        ocr_text = _run_ocr_on_image_bytes(zf.read(name))
                        if ocr_text:
                            parts.append(f"[Embedded Image Text]\n{ocr_text}")
                    except Exception:
                        continue
    return "\n\n".join(parts).strip()


def _extract_pptx(file_bytes: bytes, profile: DocumentProfile) -> str:
    prs = Presentation(io.BytesIO(file_bytes))
    parts = []
    for idx, slide in enumerate(prs.slides, start=1):
        slide_lines = [f"--- Slide {idx} ---"]
        for shape in slide.shapes:
            if shape.has_text_frame and shape.text_frame.text.strip():
                slide_lines.append(shape.text_frame.text.strip())
            if shape.has_table:
                rows = [[cell.text.strip() for cell in row.cells] for row in shape.table.rows]
                formatted = _format_table(rows)
                if formatted:
                    slide_lines.append(formatted)
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                slide_lines.append(f"[Speaker Notes] {notes}")
        if len(slide_lines) > 1:
            parts.append("\n".join(slide_lines))

    if profile.has_images:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            for name in zf.namelist():
                if name.startswith("ppt/media/") and name.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                    try:
                        ocr_text = _run_ocr_on_image_bytes(zf.read(name))
                        if ocr_text:
                            parts.append(f"[Slide Image OCR]\n{ocr_text}")
                    except Exception:
                        continue
    return "\n\n".join(parts).strip()


def _extract_xlsx(file_bytes: bytes) -> str:
    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
    parts = []
    try:
        for sheet in wb.worksheets:
            rows = [[str(c) if c is not None else "" for c in row] for row in sheet.iter_rows(values_only=True) if any(c is not None for c in row)]
            if rows:
                parts.append(f"Sheet: {sheet.title}\n" + _format_table(rows))
    finally:
        wb.close()
    return "\n\n".join(parts).strip()


def _extract_xls(file_bytes: bytes) -> str:
    wb = xlrd.open_workbook(file_contents=file_bytes)
    parts = []
    for sheet in wb.sheets():
        rows = [[str(sheet.cell_value(r, c)).strip() for c in range(sheet.ncols)] for r in range(sheet.nrows)]
        rows = [r for r in rows if any(r)]
        if rows:
            parts.append(f"Sheet: {sheet.name}\n" + _format_table(rows))
    return "\n\n".join(parts).strip()


def _extract_epub(file_bytes: bytes) -> str:
    book = epub.read_epub(io.BytesIO(file_bytes))
    parts = []
    for item in book.get_items():
        if item.get_type() == 9:  # ebooklib.ITEM_DOCUMENT
            text = _clean_html(item.get_content().decode("utf-8", errors="ignore"))
            if text:
                parts.append(text)
    return "\n\n".join(parts).strip()


def _extract_eml(file_bytes: bytes) -> str:
    msg = email.message_from_bytes(file_bytes, policy=policy.default)
    headers = [f"Subject: {msg.get('subject', '')}", f"From: {msg.get('from', '')}", f"Date: {msg.get('date', '')}"]
    body_parts = []
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype == "text/plain":
                body_parts.append(part.get_content())
            elif ctype == "text/html" and not body_parts:
                body_parts.append(_clean_html(part.get_content()))
    else:
        content = msg.get_content()
        body_parts.append(_clean_html(content) if msg.get_content_type() == "text/html" else str(content))
    return "\n".join(headers) + "\n\n" + "\n\n".join(str(b).strip() for b in body_parts if b).strip()


def _extract_msg(file_bytes: bytes) -> str:
    msg = extract_msg.Message(io.BytesIO(file_bytes))
    try:
        header = f"Subject: {msg.subject or ''}\nFrom: {msg.sender or ''}\nDate: {msg.date or ''}"
        body = (msg.body or "").strip()
        return f"{header}\n\n{body}".strip()
    finally:
        msg.close()


def _extract_zip(file_bytes: bytes) -> str:
    parts = []
    total_size = 0
    processed = 0
    with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
        for info in zf.infolist():
            if info.is_dir() or info.filename.startswith("__MACOSX/") or info.filename.lower().endswith(".zip"):
                continue
            if processed >= MAX_ZIP_FILES or total_size + info.file_size > MAX_ZIP_UNCOMPRESSED_BYTES:
                break
            total_size += info.file_size
            processed += 1
            try:
                inner_bytes = zf.read(info.filename)
                inner_profile = analyze_document(inner_bytes, info.filename)
                if inner_profile.level == "L4":
                    continue
                inner_text = extract_with_ucel(inner_bytes, inner_profile)
                if inner_text:
                    parts.append(f"=== Archive File: {info.filename} ===\n{inner_text}")
            except Exception:
                continue
    return "\n\n".join(parts).strip()


def extract_with_ucel(file_bytes: bytes, profile: DocumentProfile) -> str:
    if profile.level == "L4" or profile.recommended_path == "QUARANTINE":
        raise QuarantineError(profile.quarantine_reason or "Document quarantined by DIA.")

    ext = profile.extension

    if ext == "pdf":
        return _extract_pdf_by_plan(file_bytes, profile)
    if ext == "docx":
        return _extract_docx(file_bytes, profile)
    if ext == "pptx":
        return _extract_pptx(file_bytes, profile)
    if ext == "xlsx":
        return _extract_xlsx(file_bytes)
    if ext == "xls":
        return _extract_xls(file_bytes)
    if ext == "csv":
        decoded = file_bytes.decode("utf-8", errors="ignore")
        rows = [r for r in csv.reader(io.StringIO(decoded)) if any(c.strip() for c in r)]
        return _format_table(rows).strip()
    if ext in {"html", "htm", "xml"}:
        return _clean_html(file_bytes.decode("utf-8", errors="ignore"))
    if ext == "rtf":
        return rtf_to_text(file_bytes.decode("utf-8", errors="ignore")).strip()
    if ext == "epub":
        return _extract_epub(file_bytes)
    if ext == "eml":
        return _extract_eml(file_bytes)
    if ext == "msg":
        return _extract_msg(file_bytes)
    if ext == "zip":
        return _extract_zip(file_bytes)
    if profile.recommended_path == "OCR":
        return _run_ocr_on_image_bytes(file_bytes, is_heic=(ext == "heic")).strip()

    return file_bytes.decode("utf-8", errors="ignore").strip()