import io
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

import pdfplumber
import pikepdf
import uharfbuzz as hb
from fontTools import subset as ft_subset
from fontTools.ttLib import TTFont

from app.config import settings
from app.workers.engines.pdf_core import DocumentProcessingError, open_pdf_safe

CID_PATTERN = re.compile(r"\(cid:\d+\)")
TAMIL_RANGE = re.compile(r"[\u0B80-\u0BFF]")


def _has_tamil(text: str) -> bool:
    return bool(TAMIL_RANGE.search(text))


def _select_noto_font(text: str, bold: bool = False, italic: bool = False) -> Path:
    fonts_dir = settings.FONTS_DIR
    if _has_tamil(text):
        fname = "NotoSansTamil-Bold.ttf" if bold else "NotoSansTamil-Regular.ttf"
    else:
        if bold and italic:
            fname = "NotoSans-BoldItalic.ttf"
        elif bold:
            fname = "NotoSans-Bold.ttf"
        elif italic:
            fname = "NotoSans-Italic.ttf"
        else:
            fname = "NotoSans-Regular.ttf"
    p = fonts_dir / fname
    if not p.exists():
        raise DocumentProcessingError(f"Bundled font '{fname}' not found in {fonts_dir}.")
    return p


def _split_script_runs(text: str) -> list[tuple[str, bool]]:
    """Split text into contiguous runs of (substring, is_tamil)."""
    if not text:
        return []
    runs: list[tuple[str, bool]] = []
    cur = text[0]
    cur_tamil = _has_tamil(text[0])
    for ch in text[1:]:
        is_t = _has_tamil(ch)
        if is_t == cur_tamil:
            cur += ch
        else:
            runs.append((cur, cur_tamil))
            cur = ch
            cur_tamil = is_t
    runs.append((cur, cur_tamil))
    return runs


def _parse_tounicode_cmap(cmap_bytes: bytes) -> dict[int, str]:
    """Parse PDF /ToUnicode CMap stream into code->unicode mapping."""
    mapping: dict[int, str] = {}
    text = cmap_bytes.decode("latin-1", errors="ignore")

    for block in re.findall(r"beginbfchar(.*?)endbfchar", text, flags=re.S):
        for src_hex, dst_hex in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block):
            code = int(src_hex, 16)
            try:
                uni = bytes.fromhex(dst_hex).decode("utf-16-be", errors="ignore")
            except Exception:
                uni = ""
            if uni:
                mapping[code] = uni

    for block in re.findall(r"beginbfrange(.*?)endbfrange", text, flags=re.S):
        for m in re.finditer(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(<([0-9A-Fa-f]+)>|\[(.*?)\])", block, flags=re.S):
            start = int(m.group(1), 16)
            end = int(m.group(2), 16)
            if m.group(4):
                dst_start = int(m.group(4), 16)
                for offset, code in enumerate(range(start, min(end + 1, start + 4096))):
                    try:
                        mapping[code] = chr(dst_start + offset)
                    except ValueError:
                        pass
            elif m.group(5):
                arr = re.findall(r"<([0-9A-Fa-f]+)>", m.group(5))
                for offset, hex_val in enumerate(arr):
                    code = start + offset
                    if code <= end:
                        try:
                            mapping[code] = bytes.fromhex(hex_val).decode("utf-16-be", errors="ignore")
                        except Exception:
                            pass
    return mapping


def _build_font_decoders(resources: pikepdf.Object | None) -> dict[str, tuple[dict[int, str], bool]]:
    """Return {font_res_name: (cmap_dict, is_two_byte)} from PDF Resources."""
    decoders: dict[str, tuple[dict[int, str], bool]] = {}
    if not resources or "/Font" not in resources:
        return decoders
    fonts = resources["/Font"]
    for name in fonts.keys():
        try:
            fobj = fonts[name]
            subtype = str(fobj.get("/Subtype", ""))
            is_two_byte = subtype == "/Type0"
            cmap: dict[int, str] = {}
            if "/ToUnicode" in fobj:
                cmap = _parse_tounicode_cmap(bytes(fobj["/ToUnicode"].read_bytes()))
            decoders[str(name)] = (cmap, is_two_byte)
        except Exception:
            continue
    return decoders


def _decode_pdf_bytes(raw: bytes, decoder: tuple[dict[int, str], bool] | None) -> str:
    if not raw:
        return ""
    if decoder:
        cmap, is_two_byte = decoder
        if cmap:
            if is_two_byte and len(raw) % 2 == 0:
                chars = []
                for i in range(0, len(raw), 2):
                    code = (raw[i] << 8) | raw[i + 1]
                    chars.append(cmap.get(code, ""))
                joined = "".join(chars)
                if joined:
                    return joined
            else:
                chars = [cmap.get(b, chr(b) if 32 <= b < 127 else "") for b in raw]
                joined = "".join(chars)
                if joined:
                    return joined
    return raw.decode("latin-1", errors="ignore")


def _font_has_reliable_tounicode(fobj: pikepdf.Object) -> tuple[bool, str]:
    subtype = str(fobj.get("/Subtype", ""))
    if "/ToUnicode" in fobj:
        return True, ""
    enc = fobj.get("/Encoding")
    enc_name = str(enc) if enc is not None and not isinstance(enc, pikepdf.Dictionary) else ""
    if subtype == "/Type0":
        return False, "Type0/CID font lacks a ToUnicode CMap"
    if isinstance(enc, pikepdf.Dictionary):
        base = str(enc.get("/BaseEncoding", ""))
        if base in ("/WinAnsiEncoding", "/MacRomanEncoding", "/StandardEncoding"):
            return True, ""
        return False, "Font uses a custom encoding without ToUnicode CMap"
    if enc_name in ("/WinAnsiEncoding", "/MacRomanEncoding", "/StandardEncoding", ""):
        return True, ""
    return False, f"Font encoding {enc_name} lacks a ToUnicode CMap"


def _inspect_doc_flags(pdf: pikepdf.Pdf) -> dict[str, Any]:
    has_signature = False
    has_forms = False
    unreliable_fonts: dict[str, str] = {}

    acro = pdf.Root.get("/AcroForm")
    if acro is not None:
        has_forms = True
        sig_flags = int(acro.get("/SigFlags", 0))
        if sig_flags & 1:
            has_signature = True
        for fld in acro.get("/Fields", []):
            if str(fld.get("/FT", "")) == "/Sig" or "/ByteRange" in fld.get("/V", {}):
                has_signature = True

    for page in pdf.pages:
        for annot in page.get("/Annots", []):
            if str(annot.get("/FT", "")) == "/Sig":
                has_signature = True
        res = page.get("/Resources")
        if res and "/Font" in res:
            for fname in res["/Font"].keys():
                fobj = res["/Font"][fname]
                ok, reason = _font_has_reliable_tounicode(fobj)
                if not ok:
                    base_font = str(fobj.get("/BaseFont", fname)).lstrip("/")
                    unreliable_fonts[base_font] = reason

    return {
        "has_signature": has_signature,
        "has_forms": has_forms,
        "unreliable_fonts": unreliable_fonts,
    }


def _color_to_hex(color_val: Any) -> str:
    if isinstance(color_val, (list, tuple)):
        if len(color_val) == 3:
            r, g, b = [max(0, min(255, int(float(c) * 255))) for c in color_val]
            return f"#{r:02x}{g:02x}{b:02x}"
        if len(color_val) == 1:
            v = max(0, min(255, int(float(color_val[0]) * 255)))
            return f"#{v:02x}{v:02x}{v:02x}"
    return "#111827"


def inspect_pdf_text(input_path: Path) -> dict[str, Any]:
    with open_pdf_safe(input_path) as pdf:
        total_pages = len(pdf.pages)
        if total_pages > settings.EDIT_TEXT_MAX_PAGES:
            raise DocumentProcessingError(
                f"PDF has {total_pages} pages, which exceeds the {settings.EDIT_TEXT_MAX_PAGES}-page limit for Edit PDF Text."
            )
        flags = _inspect_doc_flags(pdf)

    pages_info: list[dict[str, Any]] = []
    with pdfplumber.open(input_path) as plumber_pdf:
        for p_idx, page in enumerate(plumber_pdf.pages):
            pw = float(page.width)
            ph = float(page.height)
            words = page.extract_words(
                extra_attrs=["fontname", "size", "non_stroking_color"],
                keep_blank_chars=False,
            ) or []

            # Group words into visual lines/blocks without merging across wide column gaps
            sorted_words = sorted(words, key=lambda w: (round(float(w["top"]), 1), float(w["x0"])))
            lines: list[list[dict]] = []
            for w in sorted_words:
                if not lines:
                    lines.append([w])
                    continue
                prev_line = lines[-1]
                same_row = abs(float(w["top"]) - float(prev_line[0]["top"])) <= max(3.0, float(w.get("size", 10)) * 0.45)
                gap = float(w["x0"]) - float(prev_line[-1]["x1"])
                if same_row and gap <= max(18.0, float(w.get("size", 10)) * 2.2):
                    prev_line.append(w)
                else:
                    lines.append([w])

            blocks: list[dict[str, Any]] = []
            for b_idx, line in enumerate(lines):
                txt = " ".join(w["text"] for w in line).strip()
                if not txt:
                    continue
                x0 = min(float(w["x0"]) for w in line)
                top = min(float(w["top"]) for w in line)
                x1 = max(float(w["x1"]) for w in line)
                bottom = max(float(w["bottom"]) for w in line)
                fontname = str(line[0].get("fontname", "Helvetica"))
                clean_font = fontname.split("+")[-1]
                size = round(sum(float(w.get("size", 12)) for w in line) / len(line), 2)
                color_hex = _color_to_hex(line[0].get("non_stroking_color"))

                editable = True
                reason = ""
                if CID_PATTERN.search(txt) or "\ufffd" in txt:
                    editable = False
                    reason = "Contains unmapped CID/glyph codes (missing ToUnicode table)."
                else:
                    for bad_font, bad_reason in flags["unreliable_fonts"].items():
                        if clean_font in bad_font or bad_font in clean_font:
                            editable = False
                            reason = bad_reason
                            break

                blocks.append(
                    {
                        "id": f"p{p_idx + 1}_b{b_idx}",
                        "page": p_idx + 1,
                        "text": txt,
                        "x": max(0.0, x0 / pw),
                        "y": max(0.0, top / ph),
                        "width": min(1.0, max(0.01, (x1 - x0) / pw)),
                        "height": min(1.0, max(0.01, (bottom - top) / ph)),
                        "fontname": clean_font,
                        "size": size,
                        "color": color_hex,
                        "bold": any(k in clean_font.lower() for k in ("bold", "black", "heavy", "demi")),
                        "italic": any(k in clean_font.lower() for k in ("italic", "oblique", "slant")),
                        "editable": editable,
                        "reason": reason,
                    }
                )

            is_scanned = len(blocks) == 0 and len(page.images or []) > 0
            if is_scanned:
                from app.workers.engines.ocr import find_tesseract, tessdata_config
                tess = find_tesseract()
                if tess:
                    try:
                        import numpy as np
                        import pypdfium2 as pdfium
                        import pytesseract
                        from PIL import ImageFilter, ImageOps

                        pytesseract.pytesseract.tesseract_cmd = tess
                        tcfg = tessdata_config()
                        local_tam = Path(__file__).resolve().parents[3] / "tessdata" / "tam.traineddata"
                        ocr_lang = "eng+tam" if local_tam.exists() else "eng"

                        fdoc = pdfium.PdfDocument(str(input_path))
                        try:
                            ocr_scale = 3.0
                            pil_rgb = fdoc[p_idx].render(scale=ocr_scale).to_pil().convert("RGB")
                            img_w, img_h = pil_rgb.size
                            # Preprocess for high-accuracy OCR: grayscale -> autocontrast -> sharpen
                            pil_prep = ImageOps.autocontrast(pil_rgb.convert("L"), cutoff=1)
                            pil_prep = pil_prep.filter(ImageFilter.SHARPEN)

                            data = pytesseract.image_to_data(
                                pil_prep, lang=ocr_lang, output_type=pytesseract.Output.DICT, config=tcfg
                            )

                            # Group by Tesseract line, filtering out low-confidence dust/speckles
                            lines_ocr: dict[tuple[int, int, int], list[int]] = {}
                            for i_w in range(len(data["text"])):
                                w_txt = (data["text"][i_w] or "").strip()
                                try:
                                    conf = float(data["conf"][i_w])
                                except Exception:
                                    conf = -1.0
                                if not w_txt or conf < 25.0:
                                    continue
                                key = (
                                    int(data["block_num"][i_w]),
                                    int(data["par_num"][i_w]),
                                    int(data["line_num"][i_w]),
                                )
                                lines_ocr.setdefault(key, []).append(i_w)

                            rgb_arr = np.asarray(pil_rgb)
                            o_counter = 0
                            for idxs in lines_ocr.values():
                                # Sort words left-to-right and split wide column gaps into separate editable blocks
                                idxs_sorted = sorted(idxs, key=lambda i: int(data["left"][i]))
                                sub_groups: list[list[int]] = []
                                for iw in idxs_sorted:
                                    if not sub_groups:
                                        sub_groups.append([iw])
                                        continue
                                    prev_i = sub_groups[-1][-1]
                                    prev_right = int(data["left"][prev_i]) + int(data["width"][prev_i])
                                    cur_left = int(data["left"][iw])
                                    gap = cur_left - prev_right
                                    line_h = max(12, int(data["height"][iw]), int(data["height"][prev_i]))
                                    if gap > max(22.0, line_h * 1.8):
                                        sub_groups.append([iw])
                                    else:
                                        sub_groups[-1].append(iw)

                                for grp in sub_groups:
                                    line_txt = " ".join((data["text"][i] or "").strip() for i in grp).strip()
                                    if not line_txt:
                                        continue
                                    lx0 = max(0, min(int(data["left"][i]) for i in grp))
                                    ly0 = max(0, min(int(data["top"][i]) for i in grp))
                                    lx1 = min(img_w, max(int(data["left"][i]) + int(data["width"][i]) for i in grp))
                                    ly1 = min(img_h, max(int(data["top"][i]) + int(data["height"][i]) for i in grp))
                                    if lx1 <= lx0 or ly1 <= ly0:
                                        continue

                                    # Sample foreground text color & bold stroke density from the RGB crop
                                    crop = rgb_arr[ly0:ly1, lx0:lx1]
                                    fg_hex = "#111827"
                                    is_bold = False
                                    if crop.size > 0:
                                        lum = crop.mean(axis=2)
                                        p25 = float(np.percentile(lum, 25))
                                        fg_pixels = crop[lum <= max(p25, 10.0)]
                                        if len(fg_pixels) > 0:
                                            med = np.median(fg_pixels, axis=0)
                                            fg_hex = f"#{int(med[0]):02x}{int(med[1]):02x}{int(med[2]):02x}"
                                        bg_est = float(np.percentile(lum, 85))
                                        dark_thresh = bg_est * 0.72
                                        dark_ratio = float((lum < dark_thresh).mean()) if bg_est > 40 else 0.0
                                        is_bold = dark_ratio > 0.27

                                    est_pt = max(8.0, min(36.0, round((ly1 - ly0) / ocr_scale * 0.85, 1)))
                                    font_label = "OCR-Matched (NotoSans-Bold)" if is_bold else "OCR-Matched (NotoSans)"
                                    blocks.append(
                                        {
                                            "id": f"p{p_idx + 1}_ocr{o_counter}",
                                            "page": p_idx + 1,
                                            "text": line_txt,
                                            "x": max(0.0, lx0 / max(1, img_w)),
                                            "y": max(0.0, ly0 / max(1, img_h)),
                                            "width": min(1.0, max(0.01, (lx1 - lx0) / max(1, img_w))),
                                            "height": min(1.0, max(0.01, (ly1 - ly0) / max(1, img_h))),
                                            "fontname": font_label,
                                            "size": est_pt,
                                            "color": fg_hex,
                                            "bold": is_bold,
                                            "italic": False,
                                            "editable": True,
                                            "is_scanned_ocr": True,
                                            "reason": "",
                                        }
                                    )
                                    o_counter += 1
                        finally:
                            fdoc.close()
                    except Exception:
                        pass

            pages_info.append(
                {
                    "page": p_idx + 1,
                    "width": pw,
                    "height": ph,
                    "is_scanned": is_scanned,
                    "blocks": blocks,
                }
            )

    from app.workers.engines.ocr import find_tesseract as _ft

    return {
        "total_pages": len(pages_info),
        "has_signature": flags["has_signature"],
        "has_forms": flags["has_forms"],
        "ocr_available": bool(_ft()),
        "pages": pages_info,
    }


def _mat_mul(a: list[float], b: list[float]) -> list[float]:
    """Multiply 2D affine matrices [a, b, c, d, e, f]."""
    return [
        a[0] * b[0] + a[1] * b[2],
        a[0] * b[1] + a[1] * b[3],
        a[2] * b[0] + a[3] * b[2],
        a[2] * b[1] + a[3] * b[3],
        a[4] * b[0] + a[5] * b[2] + b[4],
        a[4] * b[1] + a[5] * b[3] + b[5],
    ]


def _transform_pt(m: list[float], x: float, y: float) -> tuple[float, float]:
    return (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])


def _strip_text_from_stream(
    pdf: pikepdf.Pdf,
    stream_owner: pikepdf.Object,
    resources: pikepdf.Object | None,
    page_height: float,
    page_width: float,
    targets: list[dict[str, Any]],
    outer_ctm: list[float] | None = None,
    visited_forms: set[tuple[int, int]] | None = None,
) -> int:
    """
    Parse PDF content stream (and Form XObjects recursively) and remove text-showing
    operators whose decoded text/position matches any target edited block.
    Returns count of removed operators.
    """
    if visited_forms is None:
        visited_forms = set()
    decoders = _build_font_decoders(resources)
    xobjs = resources.get("/XObject") if resources and "/XObject" in resources else None

    try:
        instructions = pikepdf.parse_content_stream(stream_owner)
    except Exception:
        return 0

    ctm = outer_ctm[:] if outer_ctm else [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
    gs_stack: list[dict[str, Any]] = []
    tm = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
    tlm = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
    cur_font = ""
    cur_size = 12.0
    tc = 0.0
    tw = 0.0
    tz = 100.0
    tl = 0.0

    # Convert normalized top-left target boxes into PDF bottom-left coordinate rects
    pdf_targets: list[tuple[float, float, float, float, str]] = []
    for t in targets:
        old_t = str(t.get("old_text", ""))
        if not old_t.strip():
            continue
        tx0 = float(t["orig_x"]) * page_width - 4.0
        tx1 = (float(t["orig_x"]) + float(t["orig_width"])) * page_width + 4.0
        ty1 = page_height - float(t["orig_y"]) * page_height + 5.0
        ty0 = page_height - (float(t["orig_y"]) + float(t["orig_height"])) * page_height - 5.0
        pdf_targets.append((tx0, ty0, tx1, ty1, old_t))

    kept_instructions: list[Any] = []
    removed_count = 0

    for inst in instructions:
        op = str(inst.operator)
        operands = inst.operands

        if op == "q":
            gs_stack.append({"ctm": ctm[:], "font": cur_font, "size": cur_size, "tc": tc, "tw": tw, "tz": tz, "tl": tl})
        elif op == "Q":
            if gs_stack:
                st = gs_stack.pop()
                ctm, cur_font, cur_size, tc, tw, tz, tl = (
                    st["ctm"],
                    st["font"],
                    st["size"],
                    st["tc"],
                    st["tw"],
                    st["tz"],
                    st["tl"],
                )
        elif op == "cm" and len(operands) == 6:
            m = [float(v) for v in operands]
            ctm = _mat_mul(m, ctm)
        elif op == "BT":
            tm = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
            tlm = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
        elif op == "Tf" and len(operands) >= 2:
            cur_font = str(operands[0])
            cur_size = float(operands[1])
        elif op == "Tc" and len(operands) >= 1:
            tc = float(operands[0])
        elif op == "Tw" and len(operands) >= 1:
            tw = float(operands[0])
        elif op == "Tz" and len(operands) >= 1:
            tz = float(operands[0])
        elif op == "TL" and len(operands) >= 1:
            tl = float(operands[0])
        elif op == "Tm" and len(operands) == 6:
            tm = [float(v) for v in operands]
            tlm = tm[:]
        elif op == "Td" and len(operands) == 2:
            tlm = _mat_mul([1.0, 0.0, 0.0, 1.0, float(operands[0]), float(operands[1])], tlm)
            tm = tlm[:]
        elif op == "TD" and len(operands) == 2:
            tl = -float(operands[1])
            tlm = _mat_mul([1.0, 0.0, 0.0, 1.0, float(operands[0]), float(operands[1])], tlm)
            tm = tlm[:]
        elif op == "T*":
            tlm = _mat_mul([1.0, 0.0, 0.0, 1.0, 0.0, -tl], tlm)
            tm = tlm[:]
        elif op == "Do" and len(operands) >= 1 and xobjs is not None:
            xname = str(operands[0])
            if xname in xobjs:
                xobj = xobjs[xname]
                if str(xobj.get("/Subtype", "")) == "/Form":
                    og = xobj.objgen
                    if og not in visited_forms:
                        visited_forms.add(og)
                        f_mat = [float(v) for v in xobj.get("/Matrix", [1, 0, 0, 1, 0, 0])]
                        f_ctm = _mat_mul(f_mat, ctm)
                        f_res = xobj.get("/Resources") or resources
                        removed_count += _strip_text_from_stream(
                            pdf,
                            xobj,
                            f_res,
                            page_height,
                            page_width,
                            targets,
                            outer_ctm=f_ctm,
                            visited_forms=visited_forms,
                        )
        elif op in ("Tj", "TJ", "'", '"'):
            if op in ("'", '"'):
                tlm = _mat_mul([1.0, 0.0, 0.0, 1.0, 0.0, -tl], tlm)
                tm = tlm[:]
            if op == '"' and len(operands) >= 3:
                tw = float(operands[0])
                tc = float(operands[1])

            # Extract text bytes from operand
            raw_parts: list[bytes] = []
            if op == "TJ" and len(operands) >= 1 and isinstance(operands[0], pikepdf.Array):
                for el in operands[0]:
                    if isinstance(el, pikepdf.String):
                        raw_parts.append(bytes(el))
            elif len(operands) >= 1 and isinstance(operands[-1], pikepdf.String):
                raw_parts.append(bytes(operands[-1]))

            dec = decoders.get(cur_font)
            decoded = "".join(_decode_pdf_bytes(part, dec) for part in raw_parts).strip()

            full_m = _mat_mul(tm, ctm)
            px, py = _transform_pt(full_m, 0.0, 0.0)
            # Advance tm horizontally for subsequent operators on same line
            adv = max(1.0, len(decoded) * cur_size * 0.45 * (tz / 100.0) + max(0, len(decoded) - 1) * tc)
            tm = _mat_mul([1.0, 0.0, 0.0, 1.0, adv, 0.0], tm)

            hit = False
            for tx0, ty0, tx1, ty1, old_txt in pdf_targets:
                in_box = tx0 <= px <= tx1 and ty0 <= py <= ty1
                if in_box:
                    hit = True
                    break
                if old_txt and decoded and (decoded in old_txt or old_txt in decoded):
                    if abs(py - ((ty0 + ty1) / 2.0)) <= 18.0:
                        hit = True
                        break

            if hit:
                removed_count += 1
                continue

        kept_instructions.append(inst)

    if removed_count > 0:
        cleaned_bytes = pikepdf.unparse_content_stream(kept_instructions)
        if isinstance(stream_owner, pikepdf.Page):
            stream_owner.Contents = pdf.make_stream(cleaned_bytes)
        else:
            stream_owner.write(cleaned_bytes)

    return removed_count


@lru_cache(maxsize=8)
def _load_hb_font_bytes(font_path_str: str) -> bytes:
    return Path(font_path_str).read_bytes()


def _shape_run_harfbuzz_bytes(text: str, font_bytes: bytes) -> tuple[list[tuple[int, int, int, int]], dict[int, str]]:
    """Shape text with HarfBuzz from raw TTF/OTF bytes. Returns ([(gid, x_adv, x_off, y_off)], {gid: unicode_str})."""
    blob = hb.Blob(font_bytes)
    face = hb.Face(blob)
    font = hb.Font(face)
    upem = face.upem

    buf = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(font, buf)

    infos = buf.glyph_infos
    positions = buf.glyph_positions

    # Map glyph clusters back to exact Unicode slices for ToUnicode CMap
    cluster_indices = sorted({info.cluster for info in infos})
    cluster_to_text: dict[int, str] = {}
    for idx, c_start in enumerate(cluster_indices):
        c_end = cluster_indices[idx + 1] if idx + 1 < len(cluster_indices) else len(text)
        cluster_to_text[c_start] = text[c_start:c_end]

    # Group glyphs per cluster so multi-glyph clusters (e.g. Tamil consonant + vowel sign)
    # do not duplicate the entire cluster string across every glyph in ToUnicode.
    cluster_glyph_idxs: dict[int, list[int]] = {}
    for g_idx, info in enumerate(infos):
        cluster_glyph_idxs.setdefault(info.cluster, []).append(g_idx)

    gid_to_uni: dict[int, str] = {}
    shaped: list[tuple[int, int, int, int]] = []
    scale = 1000.0 / max(1, upem)

    for g_idx, (info, pos) in enumerate(zip(infos, positions)):
        gid = int(info.codepoint)
        c_text = cluster_to_text.get(info.cluster, "")
        c_glist = cluster_glyph_idxs.get(info.cluster, [g_idx])
        pos_in_cluster = c_glist.index(g_idx)

        if gid not in gid_to_uni:
            if len(c_glist) == len(c_text):
                gid_to_uni[gid] = c_text[pos_in_cluster]
            elif pos_in_cluster == 0:
                gid_to_uni[gid] = c_text

        shaped.append(
            (
                gid,
                round(pos.x_advance * scale),
                round(pos.x_offset * scale),
                round(pos.y_offset * scale),
            )
        )
    return shaped, gid_to_uni


def _subset_ttf_bytes_for_gids(font_bytes: bytes, used_gids: set[int]) -> tuple[bytes, dict[int, int], dict[int, int]]:
    """
    Subset TTF bytes to only used glyph IDs using fontTools.subset.
    Returns (subset_ttf_bytes, old_gid->new_gid, new_gid->width_1000em).
    """
    tt = TTFont(io.BytesIO(font_bytes))
    upem = tt["head"].unitsPerEm
    orig_order = tt.getGlyphOrder()
    used_names = [orig_order[g] for g in sorted(used_gids) if 0 <= g < len(orig_order)]

    options = ft_subset.Options()
    options.retain_gids = False
    options.notdef_outline = True
    subsetter = ft_subset.Subsetter(options=options)
    subsetter.populate(glyphs=used_names)
    subsetter.subset(tt)

    new_order = tt.getGlyphOrder()
    name_to_new_gid = {name: i for i, name in enumerate(new_order)}
    old_to_new: dict[int, int] = {}
    for old_g in used_gids:
        if 0 <= old_g < len(orig_order):
            gname = orig_order[old_g]
            if gname in name_to_new_gid:
                old_to_new[old_g] = name_to_new_gid[gname]

    hmtx = tt["hmtx"].metrics
    widths: dict[int, int] = {}
    for gname, new_gid in name_to_new_gid.items():
        adv_w, _ = hmtx.get(gname, (500, 0))
        widths[new_gid] = round(adv_w * 1000.0 / max(1, upem))

    buf = io.BytesIO()
    tt.save(buf)
    tt.close()
    return buf.getvalue(), old_to_new, widths


def _build_tounicode_stream(new_gid_to_uni: dict[int, str]) -> bytes:
    entries = []
    for gid, uni in sorted(new_gid_to_uni.items()):
        if not uni:
            continue
        dst_hex = uni.encode("utf-16-be").hex().upper()
        entries.append(f"<{gid:04X}> <{dst_hex}>")
    body = "\n".join(entries)
    cmap = (
        "/CIDInit /ProcSet findresource begin\n"
        "12 dict begin\n"
        "begincmap\n"
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
        "/CMapName /Adobe-Identity-UCS def\n"
        "/CMapType 2 def\n"
        "1 begincodespacerange\n"
        "<0000> <FFFF>\n"
        "endcodespacerange\n"
        f"{len(entries)} beginbfchar\n"
        f"{body}\n"
        "endbfchar\n"
        "endcmap\n"
        "CMapName currentdict /CMap defineresource pop\n"
        "end\n"
        "end\n"
    )
    return cmap.encode("ascii")


def _embed_subset_cid_font(
    pdf: pikepdf.Pdf,
    font_label: str,
    subset_bytes: bytes,
    widths: dict[int, int],
    new_gid_to_uni: dict[int, str],
) -> pikepdf.Dictionary:
    font_stream = pdf.make_stream(subset_bytes)
    font_stream["/Length1"] = len(subset_bytes)

    safe_label = re.sub(r"[^A-Za-z0-9_-]", "", font_label)[:32] or "Font"
    base_name = f"/CLPDF+{safe_label}"
    descriptor = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name("/FontDescriptor"),
            FontName=pikepdf.Name(base_name),
            Flags=32,
            FontBBox=pikepdf.Array([-200, -300, 1200, 1000]),
            ItalicAngle=0,
            Ascent=850,
            Descent=-250,
            CapHeight=700,
            StemV=80,
            FontFile2=font_stream,
        )
    )

    w_array = pikepdf.Array()
    for gid, w in sorted(widths.items()):
        w_array.append(gid)
        w_array.append(pikepdf.Array([w]))

    cid_font = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name("/Font"),
            Subtype=pikepdf.Name("/CIDFontType2"),
            BaseFont=pikepdf.Name(base_name),
            CIDSystemInfo=pikepdf.Dictionary(
                Registry="Adobe",
                Ordering="Identity",
                Supplement=0,
            ),
            FontDescriptor=descriptor,
            DW=600,
            W=w_array,
            CIDToGIDMap=pikepdf.Name("/Identity"),
        )
    )

    tounicode_stream = pdf.make_stream(_build_tounicode_stream(new_gid_to_uni))
    type0_font = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name("/Font"),
            Subtype=pikepdf.Name("/Type0"),
            BaseFont=pikepdf.Name(base_name),
            Encoding=pikepdf.Name("/Identity-H"),
            DescendantFonts=pikepdf.Array([cid_font]),
            ToUnicode=tounicode_stream,
        )
    )
    return type0_font


def _hex_to_rgb_floats(hex_color: str) -> tuple[float, float, float]:
    c = hex_color.lstrip("#")
    if len(c) != 6:
        return (0.07, 0.09, 0.15)
    return (int(c[0:2], 16) / 255.0, int(c[2:4], 16) / 255.0, int(c[4:6], 16) / 255.0)


def _clean_hidden_copies(pdf: pikepdf.Pdf, old_texts: list[str]) -> list[str]:
    cleaned: list[str] = []
    non_empty = [t for t in old_texts if t]
    if not non_empty:
        return cleaned

    for k in list(pdf.docinfo.keys()):
        val = str(pdf.docinfo[k])
        if any(ot in val for ot in non_empty):
            del pdf.docinfo[k]
            if "docinfo" not in cleaned:
                cleaned.append("docinfo")

    if "/Metadata" in pdf.Root:
        try:
            xmp = bytes(pdf.Root["/Metadata"].read_bytes()).decode("utf-8", errors="ignore")
            if any(ot in xmp for ot in non_empty):
                del pdf.Root["/Metadata"]
                cleaned.append("xmp_metadata")
        except Exception:
            pass

    for page in pdf.pages:
        for annot in page.get("/Annots", []):
            contents = str(annot.get("/Contents", ""))
            if any(ot in contents for ot in non_empty):
                annot["/Contents"] = ""
                if "annotations" not in cleaned:
                    cleaned.append("annotations")

    if "/Outlines" in pdf.Root:
        try:
            with pdf.open_outline() as outline:
                def _walk(items):
                    for item in items:
                        if any(ot in (item.title or "") for ot in non_empty):
                            item.title = "[edited]"
                            if "bookmarks" not in cleaned:
                                cleaned.append("bookmarks")
                        _walk(item.children)
                _walk(outline.root)
        except Exception:
            pass

    return cleaned


def sample_page_bg_rgb(
    pil_img: Any,
    x_norm: float,
    y_norm: float,
    w_norm: float,
    h_norm: float,
) -> tuple[float, float, float]:
    """Sample median border pixel RGB (0..1) around a normalized top-left box to match scanned paper color."""
    try:
        import numpy as np

        arr = np.asarray(pil_img)
        ih, iw = arr.shape[:2]
        x0 = max(0, min(iw - 1, int(x_norm * iw)))
        y0 = max(0, min(ih - 1, int(y_norm * ih)))
        x1 = max(x0 + 1, min(iw, int((x_norm + w_norm) * iw)))
        y1 = max(y0 + 1, min(ih, int((y_norm + h_norm) * ih)))

        pad = 4
        bx0 = max(0, x0 - pad)
        by0 = max(0, y0 - pad)
        bx1 = min(iw, x1 + pad)
        by1 = min(ih, y1 + pad)

        samples = []
        if by0 < y0:
            samples.append(arr[by0:y0, bx0:bx1].reshape(-1, 3))
        if y1 < by1:
            samples.append(arr[y1:by1, bx0:bx1].reshape(-1, 3))
        if bx0 < x0:
            samples.append(arr[y0:y1, bx0:x0].reshape(-1, 3))
        if x1 < bx1:
            samples.append(arr[y0:y1, x1:bx1].reshape(-1, 3))

        if not samples:
            return (1.0, 1.0, 1.0)
        border = np.concatenate(samples, axis=0)
        # Filter toward brighter paper pixels (top 60% luminance) so dark text/lines on border don't tint the patch
        lum = border.mean(axis=1)
        thresh = np.percentile(lum, 40)
        paper = border[lum >= thresh]
        if len(paper) == 0:
            paper = border
        med = np.median(paper, axis=0) / 255.0
        return (float(med[0]), float(med[1]), float(med[2]))
    except Exception:
        return (1.0, 1.0, 1.0)


def _extract_embedded_ttfs(page: pikepdf.Page) -> dict[str, bytes]:
    """Extract embedded TrueType (/FontFile2) font streams from a page's Font resources."""
    found: dict[str, bytes] = {}
    res = page.get("/Resources")
    if not res or "/Font" not in res:
        return found
    for fname in res["/Font"].keys():
        try:
            fobj = res["/Font"][fname]
            base = str(fobj.get("/BaseFont", fname)).lstrip("/").split("+")[-1]
            desc = fobj.get("/FontDescriptor")
            if desc is None and "/DescendantFonts" in fobj and len(fobj["/DescendantFonts"]) > 0:
                desc = fobj["/DescendantFonts"][0].get("/FontDescriptor")
            if desc is not None and "/FontFile2" in desc:
                found[base] = bytes(desc["/FontFile2"].read_bytes())
        except Exception:
            continue
    return found


def _embedded_font_covers_text(ttf_bytes: bytes, text: str) -> bool:
    non_space = "".join(ch for ch in text if not ch.isspace())
    if not non_space:
        return True
    try:
        tt = TTFont(io.BytesIO(ttf_bytes))
        cmap = tt.getBestCmap()
        tt.close()
        if cmap is not None:
            return all((ord(ch) in cmap) for ch in non_space)
        # Some PDF generators (e.g., ReportLab) embed TrueType fonts with only a
        # Mac Roman (1, 0) cmap; verify coverage directly via HarfBuzz shaping.
        shaped, _ = _shape_run_harfbuzz_bytes(non_space, ttf_bytes)
        return len(shaped) > 0 and all(gid != 0 for gid, _, _, _ in shaped)
    except Exception:
        return False


def apply_pdf_text_edits(
    input_path: Path,
    output_path: Path,
    edits: list[dict[str, Any]],
    confirm_break_signature: bool = False,
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict[str, Any]:
    if not edits:
        raise DocumentProcessingError("No text edits were submitted.")

    with open_pdf_safe(input_path) as pdf:
        total_pages = len(pdf.pages)
        if total_pages > settings.EDIT_TEXT_MAX_PAGES:
            raise DocumentProcessingError(f"PDF exceeds {settings.EDIT_TEXT_MAX_PAGES}-page limit.")

        flags = _inspect_doc_flags(pdf)
        if flags["has_signature"] and not confirm_break_signature:
            raise DocumentProcessingError(
                "This PDF is digitally signed. Editing it will invalidate the signature. "
                "Check the confirmation box to proceed."
            )

        by_page: dict[int, list[dict[str, Any]]] = {}
        for ed in edits:
            p = int(ed.get("page", 1))
            if p < 1 or p > total_pages:
                raise DocumentProcessingError(f"Invalid page number: {p}")
            by_page.setdefault(p, []).append(ed)

        matched_fonts_used: set[str] = set()
        fallback_fonts_used: set[str] = set()
        old_texts_changed: list[str] = []

        for page_num, page_edits in by_page.items():
            page = pdf.pages[page_num - 1]
            mb = [float(v) for v in page.MediaBox]
            pw = mb[2] - mb[0]
            ph = mb[3] - mb[1]
            res = page.get("/Resources")
            embedded_ttfs = _extract_embedded_ttfs(page)

            # 1. Surgically remove original text operators from page & Form XObjects (skip OCR-only scanned blocks)
            strip_targets = [
                ed for ed in page_edits
                if str(ed.get("old_text", "")).strip() and not bool(ed.get("is_scanned_ocr", False))
            ]
            if strip_targets:
                _strip_text_from_stream(pdf, page, res, ph, pw, strip_targets)

            # 2. Group new text runs by matched embedded font or Noto fallback, shape with HarfBuzz, subset with fontTools
            if "/Resources" not in page:
                page["/Resources"] = pikepdf.Dictionary()
            if "/Font" not in page["/Resources"]:
                page["/Resources"]["/Font"] = pikepdf.Dictionary()

            font_runs: dict[str, dict[str, Any]] = {}
            scanned_patches: list[tuple[float, float, float, float, float, float, float]] = []
            page_pil = None
            for ed in page_edits:
                if bool(ed.get("is_scanned_ocr", False)):
                    if page_pil is None:
                        try:
                            import pypdfium2 as pdfium
                            fdoc = pdfium.PdfDocument(str(input_path))
                            page_pil = fdoc[page_num - 1].render(scale=1.5).to_pil().convert("RGB")
                            fdoc.close()
                        except Exception:
                            page_pil = None
                    ox = float(ed.get("orig_x", 0.0))
                    oy = float(ed.get("orig_y", 0.0))
                    ow = float(ed.get("orig_width", 0.0))
                    oh = float(ed.get("orig_height", 0.0))
                    bg_r, bg_g, bg_b = sample_page_bg_rgb(page_pil, ox, oy, ow, oh) if page_pil is not None else (1.0, 1.0, 1.0)
                    px0 = mb[0] + ox * pw - 2.0
                    pw_pt = ow * pw + 4.0
                    ph_pt = oh * ph + 4.0
                    py0 = mb[3] - (oy * ph + ph_pt - 2.0)
                    scanned_patches.append((px0, py0, pw_pt, ph_pt, bg_r, bg_g, bg_b))
                new_text = str(ed.get("new_text", ""))
                old_text = str(ed.get("old_text", ""))
                if old_text and old_text != new_text:
                    old_texts_changed.append(old_text)
                if not new_text:
                    continue
                orig_fontname = str(ed.get("fontname", "")).split("+")[-1]
                bold = bool(ed.get("bold", False))
                italic = bool(ed.get("italic", False))
                font_size = max(6.0, min(float(ed.get("size", 12.0)), 96.0))
                r, g, b = _hex_to_rgb_floats(str(ed.get("color", "#111827")))
                x_pt = mb[0] + float(ed.get("new_x", ed.get("orig_x", 0.1))) * pw
                # Baseline near bottom of first line
                base_y_pt = mb[3] - (float(ed.get("new_y", ed.get("orig_y", 0.1))) * ph + font_size * 0.9)
                orig_w_pt = float(ed.get("orig_width", 0.0)) * pw
                avail_right_pt = max(60.0, (mb[2] - 24.0) - x_pt)
                max_line_w_pt = min(avail_right_pt, max(orig_w_pt, 220.0)) if orig_w_pt > 0 else avail_right_pt

                def _measure_run_pt(sample: str) -> float:
                    if not sample:
                        return 0.0
                    total_w = 0.0
                    for rt, _ in _split_script_runs(sample):
                        m_bytes = None
                        if orig_fontname:
                            for emb_name, emb_bytes in embedded_ttfs.items():
                                if (orig_fontname == emb_name or orig_fontname in emb_name or emb_name in orig_fontname) and _embedded_font_covers_text(emb_bytes, rt):
                                    m_bytes = emb_bytes
                                    break
                        if m_bytes is None:
                            m_bytes = _load_hb_font_bytes(str(_select_noto_font(rt, bold=bold, italic=italic)))
                        sh, _ = _shape_run_harfbuzz_bytes(rt, m_bytes)
                        total_w += sum(s[1] for s in sh) * (font_size / 1000.0)
                    return total_w

                wrapped_lines: list[str] = []
                for raw_line in new_text.replace("\r\n", "\n").split("\n"):
                    if not raw_line:
                        wrapped_lines.append("")
                        continue
                    if _measure_run_pt(raw_line) <= max_line_w_pt:
                        wrapped_lines.append(raw_line)
                        continue
                    words = raw_line.split(" ")
                    cur_line = ""
                    for word in words:
                        candidate = word if not cur_line else f"{cur_line} {word}"
                        if cur_line and _measure_run_pt(candidate) > max_line_w_pt:
                            wrapped_lines.append(cur_line)
                            cur_line = word
                        else:
                            cur_line = candidate
                    if cur_line:
                        wrapped_lines.append(cur_line)

                line_step_pt = font_size * 1.25
                for line_idx, line_text in enumerate(wrapped_lines):
                    if not line_text:
                        continue
                    y_pt = base_y_pt - line_idx * line_step_pt
                    cur_x = x_pt
                    for run_text, _ in _split_script_runs(line_text):
                        matched_bytes = None
                        if orig_fontname:
                            for emb_name, emb_bytes in embedded_ttfs.items():
                                if (orig_fontname == emb_name or orig_fontname in emb_name or emb_name in orig_fontname) and _embedded_font_covers_text(emb_bytes, run_text):
                                    matched_bytes = emb_bytes
                                    font_key = f"emb:{emb_name}"
                                    font_label = emb_name
                                    matched_fonts_used.add(emb_name)
                                    break

                        if matched_bytes is None:
                            fpath = _select_noto_font(run_text, bold=bold, italic=italic)
                            matched_bytes = _load_hb_font_bytes(str(fpath))
                            font_key = f"noto:{fpath.name}"
                            font_label = fpath.stem
                            fallback_fonts_used.add(fpath.name)

                        shaped, gid_to_uni = _shape_run_harfbuzz_bytes(run_text, matched_bytes)
                        adv_total = sum(s[1] for s in shaped) * (font_size / 1000.0)
                        bucket = font_runs.setdefault(font_key, {"bytes": matched_bytes, "label": font_label, "runs": []})
                        bucket["runs"].append(
                            {
                                "shaped": shaped,
                                "gid_to_uni": gid_to_uni,
                                "font_size": font_size,
                                "rgb": (r, g, b),
                                "x": cur_x,
                                "y": y_pt,
                            }
                        )
                        cur_x += adv_total

            overlay_cmds: list[str] = ["q"]
            for px0, py0, pw_pt, ph_pt, bg_r, bg_g, bg_b in scanned_patches:
                overlay_cmds.append(f"{bg_r:.3f} {bg_g:.3f} {bg_b:.3f} rg {px0:.2f} {py0:.2f} {pw_pt:.2f} {ph_pt:.2f} re f")
            for f_idx, bucket in enumerate(font_runs.values()):
                runs = bucket["runs"]
                used_gids = {0}
                old_gid_to_uni: dict[int, str] = {}
                for run in runs:
                    for gid, _, _, _ in run["shaped"]:
                        used_gids.add(gid)
                    old_gid_to_uni.update(run["gid_to_uni"])

                subset_bytes, old_to_new, widths = _subset_ttf_bytes_for_gids(bucket["bytes"], used_gids)
                new_gid_to_uni = {
                    old_to_new[og]: uni
                    for og, uni in old_gid_to_uni.items()
                    if og in old_to_new and uni
                }
                font_dict = _embed_subset_cid_font(pdf, bucket["label"], subset_bytes, widths, new_gid_to_uni)
                res_name = f"/CLF{page_num}_{f_idx}"
                page["/Resources"]["/Font"][pikepdf.Name(res_name)] = font_dict

                for run in runs:
                    r, g, b = run["rgb"]
                    fsize = run["font_size"]
                    hex_glyphs = "".join(f"{old_to_new.get(gid, 0):04X}" for gid, _, _, _ in run["shaped"])
                    overlay_cmds.append(
                        f"BT {res_name} {fsize:.2f} Tf {r:.3f} {g:.3f} {b:.3f} rg "
                        f"1 0 0 1 {run['x']:.2f} {run['y']:.2f} Tm <{hex_glyphs}> Tj ET"
                    )

            overlay_cmds.append("Q")
            overlay_stream = pdf.make_stream("\n".join(overlay_cmds).encode("ascii"))
            page.contents_add(overlay_stream, prepend=False)

            if progress_cb:
                progress_cb(20 + int((page_num / total_pages) * 70), f"Edited page {page_num}")

        hidden_cleaned = _clean_hidden_copies(pdf, old_texts_changed)
        pdf.remove_unreferenced_resources()
        pdf.save(output_path)

    warnings: list[str] = []
    if fallback_fonts_used:
        warnings.append(f"Fallback font(s) used: {', '.join(sorted(fallback_fonts_used))}.")
    if flags["has_signature"]:
        warnings.append("Digital signature was invalidated by editing.")
    if hidden_cleaned:
        warnings.append(f"Removed matching old text from: {', '.join(hidden_cleaned)}.")

    return {
        "edited_blocks": len(edits),
        "matched_fonts": sorted(matched_fonts_used),
        "fallback_fonts": sorted(fallback_fonts_used),
        "hidden_copies_cleaned": hidden_cleaned,
        "warning": " ".join(warnings) if warnings else None,
    }
