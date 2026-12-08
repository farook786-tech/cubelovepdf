from pathlib import Path
from typing import Callable

import pikepdf

from app.workers.engines.pdf_core import DocumentProcessingError, open_pdf_safe


def protect_pdf(
    input_path: Path,
    output_path: Path,
    password: str | None,
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict:
    if not password or len(password) < 1:
        raise DocumentProcessingError("Please provide a password to protect the PDF.")

    with open_pdf_safe(input_path) as pdf:
        if progress_cb:
            progress_cb(60, "Encrypting PDF with AES-256")
        pdf.save(
            output_path,
            encryption=pikepdf.Encryption(owner=password, user=password, R=6),
        )
    return {"encrypted": True, "algorithm": "AES-256"}


def unlock_pdf(
    input_path: Path,
    output_path: Path,
    password: str | None,
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict:
    if not password:
        raise DocumentProcessingError("Please enter the PDF password to unlock it.")

    with open_pdf_safe(input_path, password=password) as pdf:
        if progress_cb:
            progress_cb(70, "Removing password protection")
        pdf.save(output_path)
    return {"unlocked": True}
