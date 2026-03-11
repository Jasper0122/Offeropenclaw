"""
Extract plain text from email attachments.

Supported: .pdf (via PyMuPDF), .txt, .docx (via python-docx).
"""
import base64
import io
import re
from email import message_from_bytes
from email.message import Message


def extract_cv_text(attachment: dict) -> str:
    """
    Given an attachment dict {filename, mime_type, data (bytes)},
    return the best-effort plain-text content.
    """
    filename: str = attachment.get("filename", "").lower()
    data: bytes = attachment.get("data", b"")

    if not data:
        return ""

    if filename.endswith(".pdf"):
        return _pdf_to_text(data)
    elif filename.endswith(".docx"):
        return _docx_to_text(data)
    elif filename.endswith((".txt", ".md", ".tex")):
        return data.decode("utf-8", errors="replace")
    else:
        # Best-effort UTF-8 decode for unknown types
        try:
            return data.decode("utf-8", errors="replace")
        except Exception:
            return ""


def extract_attachments_from_raw(raw_email: bytes) -> list[dict]:
    """
    Parse raw RFC 2822 email bytes and return all attachments as dicts.
    Each dict: {filename, mime_type, data (bytes)}
    """
    msg: Message = message_from_bytes(raw_email)
    return _collect_parts(msg)


def _collect_parts(msg: Message) -> list[dict]:
    results = []
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_maintype() == "multipart":
                continue
            disposition = str(part.get("Content-Disposition", ""))
            if "attachment" in disposition or "inline" in disposition:
                filename = part.get_filename() or ""
                mime_type = part.get_content_type()
                payload = part.get_payload(decode=True) or b""
                if payload:
                    results.append({
                        "filename": filename,
                        "mime_type": mime_type,
                        "data": payload,
                    })
    return results


def _pdf_to_text(data: bytes) -> str:
    try:
        import fitz  # PyMuPDF
        doc = fitz.open(stream=data, filetype="pdf")
        pages = [page.get_text() for page in doc]
        doc.close()
        return "\n".join(pages)
    except ImportError:
        return "(PDF parsing requires PyMuPDF: pip install pymupdf)"
    except Exception as exc:
        return f"(PDF parse error: {exc})"


def _docx_to_text(data: bytes) -> str:
    try:
        import docx
        doc = docx.Document(io.BytesIO(data))
        return "\n".join(p.text for p in doc.paragraphs)
    except ImportError:
        return "(DOCX parsing requires python-docx: pip install python-docx)"
    except Exception as exc:
        return f"(DOCX parse error: {exc})"
