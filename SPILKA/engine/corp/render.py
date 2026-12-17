"""Конвертація (LibreOffice), прев'ю PDF, приведення додатків до PDF і позначка додатка
в колонтитулі (правий верхній кут першого аркуша, п. 10.6 Інструкції) з окремою нумерацією
сторінок кожного додатка (п. 10.10, 6.4)."""
from __future__ import annotations

import hashlib
import io
import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from . import config

LO_LOCALE_XCU = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Setup/L10N"><prop oor:name="ooSetupSystemLocale" oor:op="fuse"><value>uk-UA</value></prop></item>
<item oor:path="/org.openoffice.Setup/L10N"><prop oor:name="ooLocale" oor:op="fuse"><value>uk-UA</value></prop></item>
</oor:items>
"""
MM = 72 / 25.4
FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSerif-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
]


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _lo_profile() -> str:
    prof = config.settings.data_dir / "lo_profile"
    user = prof / "user"
    user.mkdir(parents=True, exist_ok=True)
    xcu = user / "registrymodifications.xcu"
    if not xcu.exists():
        xcu.write_text(LO_LOCALE_XCU, encoding="utf-8")
    return prof.resolve().as_uri()


_LO_LOCK = threading.Lock()


def lo_convert(src: Path, fmt: str, outdir: Path | None = None) -> Path:
    outdir = outdir or src.parent
    exe = shutil.which(config.settings.libreoffice) or shutil.which("soffice") or shutil.which("libreoffice")
    if not exe:
        raise RuntimeError("LibreOffice не знайдено — конвертація у PDF недоступна")
    filt = {"pdf": "pdf", "xls": "xls:MS Excel 97", "xlsx": "xlsx:Calc MS Excel 2007 XML", "docx": "docx:MS Word 2007 XML"}[fmt]
    with tempfile.TemporaryDirectory() as tmp:
        cmd = [exe, f"-env:UserInstallation={_lo_profile()}", "--headless", "--norestore", "--convert-to", filt,
               "--outdir", tmp, str(src)]
        with _LO_LOCK:      # один профіль LibreOffice — конвертації по черзі (паралельний запуск падає)
            res = subprocess.run(cmd, capture_output=True, timeout=240, env={**os.environ, "HOME": tmp})
        produced = list(Path(tmp).glob(f"{src.stem}.{fmt}"))
        if not produced:
            raise RuntimeError(f"LibreOffice не створив {fmt}: {res.stderr.decode(errors='ignore')[:400]}")
        dst = outdir / produced[0].name
        shutil.move(str(produced[0]), dst)
        return dst


def bytes_to_pdf(data: bytes, filename: str) -> bytes:
    """Будь-який підтримуваний файл (PDF, DOCX/DOC/ODT/RTF, XLSX/XLS/ODS, PNG/JPG/TIFF) → PDF."""
    ext = Path(filename).suffix.lower()
    if ext == ".pdf" or data[:5] == b"%PDF-":
        return data
    if ext in (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp", ".heic"):
        return image_to_pdf(data)
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / ("attachment" + (ext or ".bin"))
        src.write_bytes(data)
        out = lo_convert(src, "pdf", Path(tmp))
        return out.read_bytes()


def image_to_pdf(data: bytes) -> bytes:
    """Зображення (скан, фото) → сторінка A4 з берегами Інструкції (30/10/20/20 мм)."""
    from PIL import Image
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    img = Image.open(io.BytesIO(data))
    img.load()
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    frames = []
    try:
        while True:
            frames.append(img.copy())
            img.seek(img.tell() + 1)
    except EOFError:
        pass
    buf = io.BytesIO()
    w, h = A4
    c = canvas.Canvas(buf, pagesize=A4)
    for fr in frames or [img]:
        if fr.mode not in ("RGB", "L"):
            fr = fr.convert("RGB")
        bw, bh = w - 40 * MM, h - 40 * MM
        iw, ih = fr.size
        s = min(bw / iw, bh / ih)
        dw, dh = iw * s, ih * s
        x = 30 * MM + (w - 40 * MM - dw) / 2
        y = 20 * MM + (bh - dh)
        c.drawImage(ImageReader(fr), x, y, dw, dh)
        c.showPage()
    c.save()
    return buf.getvalue()


def page_count(pdf: bytes) -> int:
    from pypdf import PdfReader
    return len(PdfReader(io.BytesIO(pdf)).pages)


def pdf_preview_png(pdf: Path | bytes, page: int = 1, dpi: int = 70) -> bytes:
    exe = shutil.which("pdftoppm")
    if not exe:
        raise RuntimeError("pdftoppm недоступний")
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in.pdf"
        src.write_bytes(pdf if isinstance(pdf, (bytes, bytearray)) else Path(pdf).read_bytes())
        subprocess.run([exe, "-r", str(dpi), "-f", str(page), "-l", str(page), "-png", str(src), f"{tmp}/p"],
                       capture_output=True, timeout=60)
        pngs = sorted(Path(tmp).glob("p*.png"))
        if not pngs:
            raise RuntimeError("Не вдалося створити прев'ю")
        return pngs[0].read_bytes()


def _font():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    if "PposSerif" in pdfmetrics.getRegisteredFontNames():
        return "PposSerif"
    for p in FONT_CANDIDATES:
        if Path(p).exists():
            pdfmetrics.registerFont(TTFont("PposSerif", p))
            return "PposSerif"
    return "Helvetica"


def wrap_lines(lines: list[str], width_pt: float, size: float) -> list[str]:
    from reportlab.pdfbase.pdfmetrics import stringWidth
    font = _font()
    out = []
    for ln in lines:
        words = ln.split(" ")
        cur = ""
        for w in words:
            cand = (cur + " " + w).strip()
            if stringWidth(cand, font, size) <= width_pt or not cur:
                cur = cand
            else:
                out.append(cur)
                cur = w
        if cur:
            out.append(cur)
    return out


def _band_is_free(pdf: bytes, top_pt: float, page_w: float, page_h: float, x0_pt: float) -> bool:
    """Чи порожня смуга вгорі першої сторінки праворуч (куди ставиться позначка додатка)."""
    exe = shutil.which("pdftoppm")
    if not exe:
        return False
    dpi = 40
    try:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "in.pdf"
            src.write_bytes(pdf)
            subprocess.run([exe, "-r", str(dpi), "-f", "1", "-l", "1", "-gray", "-png", str(src), f"{tmp}/p"],
                           capture_output=True, timeout=60)
            pngs = sorted(Path(tmp).glob("p*.png"))
            if not pngs:
                return False
            from PIL import Image
            im = Image.open(pngs[0]).convert("L")
            sx, sy = im.width / page_w, im.height / page_h
            box = (int(x0_pt * sx), 0, im.width, max(1, int(top_pt * sy)))
            region = im.crop(box)
            dark = sum(1 for v in region.getdata() if v < 200)
            return dark <= max(2, region.width * region.height // 400)
    except Exception:  # noqa: BLE001
        return False


def stamp_attachment(pdf: bytes, lines: list[str], *, number_pages: bool = True, size: float = 10.0) -> tuple[bytes, int]:
    """Позначка «Додаток N / до … / від … № …» у колонтитулі (правий верхній кут першого аркуша,
    дрібним шрифтом), нумерація сторінок додатка з другої (посередині вгорі).
    Якщо верх першої сторінки зайнятий змістом, сторінка пропорційно зменшується, щоб звільнити
    місце під колонтитул і нічого не перекрити."""
    from pypdf import PageObject, PdfReader, PdfWriter, Transformation
    from reportlab.pdfgen import canvas

    reader = PdfReader(io.BytesIO(pdf))
    writer = PdfWriter()
    font = _font()
    lead = size * 1.15
    for i, page in enumerate(reader.pages):
        w = float(page.mediabox.width)
        h = float(page.mediabox.height)
        rot = (page.get("/Rotate") or 0) % 360
        if rot in (90, 270):
            w, h = h, w
        right = 10 * MM
        box_w = min(85 * MM, w * 0.45)
        overlay = io.BytesIO()
        c = canvas.Canvas(overlay, pagesize=(w, h))
        c.setFont(font, size)
        target = page
        if i == 0 and lines:
            wrapped = wrap_lines(lines, box_w, size)
            band = 8 * MM + lead * len(wrapped) + 2 * MM
            if not _band_is_free(pdf, band, w, h, w - right - box_w):
                s = (h - band - 2 * MM) / h
                blank = PageObject.create_blank_page(width=w, height=h)
                blank.merge_transformed_page(page, Transformation().scale(s, s).translate((w - w * s) / 2, 0))
                target = blank
            y = h - 8 * MM - size
            x_left = w - right - box_w
            for ln in wrapped:
                c.drawString(x_left, y, ln)
                y -= lead
        elif i > 0 and number_pages:
            c.drawCentredString(w / 2, h - 10 * MM, str(i + 1))
        c.save()
        ov = PdfReader(io.BytesIO(overlay.getvalue())).pages[0]
        target.merge_page(ov)
        writer.add_page(target)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue(), len(reader.pages)


def merge_pdfs(parts: list[bytes]) -> bytes:
    from pypdf import PdfReader, PdfWriter
    w = PdfWriter()
    for p in parts:
        r = PdfReader(io.BytesIO(p))
        for pg in r.pages:
            w.add_page(pg)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def docx_to_pdf(docx: bytes, stem: str = "document") -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / f"{stem}.docx"
        src.write_bytes(docx)
        return lo_convert(src, "pdf", Path(tmp)).read_bytes()
