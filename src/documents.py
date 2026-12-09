"""Lightweight PDF text extractor using PyMuPDF (for occasional vehicle/machinery documents)."""

from pathlib import Path
from typing import Optional

import pymupdf


def extract_pdf_text(
    pdf_path: Path,
    start_page: int = 1,
    end_page: Optional[int] = None,
    max_pages: int = 20,
) -> dict:
    doc = pymupdf.open(str(pdf_path))
    try:
        total = len(doc)
        if total == 0:
            return {"total_pages": 0, "pages_read": [], "text": ""}
        s_idx = max(0, start_page - 1)
        e_idx = min(total - 1, (end_page - 1) if end_page is not None else (s_idx + max(1, max_pages) - 1))
        pages_read: list[int] = []
        chunks: list[str] = []
        for idx in range(s_idx, e_idx + 1):
            pnum = idx + 1
            txt = (doc[idx].get_text("text") or "").strip()
            pages_read.append(pnum)
            chunks.append(f"--- Seite {pnum} ---\n{txt}")
        return {
            "total_pages": total,
            "start_page": s_idx + 1,
            "end_page": e_idx + 1,
            "pages_read": pages_read,
            "text": "\n\n".join(chunks),
        }
    finally:
        doc.close()
