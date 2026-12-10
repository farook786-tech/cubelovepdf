import time
from pathlib import Path

import pytest
from reportlab.pdfgen import canvas

from app.config import settings
from app.workers.engines.doc_extract import pdf_to_excel
from app.workers.engines.pdf_core import DocumentProcessingError, run_program


def test_run_program_stops_on_cancel():
    start = time.monotonic()
    with pytest.raises(DocumentProcessingError, match="cancelled"):
        run_program(["sleep", "60"], cancel_cb=lambda: time.monotonic() - start > 1)
    assert time.monotonic() - start < 5


def test_run_program_stops_at_job_time_limit(monkeypatch):
    monkeypatch.setattr(settings, "JOB_TIME_LIMIT_SECONDS", 20)
    start = time.monotonic()
    with pytest.raises(DocumentProcessingError, match="too long"):
        run_program(["sleep", "60"])
    assert time.monotonic() - start < 10


def _pdf(path: Path, rows: list[tuple[str, ...]], xs: list[int]) -> Path:
    c = canvas.Canvas(str(path))
    c.setFont("Helvetica", 11)
    for i, row in enumerate(rows):
        for x, cell in zip(xs, row):
            c.drawString(x, 760 - i * 18, cell)
    c.save()
    return path


def test_pdf_to_excel_finds_tables_without_lines(tmp_path):
    import openpyxl

    rows = [("Item", "Qty", "Price"), ("Paper", "10", "250"), ("Toner", "2", "3400"), ("Pens", "50", "500")]
    meta = pdf_to_excel(_pdf(tmp_path / "t.pdf", rows, [72, 220, 320]), tmp_path / "t.xlsx")
    got = [tuple(r) for r in openpyxl.load_workbook(tmp_path / "t.xlsx").active.iter_rows(values_only=True)]
    assert got == rows
    assert "no border lines" in meta["warning"]


def test_pdf_to_excel_does_not_turn_paragraphs_into_tables(tmp_path):
    lines = [
        ("Please find attached the report for this month. The numbers look",),
        ("better than last year and the team has done good work on the new",),
        ("project. We expect to finish by the end of the quarter.",),
        ("Regards, office team",),
    ]
    with pytest.raises(DocumentProcessingError, match="No tables"):
        pdf_to_excel(_pdf(tmp_path / "p.pdf", lines, [72]), tmp_path / "p.xlsx")
