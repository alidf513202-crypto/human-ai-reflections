"""عامل «تصميم الإعلان» لإعلانات السيارات.

يقرأ ad.json (حقول السيارة + الصور) ويُخرج:
  slide-1.jpg      الغلاف بقالب العميل
  slide-2.jpg …    باقي الصور بمقاس 4:5 دون قص السيارة (خلفية ضبابية من نفس الصورة)
  caption.txt      الكابشن بالبنية الثابتة + الهاشتاقات

الأرقام تُنسخ من ad.json كما هي؛ لا شيء هنا يولّد أرقاماً.

الاستخدام:
    python car_ad.py clients/abusaad/posts/test-suzuki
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
from PIL import Image, ImageFilter, ImageOps
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
W, H = 1080, 1350
MAX_PHOTOS = 10  # حد كاروسل انستجرام عبر API
REQUIRED = ["make", "model", "year", "spec", "mileage", "price", "location", "phone"]


# ---------- قراءة البيانات ----------

def find_client_dir(post_dir: Path) -> Path:
    for p in [post_dir, *post_dir.parents]:
        if (p / "client.yaml").exists():
            return p
    sys.exit("خطأ: لم أجد client.yaml في مجلد المنشور أو ما فوقه")


def normalize_make(text: str, spelling: dict) -> str:
    for wrong, right in (spelling or {}).items():
        text = re.sub(rf"(?<!\w){re.escape(wrong)}(?!\w)", right, text)
    return text.strip()


def normalize_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone)
    if digits.startswith("00971"):
        digits = "0" + digits[5:]
    elif digits.startswith("971"):
        digits = "0" + digits[3:]
    return digits


def load_ad(post_dir: Path, client: dict) -> dict:
    ad = json.loads((post_dir / "ad.json").read_text(encoding="utf-8"))
    missing = [k for k in REQUIRED if not str(ad.get(k, "")).strip()]
    if missing:
        sys.exit(f"ناقص: {', '.join(missing)} — يرجع للموظفة")
    spelling = client.get("brand_spelling", {})
    ad["make"] = normalize_make(ad["make"], spelling)
    ad["model"] = normalize_make(ad["model"], spelling)
    ad["phone"] = normalize_phone(ad["phone"])
    if not re.fullmatch(r"05\d{8}", ad["phone"]):
        sys.exit(f"رقم الهاتف غير صالح: {ad['phone']} — يرجع للموظفة")
    photos = [post_dir / p for p in ad.get("photos", [])]
    if not photos:
        sys.exit("لا توجد صور — يرجع للموظفة")
    for p in photos:
        if not p.exists():
            sys.exit(f"الصورة غير موجودة: {p.name}")
    if len(photos) > MAX_PHOTOS:
        photos = photos[:MAX_PHOTOS]
    ad["_photos"] = photos
    return ad


# ---------- الكابشن ----------

def tag(*parts: str) -> str:
    return "#" + "_".join(re.sub(r"\s+", "_", p.strip()) for p in parts if p and p.strip())


def title_of(ad: dict) -> str:
    return " ".join(str(ad[k]).strip() for k in ("make", "model", "year", "spec") if str(ad.get(k, "")).strip())


def build_caption(ad: dict, client: dict) -> str:
    cap = client.get("caption", {})
    price = str(ad["price"]).strip()
    if ad.get("negotiable"):
        price += f" {cap.get('negotiable_text', 'قابل للتفاوض')}"
    lines = [title_of(ad)]
    if str(ad.get("cylinders", "")).strip():
        lines.append(f"{ad['cylinders']} سلندر")
    lines += [
        f"الممشى: {ad['mileage']}",
        f"السعر: {price}",
        f"مكان السيارة: {ad['location']}",
        f"رقم التواصل: {ad['phone']}",
    ]
    if str(ad.get("notes", "")).strip():
        lines.append(ad["notes"].strip())
    tags = [
        "#" + cap.get("brand_hashtag", ""),
        tag(ad["make"]),
        tag(ad["make"], ad["model"]),
        tag(ad["model"], str(ad["year"])),
        tag("سيارات", ad["location"]),
    ]
    return "\n".join(lines) + "\n\n" + " ".join(dict.fromkeys(t for t in tags if len(t) > 1)) + "\n"


# ---------- الصور ----------

def fit_on_blur(src: Path, dst: Path) -> None:
    """يضع الصورة كاملة داخل 1080×1350 فوق نسخة مكبّرة ومموّهة منها، فلا تُقص السيارة."""
    im = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
    bg = ImageOps.fit(im, (W, H)).filter(ImageFilter.GaussianBlur(40))
    bg = Image.blend(bg, Image.new("RGB", (W, H), (0, 0, 0)), 0.25)
    fg = ImageOps.contain(im, (W, H))
    bg.paste(fg, ((W - fg.width) // 2, (H - fg.height) // 2))
    bg.save(dst, "JPEG", quality=92)


def render_cover(ad: dict, client: dict, client_dir: Path, dst: Path) -> None:
    env = Environment(loader=FileSystemLoader(client_dir), autoescape=select_autoescape(["html"]))
    html = env.get_template("cover.html").render(
        c=client["colors"],
        photo=ad["_photos"][0].resolve().as_uri(),
        focus=ad.get("cover_focus", "center 60%"),
        phone=ad["phone"],
        title=title_of(ad),
        logo=(client_dir / client["logo"]).resolve().as_uri(),
        brand_label=client["brand_label"],
        under_label=client["under_label"],
        font_arabic=(ROOT / client["fonts"]["arabic"]).as_uri(),
        font_latin=(ROOT / client["fonts"]["latin"]).as_uri(),
    )
    with tempfile.TemporaryDirectory() as tmp:
        page_file = Path(tmp) / "cover.html"
        page_file.write_text(html, encoding="utf-8")
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH") or None)
            page = browser.new_page(viewport={"width": W, "height": H})
            page.goto(page_file.as_uri())
            page.wait_for_load_state("networkidle")
            page.evaluate("document.fonts.ready.then(() => window.fitText())")
            page.locator("#cover").screenshot(path=str(dst), type="jpeg", quality=92)
            browser.close()


# ---------- التشغيل ----------

def build(post_dir: Path) -> list[Path]:
    client_dir = find_client_dir(post_dir)
    client = yaml.safe_load((client_dir / "client.yaml").read_text(encoding="utf-8"))
    ad = load_ad(post_dir, client)

    out_dir = post_dir / "out"
    out_dir.mkdir(exist_ok=True)
    for old in out_dir.glob("slide-*.jpg"):
        old.unlink()

    slides = [out_dir / "slide-1.jpg"]
    render_cover(ad, client, client_dir, slides[0])
    for i, photo in enumerate(ad["_photos"][1:], start=2):
        dst = out_dir / f"slide-{i}.jpg"
        fit_on_blur(photo, dst)
        slides.append(dst)
    (out_dir / "caption.txt").write_text(build_caption(ad, client), encoding="utf-8")
    return slides


def main() -> None:
    parser = argparse.ArgumentParser(description="تصميم إعلان سيارة: غلاف + صور + كابشن")
    parser.add_argument("post_dir", type=Path)
    args = parser.parse_args()
    slides = build(args.post_dir.resolve())
    print(f"تم: {len(slides)} شرائح + caption.txt في {args.post_dir / 'out'}")


if __name__ == "__main__":
    main()
