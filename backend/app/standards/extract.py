"""Reading the text of an uploaded standards document. Runs in the worker, never in the API, with hard limits.

Accepted: PDF (pypdf), Word .docx (python-docx), Markdown and plain text (UTF-8). Nothing in a document is executed:
PDF scripts and Word macros are never run (a .docx cannot carry macros; .docm is not accepted). Scanned PDFs without a
text layer give no text and are reported as such rather than guessed at.
"""

import io
import zipfile

MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES = 300
MAX_CHARS = 400_000
KINDS = {  # extension -> (content type, reader)
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "md": "text/markdown",
    "txt": "text/plain",
}


class Unreadable(Exception):
    pass


def kind_of(filename: str, data: bytes) -> str:
    """The document's kind from its name, confirmed by its first bytes."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in KINDS:
        raise Unreadable("Use a PDF, Word (.docx), Markdown (.md) or text (.txt) file")
    if ext == "pdf" and not data.startswith(b"%PDF"):
        raise Unreadable("The file is named .pdf but is not a PDF")
    if ext == "docx" and not data.startswith(b"PK"):
        raise Unreadable("The file is named .docx but is not a Word document")
    if ext in ("md", "txt"):
        try:
            data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise Unreadable("Text files must be UTF-8") from exc
    return ext


def read(kind: str, data: bytes) -> tuple[str, int | None, bool]:
    """(text, pages, truncated)."""
    if len(data) > MAX_BYTES:
        raise Unreadable("The file is larger than 10 MB")
    pages: int | None = None
    if kind == "pdf":
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError

        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise Unreadable("The PDF is password-protected; upload an unprotected copy")
            pages = len(reader.pages)
            parts = [(page.extract_text() or "") for page in reader.pages[:MAX_PAGES]]
        except PdfReadError as exc:
            raise Unreadable(f"The PDF could not be read ({str(exc)[:80]})") from exc
        text = "\n\n".join(p.strip() for p in parts if p.strip())
        if not text.strip():
            raise Unreadable("The PDF has no text layer (a scan?); upload a text PDF or a Word document")
    elif kind == "docx":
        from docx import Document

        try:
            zipfile.ZipFile(io.BytesIO(data)).testzip()
            document = Document(io.BytesIO(data))
        except (zipfile.BadZipFile, KeyError, ValueError) as exc:
            raise Unreadable("The Word document could not be read") from exc
        lines = [p.text for p in document.paragraphs if p.text.strip()]
        for table in document.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells if c.text.strip()]
                if cells:
                    lines.append(" | ".join(cells))
        text = "\n".join(lines)
    else:
        text = data.decode("utf-8")
    text = text.replace("\x00", "").strip()
    if not text:
        raise Unreadable("The document has no text")
    truncated = len(text) > MAX_CHARS or (pages is not None and pages > MAX_PAGES)
    return text[:MAX_CHARS], pages, truncated
