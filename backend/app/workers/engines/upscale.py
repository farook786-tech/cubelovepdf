import io
import zipfile
from functools import lru_cache
from pathlib import Path
from typing import Callable

import numpy as np
import onnxruntime as ort
from PIL import Image, ImageCms, ImageOps

from app.config import settings
from app.workers.engines.pdf_core import DocumentProcessingError

FORMAT_SPEC = {
    "jpg": (".jpg", "image/jpeg", "JPEG"),
    "jpeg": (".jpg", "image/jpeg", "JPEG"),
    "png": (".png", "image/png", "PNG"),
    "webp": (".webp", "image/webp", "WEBP"),
    "bmp": (".bmp", "image/bmp", "BMP"),
    "tiff": (".tiff", "image/tiff", "TIFF"),
}

MIME_TO_FORMAT_KEY = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/bmp": "bmp",
    "image/tiff": "tiff",
}

MODEL_FILENAMES = {
    2: "realesrgan_x2.onnx",
    4: "realesr-general-x4v3.onnx",
}


@lru_cache(maxsize=2)
def _load_ort_session(model_path_str: str) -> ort.InferenceSession:
    available = ort.get_available_providers()
    providers = [p for p in ("CUDAExecutionProvider", "CPUExecutionProvider") if p in available]
    if not providers:
        providers = ["CPUExecutionProvider"]
    opts = ort.SessionOptions()
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    return ort.InferenceSession(model_path_str, sess_options=opts, providers=providers)


def _convert_icc_to_srgb(img: Image.Image) -> Image.Image:
    """Preserve accurate colors when converting ICC-tagged or CMYK images to sRGB."""
    icc_raw = img.info.get("icc_profile")
    has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
    alpha = None
    if has_alpha:
        rgba = img.convert("RGBA")
        alpha = rgba.getchannel("A")
        rgb = rgba.convert("RGB")
    elif img.mode == "CMYK":
        rgb = img
    else:
        rgb = img.convert("RGB")

    if icc_raw:
        try:
            src_profile = ImageCms.ImageCmsProfile(io.BytesIO(icc_raw))
            dst_profile = ImageCms.createProfile("sRGB")
            rgb = ImageCms.profileToProfile(rgb, src_profile, dst_profile, outputMode="RGB")
        except Exception:
            if rgb.mode != "RGB":
                rgb = rgb.convert("RGB")
    elif rgb.mode != "RGB":
        rgb = rgb.convert("RGB")

    if alpha is not None:
        rgb.putalpha(alpha)
    return rgb


def _feather_weight(tile_h: int, tile_w: int, overlap: int, y0: int, x0: int, full_h: int, full_w: int) -> np.ndarray:
    """Build smooth 2D feathering mask so overlapping tiles blend with zero visible seams."""
    wy = np.ones(tile_h, dtype=np.float32)
    wx = np.ones(tile_w, dtype=np.float32)

    if overlap > 0:
        if y0 > 0:
            ramp = np.linspace(0.0, 1.0, min(overlap, tile_h), endpoint=False, dtype=np.float32)
            wy[: len(ramp)] = np.minimum(wy[: len(ramp)], ramp)
        if y0 + tile_h < full_h:
            ramp = np.linspace(1.0, 0.0, min(overlap, tile_h), endpoint=False, dtype=np.float32)
            wy[-len(ramp) :] = np.minimum(wy[-len(ramp) :], ramp)
        if x0 > 0:
            ramp = np.linspace(0.0, 1.0, min(overlap, tile_w), endpoint=False, dtype=np.float32)
            wx[: len(ramp)] = np.minimum(wx[: len(ramp)], ramp)
        if x0 + tile_w < full_w:
            ramp = np.linspace(1.0, 0.0, min(overlap, tile_w), endpoint=False, dtype=np.float32)
            wx[-len(ramp) :] = np.minimum(wx[-len(ramp) :], ramp)

    mask = np.outer(wy, wx)
    return np.maximum(mask, 1e-4)[None, :, :]


def _ai_upscale_rgb(
    rgb_img: Image.Image,
    scale: int,
    tile_size: int = 256,
    overlap: int = 24,
    cancel_cb: Callable[[], bool] | None = None,
) -> Image.Image:
    model_file = settings.MODELS_DIR / MODEL_FILENAMES[scale]
    if not model_file.exists():
        raise DocumentProcessingError(
            f"AI upscale model '{model_file.name}' not found in {settings.MODELS_DIR}."
        )

    session = _load_ort_session(str(model_file))
    input_name = session.get_inputs()[0].name

    arr = np.asarray(rgb_img, dtype=np.float32) / 255.0  # H, W, 3
    h, w, _ = arr.shape
    out_h, out_w = h * scale, w * scale
    acc = np.zeros((3, out_h, out_w), dtype=np.float32)
    weight_acc = np.zeros((1, out_h, out_w), dtype=np.float32)

    stride = max(32, tile_size - overlap)
    ys = list(range(0, h, stride))
    xs = list(range(0, w, stride))

    for y0 in ys:
        y1 = min(h, y0 + tile_size)
        y0_adj = max(0, y1 - tile_size) if (y1 - y0 < tile_size and h >= tile_size) else y0
        for x0 in xs:
            if cancel_cb and cancel_cb():
                raise DocumentProcessingError("Job was cancelled.")
            x1 = min(w, x0 + tile_size)
            x0_adj = max(0, x1 - tile_size) if (x1 - x0 < tile_size and w >= tile_size) else x0

            tile = arr[y0_adj:y1, x0_adj:x1, :]
            th, tw, _ = tile.shape

            # RRDBNet x2 requires even H and W for pixel_unshuffle(2)
            pad_h = (2 - th % 2) % 2 if scale == 2 else 0
            pad_w = (2 - tw % 2) % 2 if scale == 2 else 0
            if pad_h or pad_w:
                tile_in = np.pad(tile, ((0, pad_h), (0, pad_w), (0, 0)), mode="edge")
            else:
                tile_in = tile

            tensor = np.transpose(tile_in, (2, 0, 1))[None, :, :, :].astype(np.float32)
            out_tensor = session.run(None, {input_name: tensor})[0][0]  # 3, out_th, out_tw
            out_tile = np.clip(out_tensor[:, : th * scale, : tw * scale], 0.0, 1.0)

            mask = _feather_weight(th * scale, tw * scale, overlap * scale, y0_adj * scale, x0_adj * scale, out_h, out_w)
            oy0, oy1 = y0_adj * scale, y1 * scale
            ox0, ox1 = x0_adj * scale, x1 * scale
            acc[:, oy0:oy1, ox0:ox1] += out_tile * mask
            weight_acc[:, oy0:oy1, ox0:ox1] += mask

    blended = np.clip(acc / np.maximum(weight_acc, 1e-6), 0.0, 1.0)
    out_u8 = np.rint(np.transpose(blended, (1, 2, 0)) * 255.0).astype(np.uint8)
    return Image.fromarray(out_u8, mode="RGB")


def _upscale_single(
    input_path: Path,
    input_mime: str,
    scale: float,
    mode: str,
    output_format: str,
    quality: int,
    cancel_cb: Callable[[], bool] | None = None,
) -> tuple[bytes, str, str, str, dict, bytes | None, bytes | None]:
    if scale < 1.1 or scale > 8.0:
        raise DocumentProcessingError("Scale must be between 1.1x and 8x.")

    try:
        with Image.open(input_path) as raw_img:
            if getattr(raw_img, "is_animated", False) or getattr(raw_img, "n_frames", 1) > 1:
                raise DocumentProcessingError(
                    "Multi-page TIFF and animated WebP images are not supported. Please upload a single-frame image."
                )
            img = ImageOps.exif_transpose(raw_img)
            img.load()
    except DocumentProcessingError:
        raise
    except Exception:
        raise DocumentProcessingError("Could not read image file; it may be damaged or unsupported.")

    bw, bh = img.size
    in_pixels = bw * bh
    if in_pixels > settings.UPSCALE_MAX_INPUT_PIXELS:
        raise DocumentProcessingError(
            f"Image exceeds maximum input limit ({settings.UPSCALE_MAX_INPUT_PIXELS:,} pixels)."
        )
    aw, ah = max(1, round(bw * scale)), max(1, round(bh * scale))
    if aw * ah > settings.UPSCALE_MAX_OUTPUT_PIXELS:
        raise DocumentProcessingError(
            f"Upscaled image ({aw}x{ah}) exceeds maximum output limit ({settings.UPSCALE_MAX_OUTPUT_PIXELS:,} pixels)."
        )

    srgb_img = _convert_icc_to_srgb(img)
    has_alpha = srgb_img.mode == "RGBA"

    # Generate browser-safe PNG preview of the original if input is TIFF or BMP
    preview_before_png: bytes | None = None
    if input_mime in ("image/tiff", "image/bmp"):
        pb = io.BytesIO()
        srgb_img.save(pb, format="PNG")
        preview_before_png = pb.getvalue()

    if mode == "ai":
        base_scale = 2 if scale <= 2.0 else 4
        if has_alpha:
            alpha = srgb_img.getchannel("A").resize((aw, ah), Image.Resampling.LANCZOS)
            up_rgb = _ai_upscale_rgb(srgb_img.convert("RGB"), scale=base_scale, cancel_cb=cancel_cb)
            if up_rgb.size != (aw, ah):
                up_rgb = up_rgb.resize((aw, ah), Image.Resampling.LANCZOS)
            up_img = up_rgb.convert("RGBA")
            up_img.putalpha(alpha)
        else:
            up_img = _ai_upscale_rgb(srgb_img, scale=base_scale, cancel_cb=cancel_cb)
            if up_img.size != (aw, ah):
                up_img = up_img.resize((aw, ah), Image.Resampling.LANCZOS)
    else:
        up_img = srgb_img.resize((aw, ah), Image.Resampling.LANCZOS)

    fmt_key = MIME_TO_FORMAT_KEY.get(input_mime, "png") if output_format == "same" else output_format.lower()
    if fmt_key not in FORMAT_SPEC:
        fmt_key = "png"
    out_ext, out_mime, pil_fmt = FORMAT_SPEC[fmt_key]

    warning_msg: str | None = None
    save_img = up_img
    if pil_fmt in ("JPEG", "BMP") and up_img.mode == "RGBA":
        white_bg = Image.new("RGBA", up_img.size, (255, 255, 255, 255))
        save_img = Image.alpha_composite(white_bg, up_img).convert("RGB")
        if pil_fmt == "JPEG":
            warning_msg = "Transparency was replaced with a white background because JPG does not support transparency."
    elif pil_fmt in ("JPEG", "BMP") and up_img.mode != "RGB":
        save_img = up_img.convert("RGB")

    # Save without EXIF/GPS/personal metadata
    out_buf = io.BytesIO()
    q = max(20, min(int(quality), 95))
    if pil_fmt == "JPEG":
        save_img.save(out_buf, format="JPEG", quality=q, optimize=True)
    elif pil_fmt == "WEBP":
        save_img.save(out_buf, format="WEBP", quality=q, method=6)
    elif pil_fmt == "PNG":
        save_img.save(out_buf, format="PNG", optimize=True)
    else:
        save_img.save(out_buf, format=pil_fmt)

    preview_after_png: bytes | None = None
    if out_mime in ("image/tiff", "image/bmp"):
        pa = io.BytesIO()
        save_img.save(pa, format="PNG")
        preview_after_png = pa.getvalue()

    meta = {
        "before_width": bw,
        "before_height": bh,
        "after_width": aw,
        "after_height": ah,
        "before_bytes": input_path.stat().st_size,
        "after_bytes": len(out_buf.getvalue()),
        "mode": mode,
        "scale": scale,
    }
    if warning_msg:
        meta["warning"] = warning_msg

    return out_buf.getvalue(), out_ext, out_mime, pil_fmt, meta, preview_before_png, preview_after_png


def upscale_images(
    input_paths: list[Path],
    input_mimes: list[str],
    output_base_path: Path,
    scale: float = 2.0,
    mode: str = "ai",
    output_format: str = "same",
    quality: int = 90,
    progress_cb: Callable[[int, str], None] | None = None,
    cancel_cb: Callable[[], bool] | None = None,
) -> tuple[Path, str, str, str, dict, bytes | None, bytes | None]:
    if not input_paths:
        raise DocumentProcessingError("Please upload at least one image.")
    if len(input_paths) > settings.UPSCALE_MAX_FILES:
        raise DocumentProcessingError(f"Maximum {settings.UPSCALE_MAX_FILES} images allowed per job.")

    if len(input_paths) == 1:
        if progress_cb:
            progress_cb(20, f"Upscaling image ({mode.upper()} {scale}x)")
        out_bytes, out_ext, out_mime, _, meta, prev_before, prev_after = _upscale_single(
            input_paths[0],
            input_mimes[0],
            scale=scale,
            mode=mode,
            output_format=output_format,
            quality=quality,
            cancel_cb=cancel_cb,
        )
        final_path = output_base_path.with_suffix(out_ext)
        final_path.write_bytes(out_bytes)
        if progress_cb:
            progress_cb(95, "Finalizing")
        return final_path, out_ext, out_mime, f"upscaled_{scale}x{out_ext}", meta, prev_before, prev_after

    zip_path = output_base_path.with_suffix(".zip")
    total_before = 0
    total_after = 0
    warnings: list[str] = []
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx, (p, mime) in enumerate(zip(input_paths, input_mimes)):
            if cancel_cb and cancel_cb():
                raise DocumentProcessingError("Job was cancelled.")
            out_bytes, out_ext, _, _, item_meta, _, _ = _upscale_single(
                p,
                mime,
                scale=scale,
                mode=mode,
                output_format=output_format,
                quality=quality,
                cancel_cb=cancel_cb,
            )
            total_before += item_meta["before_bytes"]
            total_after += item_meta["after_bytes"]
            if item_meta.get("warning") and item_meta["warning"] not in warnings:
                warnings.append(item_meta["warning"])
            zf.writestr(f"image_{idx + 1:03d}_{scale}x{out_ext}", out_bytes)
            if progress_cb:
                progress_cb(10 + int(((idx + 1) / len(input_paths)) * 85), f"Upscaled {idx + 1} of {len(input_paths)}")

    meta = {
        "files_upscaled": len(input_paths),
        "before_bytes": total_before,
        "after_bytes": total_after,
        "mode": mode,
        "scale": scale,
    }
    if warnings:
        meta["warning"] = warnings[0]
    return zip_path, ".zip", "application/zip", f"upscaled_{scale}x.zip", meta, None, None
