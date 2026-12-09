"""
Download official SIL OFL-1.1 Noto Sans & Noto Sans Tamil fonts into backend/fonts/
for offline HarfBuzz shaping and subsetted PDF embedding.
"""
import hashlib
import urllib.request
from pathlib import Path

FONTS_DIR = Path(__file__).resolve().parents[1] / "fonts"

FONT_URLS = {
    "NotoSans-Regular.ttf": "https://github.com/notofonts/notofonts.github.io/raw/main/fonts/NotoSans/hinted/ttf/NotoSans-Regular.ttf",
    "NotoSans-Bold.ttf": "https://github.com/notofonts/notofonts.github.io/raw/main/fonts/NotoSans/hinted/ttf/NotoSans-Bold.ttf",
    "NotoSans-Italic.ttf": "https://github.com/notofonts/notofonts.github.io/raw/main/fonts/NotoSans/hinted/ttf/NotoSans-Italic.ttf",
    "NotoSans-BoldItalic.ttf": "https://github.com/notofonts/notofonts.github.io/raw/main/fonts/NotoSans/hinted/ttf/NotoSans-BoldItalic.ttf",
    "NotoSansTamil-Regular.ttf": "https://github.com/notofonts/notofonts.github.io/raw/main/fonts/NotoSansTamil/hinted/ttf/NotoSansTamil-Regular.ttf",
    "NotoSansTamil-Bold.ttf": "https://github.com/notofonts/notofonts.github.io/raw/main/fonts/NotoSansTamil/hinted/ttf/NotoSansTamil-Bold.ttf",
}


def main() -> None:
    FONTS_DIR.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    for fname, url in FONT_URLS.items():
        dest = FONTS_DIR / fname
        if not dest.exists():
            print(f"Downloading {fname}...")
            urllib.request.urlretrieve(url, dest)
        digest = hashlib.sha256(dest.read_bytes()).hexdigest()
        lines.append(f"{digest}  {fname}")
        print(f"Ready: {fname} ({dest.stat().st_size} bytes, sha256={digest[:16]}...)")
    (FONTS_DIR / "checksums.sha256").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
