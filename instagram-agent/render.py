"""يحوّل مسودة منشور (post.json) إلى صور كاروسل JPEG + ملف كابشن.

الاستخدام:
    python render.py posts/2026-12-01-example
"""
import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup, escape
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
MAX_SLIDES = 10  # حد انستجرام للكاروسل عبر API
SLIDE_TYPES = {"cover", "content", "ad"}


def load_brand() -> dict:
    return yaml.safe_load((ROOT / "brand.yaml").read_text(encoding="utf-8"))


def highlight(text: str) -> Markup:
    """النص بين *نجمتين* يظهر بلون العلامة."""
    return Markup(re.sub(r"\*(.+?)\*", r"<em>\1</em>", str(escape(text))))


def validate(post: dict) -> list[dict]:
    slides = list(post.get("slides") or [])
    if not slides:
        sys.exit("خطأ: لا توجد شرائح في post.json")
    for i, s in enumerate(slides, 1):
        if s.get("type") not in SLIDE_TYPES:
            sys.exit(f"خطأ: الشريحة {i} نوعها غير معروف: {s.get('type')!r}")
    # شريحة الإعلان تُضاف تلقائياً في الأخير ما لم يُطلب غير ذلك
    if post.get("include_ad", True) and not any(s["type"] == "ad" for s in slides):
        slides.append({"type": "ad"})
    if len(slides) > MAX_SLIDES:
        sys.exit(f"خطأ: {len(slides)} شرائح، والحد الأقصى {MAX_SLIDES}")
    return slides


def build_caption(post: dict, ad: dict) -> str:
    parts = [post.get("caption", "").strip()]
    if post.get("include_ad", True):
        lines = [f"📌 {ad['headline']}"] if ad.get("headline") else []
        for key, icon in (("offer", "🎁"), ("price", "💰"), ("date", "🗓"), ("phone", "📱"), ("website", "🔗")):
            if ad.get(key):
                lines.append(f"{icon} {ad[key]}")
        if ad.get("cta"):
            lines.append(f"👈 {ad['cta']}")
        parts.append("\n".join(lines))
    tags = post.get("hashtags") or []
    if tags:
        parts.append(" ".join(t if t.startswith("#") else f"#{t}" for t in tags))
    return "\n\n".join(p for p in parts if p)


def render(post_dir: Path) -> list[Path]:
    brand = load_brand()
    post = json.loads((post_dir / "post.json").read_text(encoding="utf-8"))
    slides = validate(post)
    ad = {**brand.get("ad", {}), **(post.get("ad") or {})}

    env = Environment(loader=FileSystemLoader(ROOT / "templates"), autoescape=select_autoescape(["html"]))
    env.filters["highlight"] = highlight
    html = env.get_template("carousel.html").render(
        brand=brand,
        c=brand["colors"],
        ad=ad,
        slides=slides,
        logo=(ROOT / brand["logo"]).as_uri() if brand.get("logo") else "",
        font_regular=(ROOT / brand["font"]["regular"]).as_uri(),
        font_bold=(ROOT / brand["font"]["bold"]).as_uri(),
    )

    for old in post_dir.glob("slide-*.jpg"):
        old.unlink()

    out: list[Path] = []
    with tempfile.TemporaryDirectory() as tmp:
        page_file = Path(tmp) / "carousel.html"
        page_file.write_text(html, encoding="utf-8")
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH") or None)
            page = browser.new_page(viewport={"width": 1080, "height": 1350})
            page.goto(page_file.as_uri())
            page.evaluate("document.fonts.ready")
            for i in range(1, len(slides) + 1):
                path = post_dir / f"slide-{i}.jpg"
                page.locator(f"#slide-{i}").screenshot(path=str(path), type="jpeg", quality=92)
                out.append(path)
            browser.close()

    (post_dir / "caption.md").write_text(build_caption(post, ad) + "\n", encoding="utf-8")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="تحويل post.json إلى صور كاروسل")
    parser.add_argument("post_dir", type=Path, help="مجلد المنشور الذي يحتوي post.json")
    args = parser.parse_args()
    paths = render(args.post_dir.resolve())
    print(f"تم: {len(paths)} شرائح + caption.md في {args.post_dir}")


if __name__ == "__main__":
    main()
