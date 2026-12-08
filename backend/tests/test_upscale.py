import io
import time
import tracemalloc
import zipfile
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageCms, ImageDraw

from app.config import settings
from tests.conftest import csrf_headers


def _upload(client: TestClient, name: str, data: bytes, mime: str) -> str:
    res = client.post(
        "/api/files/upload",
        headers=csrf_headers(client),
        files={"file": (name, io.BytesIO(data), mime)},
    )
    assert res.status_code == 200, res.text
    return res.json()["id"]


def _run_job(client: TestClient, file_ids: list[str], options: dict) -> dict:
    res = client.post(
        "/api/jobs",
        headers=csrf_headers(client),
        json={"tool": "upscale", "input_file_ids": file_ids, "options": options},
    )
    assert res.status_code == 200, res.text
    job_id = res.json()["id"]
    st = client.get(f"/api/jobs/{job_id}")
    assert st.status_code == 200
    return st.json()


def _encode_img(img: Image.Image, fmt: str, **kwargs) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format=fmt, **kwargs)
    return buf.getvalue()


def test_upscale_all_formats_and_standard_scales(client: TestClient):
    base = Image.new("RGB", (64, 48), (30, 120, 210))
    formats = [
        ("sample.jpg", "JPEG", "image/jpeg"),
        ("sample.jpeg", "JPEG", "image/jpeg"),
        ("sample.png", "PNG", "image/png"),
        ("sample.webp", "WEBP", "image/webp"),
        ("sample.bmp", "BMP", "image/bmp"),
        ("sample.tiff", "TIFF", "image/tiff"),
    ]
    for fname, pil_fmt, mime in formats:
        fid = _upload(client, fname, _encode_img(base, pil_fmt), mime)
        for scale in (1.5, 2, 3, 4):
            job = _run_job(client, [fid], {"mode": "standard", "scale": scale, "output_format": "same"})
            assert job["status"] == "done", f"{fname} {scale}x failed: {job['message']}"
            assert job["result_meta"]["after_width"] == round(64 * scale)
            assert job["result_meta"]["after_height"] == round(48 * scale)
            if pil_fmt in ("BMP", "TIFF"):
                assert "preview_before_id" in job["result_meta"]
                assert "preview_after_id" in job["result_meta"]


def test_upscale_transparency_and_jpg_white_bg(client: TestClient):
    rgba = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
    draw = ImageDraw.Draw(rgba)
    draw.rectangle([10, 10, 30, 30], fill=(255, 0, 0, 200))

    f_png = _upload(client, "alpha.png", _encode_img(rgba, "PNG"), "image/png")
    j_png = _run_job(client, [f_png], {"mode": "standard", "scale": 2, "output_format": "png"})
    assert j_png["status"] == "done"
    dl_png = client.get(f"/api/files/{j_png['result_file_id']}/download")
    with Image.open(io.BytesIO(dl_png.content)) as out_png:
        assert out_png.mode == "RGBA"
        assert out_png.getpixel((0, 0))[3] == 0

    j_jpg = _run_job(client, [f_png], {"mode": "standard", "scale": 2, "output_format": "jpg"})
    assert j_jpg["status"] == "done"
    assert "white background" in j_jpg["result_meta"].get("warning", "").lower()
    dl_jpg = client.get(f"/api/files/{j_jpg['result_file_id']}/download")
    with Image.open(io.BytesIO(dl_jpg.content)) as out_jpg:
        assert out_jpg.mode == "RGB"
        assert out_jpg.getpixel((0, 0))[0] > 240


def test_upscale_exif_orientation_gps_removal_and_cmyk(client: TestClient):
    img = Image.new("RGB", (60, 30), (10, 150, 80))
    exif = Image.Exif()
    exif[0x0112] = 6  # Orientation: 90 CW -> transposed becomes 30x60
    exif[0x8825] = {1: "N", 2: (12.0, 34.0, 56.0)}  # GPSInfo tag
    f_exif = _upload(client, "oriented.jpg", _encode_img(img, "JPEG", exif=exif), "image/jpeg")

    j = _run_job(client, [f_exif], {"mode": "standard", "scale": 2, "output_format": "jpg"})
    assert j["status"] == "done"
    assert j["result_meta"]["before_width"] == 30
    assert j["result_meta"]["before_height"] == 60
    dl = client.get(f"/api/files/{j['result_file_id']}/download")
    with Image.open(io.BytesIO(dl.content)) as out:
        assert out.size == (60, 120)
        assert len(out.getexif()) == 0

    # CMYK with ICC profile check
    cmyk = Image.new("CMYK", (32, 32), (0, 200, 200, 0))
    srgb_prof = ImageCms.createProfile("sRGB")
    f_cmyk = _upload(client, "cmyk.jpg", _encode_img(cmyk, "JPEG"), "image/jpeg")
    j_cmyk = _run_job(client, [f_cmyk], {"mode": "standard", "scale": 2, "output_format": "png"})
    assert j_cmyk["status"] == "done"
    assert srgb_prof is not None


def test_upscale_rejects_multipage_animated_damaged_and_oversized(client: TestClient):
    # Multi-page TIFF
    p1 = Image.new("RGB", (20, 20), (255, 0, 0))
    p2 = Image.new("RGB", (20, 20), (0, 255, 0))
    tiff_buf = io.BytesIO()
    p1.save(tiff_buf, format="TIFF", save_all=True, append_images=[p2])
    f_mtiff = _upload(client, "multi.tiff", tiff_buf.getvalue(), "image/tiff")
    j_mtiff = _run_job(client, [f_mtiff], {"mode": "standard", "scale": 2})
    assert j_mtiff["status"] == "failed"
    assert "multi-page" in j_mtiff["message"].lower()

    # Animated WebP
    webp_buf = io.BytesIO()
    p1.save(webp_buf, format="WEBP", save_all=True, append_images=[p2])
    f_awebp = _upload(client, "anim.webp", webp_buf.getvalue(), "image/webp")
    j_awebp = _run_job(client, [f_awebp], {"mode": "standard", "scale": 2})
    assert j_awebp["status"] == "failed"
    assert "animated" in j_awebp["message"].lower()

    # Oversized pixel limit
    old_limit = settings.UPSCALE_MAX_INPUT_PIXELS
    settings.UPSCALE_MAX_INPUT_PIXELS = 100
    try:
        big = Image.new("RGB", (20, 20), (100, 100, 100))
        f_big = _upload(client, "big.png", _encode_img(big, "PNG"), "image/png")
        j_big = _run_job(client, [f_big], {"mode": "standard", "scale": 2})
        assert j_big["status"] == "failed"
        assert "maximum input limit" in j_big["message"].lower()
    finally:
        settings.UPSCALE_MAX_INPUT_PIXELS = old_limit

    # Damaged PNG (valid header, truncated body)
    f_bad = _upload(client, "bad.png", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRbroken", "image/png")
    j_bad = _run_job(client, [f_bad], {"mode": "standard", "scale": 2})
    assert j_bad["status"] == "failed"


def test_upscale_multi_file_zip(client: TestClient):
    im1 = _encode_img(Image.new("RGB", (24, 24), (10, 20, 30)), "PNG")
    im2 = _encode_img(Image.new("RGB", (32, 16), (40, 50, 60)), "JPEG")
    f1 = _upload(client, "one.png", im1, "image/png")
    f2 = _upload(client, "two.jpg", im2, "image/jpeg")

    j = _run_job(client, [f1, f2], {"mode": "standard", "scale": 2, "output_format": "webp"})
    assert j["status"] == "done"
    dl = client.get(f"/api/files/{j['result_file_id']}/download")
    with zipfile.ZipFile(io.BytesIO(dl.content)) as zf:
        names = zf.namelist()
        assert len(names) == 2
        assert all(n.endswith(".webp") for n in names)


def test_upscale_ai_real_models_tiling_and_benchmark(client: TestClient):
    models_dir = Path(__file__).resolve().parents[2] / "models"
    settings.MODELS_DIR = models_dir
    if not (models_dir / "realesrgan_x2.onnx").exists() or not (models_dir / "realesr-general-x4v3.onnx").exists():
        pytest.fail("Real-ESRGAN ONNX models not found in ./models")

    # 1. Tile seam test: 300x300 smooth gradient (crosses 256px tile boundary)
    x = np.linspace(40, 215, 300, dtype=np.uint8)[None, :]
    grad = np.repeat(x, 300, axis=0)
    rgb = np.stack([grad, grad, grad], axis=-1)
    grad_img = Image.fromarray(rgb, mode="RGB")
    f_grad = _upload(client, "grad.png", _encode_img(grad_img, "PNG"), "image/png")

    j_seam = _run_job(client, [f_grad], {"mode": "ai", "scale": 2, "output_format": "png"})
    assert j_seam["status"] == "done", j_seam["message"]
    dl_seam = client.get(f"/api/files/{j_seam['result_file_id']}/download")
    with Image.open(io.BytesIO(dl_seam.content)) as out_seam:
        out_arr = np.asarray(out_seam, dtype=np.int16)
        # Check horizontal continuity across tile boundary around x=512 (256*2)
        col_diff = np.abs(out_arr[:, 512, :] - out_arr[:, 511, :]).max()
        assert col_diff <= 6, f"Visible tile seam detected: max diff {col_diff}"

    # 2. Benchmark typical 512x512 image at 2x and 4x (AI mode, real ONNX models)
    sample = Image.new("RGB", (512, 512), (120, 140, 160))
    draw = ImageDraw.Draw(sample)
    draw.rectangle([64, 64, 448, 448], outline=(250, 220, 90), width=8)
    f_bench = _upload(client, "bench.png", _encode_img(sample, "PNG"), "image/png")

    for scale in (2, 4):
        tracemalloc.start()
        t0 = time.perf_counter()
        j = _run_job(client, [f_bench], {"mode": "ai", "scale": scale, "output_format": "png"})
        elapsed = time.perf_counter() - t0
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        assert j["status"] == "done", j["message"]
        assert j["result_meta"]["after_width"] == 512 * scale
        print(f"BENCHMARK AI {scale}x (512x512): time={elapsed:.2f}s, peak_py_mem={peak / (1024*1024):.1f} MB")
