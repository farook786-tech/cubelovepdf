import os
import shutil
import tempfile
from pathlib import Path
from typing import Callable

import openpyxl

from app.workers.engines.pdf_core import DocumentProcessingError, run_program


def find_soffice() -> str | None:
    for candidate in ("soffice", "libreoffice"):
        found = shutil.which(candidate)
        if found:
            return found
    for win_path in (
        Path(r"C:\Program Files\LibreOffice\program\soffice.exe"),
        Path(r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"),
    ):
        if win_path.exists():
            return str(win_path)
    return None


def _prepare_excel(input_path: Path, work_dir: Path, fit_to_width: bool, orientation: str) -> Path:
    if input_path.suffix.lower() != ".xlsx":
        return input_path
    staged = work_dir / input_path.name
    shutil.copyfile(input_path, staged)
    try:
        wb = openpyxl.load_workbook(staged)
        for ws in wb.worksheets:
            ws.page_setup.orientation = "landscape" if orientation == "landscape" else "portrait"
            if fit_to_width:
                ws.sheet_properties.pageSetUpPr.fitToPage = True
                ws.page_setup.fitToWidth = 1
                ws.page_setup.fitToHeight = 0
        wb.save(staged)
        wb.close()
    except Exception:
        raise DocumentProcessingError("Could not read Excel workbook; it may be damaged or password-protected.")
    return staged


def convert_office_to_pdf(
    input_path: Path,
    output_path: Path,
    kind: str,
    fit_to_width: bool = True,
    orientation: str = "portrait",
    progress_cb: Callable[[int, str], None] | None = None,
    cancel_cb: Callable[[], bool] | None = None,
) -> dict:
    soffice = find_soffice()
    if not soffice:
        raise DocumentProcessingError("LibreOffice is not installed on this server.")

    with tempfile.TemporaryDirectory(prefix="clpdf_lo_") as tmp:
        work_dir = Path(tmp)
        profile_dir = work_dir / "profile"
        profile_dir.mkdir(exist_ok=True)

        src_file = input_path
        if kind == "excel":
            src_file = _prepare_excel(input_path, work_dir, fit_to_width=fit_to_width, orientation=orientation)

        if progress_cb:
            progress_cb(30, "Converting document with LibreOffice")

        # Disable macros and external link updates via LibreOffice security flags and isolated profile
        cmd = [
            soffice,
            "--headless",
            "--norestore",
            "--invisible",
            "--nodefault",
            "--nofirststartwizard",
            f"-env:UserInstallation={profile_dir.resolve().as_uri()}",
            "--convert-to",
            "pdf",
            "--outdir",
            str(work_dir),
            str(src_file),
        ]

        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(work_dir),
            "USERPROFILE": str(work_dir),
            "APPDATA": str(work_dir),
            "LOCALAPPDATA": str(work_dir),
            "TEMP": str(work_dir),
            "TMP": str(work_dir),
            "LANG": "C.UTF-8",
        }
        if "SYSTEMROOT" in os.environ:
            env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]

        proc = run_program(cmd, cancel_cb=cancel_cb, env=env)

        if proc.returncode != 0:
            raise DocumentProcessingError("Document conversion failed; the file may be damaged.")

        produced = work_dir / f"{src_file.stem}.pdf"
        if not produced.exists():
            pdfs = list(work_dir.glob("*.pdf"))
            if not pdfs:
                raise DocumentProcessingError("LibreOffice did not produce a PDF file.")
            produced = pdfs[0]

        shutil.move(str(produced), str(output_path))
        if progress_cb:
            progress_cb(95, "Conversion complete")

    return {"converted_from": kind}


def convert_libreoffice(
    input_path: Path,
    output_path: Path,
    target_ext: str,
    cancel_cb: Callable[[], bool] | None = None,
    import_filter: str | None = None,
) -> dict:
    soffice = find_soffice()
    if not soffice:
        raise DocumentProcessingError("LibreOffice is not installed on this server.")
    ext = target_ext.lstrip(".")
    with tempfile.TemporaryDirectory(prefix="clpdf_lo_") as tmp:
        work_dir = Path(tmp)
        profile_dir = work_dir / "profile"
        profile_dir.mkdir(exist_ok=True)
        cmd = [
            soffice,
            "--headless",
            "--norestore",
            "--invisible",
            "--nodefault",
            "--nofirststartwizard",
            f"-env:UserInstallation={profile_dir.resolve().as_uri()}",
            *([f"--infilter={import_filter}"] if import_filter else []),
            "--convert-to",
            ext,
            "--outdir",
            str(work_dir),
            str(input_path),
        ]
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(work_dir),
            "USERPROFILE": str(work_dir),
            "APPDATA": str(work_dir),
            "LOCALAPPDATA": str(work_dir),
            "TEMP": str(work_dir),
            "TMP": str(work_dir),
            "LANG": "C.UTF-8",
        }
        if "SYSTEMROOT" in os.environ:
            env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
        proc = run_program(cmd, cancel_cb=cancel_cb, env=env)
        if proc.returncode != 0:
            raise DocumentProcessingError("LibreOffice conversion failed.")
        files = list(work_dir.glob(f"*.{ext}"))
        if not files:
            raise DocumentProcessingError(f"LibreOffice did not produce a .{ext} file.")
        shutil.move(str(files[0]), str(output_path))
    return {"converted_to": ext}
