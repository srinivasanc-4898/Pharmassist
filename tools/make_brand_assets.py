"""
make_brand_assets.py - Regenerates the PharmAssist icon and logos in assets/.

    python tools/make_brand_assets.py

Original artwork drawn with Qt (no external images): a teal rounded tile with
a white medical cross and a small capsule. Writes icon.png, icon.ico (16-256 px,
all sizes Windows needs for the taskbar, title bar and desktop), logo_sidebar.png
(light text, for the dark sidebar and login panel), logo_login.png (dark text)
and design/icon.svg.
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt, QRectF, QPointF  # noqa: E402
from PySide6.QtGui import (QGuiApplication, QImage, QPainter, QColor, QLinearGradient, QFont, QPainterPath,  # noqa: E402
                           QFontMetrics)

ASSETS = Path(__file__).resolve().parent.parent / "assets"
TEAL_TOP, TEAL_BOTTOM = QColor("#14B8A6"), QColor("#0F766E")
NAME = "PharmAssist"


def draw_mark(p: QPainter, x, y, s):
    """The icon, s x s pixels, top-left at (x, y)."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    grad = QLinearGradient(QPointF(x, y), QPointF(x + s, y + s))
    grad.setColorAt(0, TEAL_TOP)
    grad.setColorAt(1, TEAL_BOTTOM)
    p.setPen(Qt.NoPen)
    p.setBrush(grad)
    p.drawRoundedRect(QRectF(x, y, s, s), s * 0.22, s * 0.22)
    # white cross
    arm, length = s * 0.20, s * 0.58
    cx, cy = x + s * 0.46, y + s * 0.46
    p.setBrush(QColor("white"))
    p.drawRoundedRect(QRectF(cx - arm / 2, cy - length / 2, arm, length), arm * 0.32, arm * 0.32)
    p.drawRoundedRect(QRectF(cx - length / 2, cy - arm / 2, length, arm), arm * 0.32, arm * 0.32)
    # small capsule, bottom-right (only when big enough to read)
    if s >= 32:
        p.translate(x + s * 0.76, y + s * 0.76)
        p.rotate(-45)
        w, h = s * 0.26, s * 0.12
        path = QPainterPath()
        path.addRoundedRect(QRectF(-w / 2, -h / 2, w, h), h / 2, h / 2)
        p.setBrush(QColor("#CCFBF1"))
        p.setPen(Qt.NoPen)
        p.drawPath(path)
        p.setBrush(QColor("#FDE68A"))
        half = QPainterPath()
        half.addRoundedRect(QRectF(0, -h / 2, w / 2, h), h / 2, h / 2)
        half.addRect(QRectF(0, -h / 2, h / 2, h))
        p.drawPath(half.simplified())
    p.restore()


def mark_image(size):
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    draw_mark(p, 0, 0, size)
    p.end()
    return img


def wordmark(path, text_color, height=108, family="Inter"):
    font = QFont(family)
    font.setPixelSize(int(height * 0.40))
    font.setWeight(QFont.Bold)
    fm = QFontMetrics(font)
    mark = int(height * 0.78)
    gap = int(height * 0.16)
    width = mark + gap + fm.horizontalAdvance(NAME) + 8
    img = QImage(width, height, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    draw_mark(p, 0, (height - mark) / 2, mark)
    p.setFont(font)
    p.setPen(QColor(text_color))
    baseline = height / 2 + (fm.ascent() - fm.descent()) / 2
    p.drawText(QPointF(mark + gap, baseline), NAME)
    p.end()
    img.save(str(path))


def main():
    QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    mark_image(768).save(str(ASSETS / "icon.png"))
    wordmark(ASSETS / "logo_sidebar.png", "#FFFFFF")
    wordmark(ASSETS / "logo_login.png", "#0F172A", height=180)
    sizes = [16, 24, 32, 48, 64, 128, 256]
    tmp = []
    for s in sizes:
        f = ASSETS / f"_icon_{s}.png"
        mark_image(s).save(str(f))
        tmp.append(f)
    from PIL import Image
    imgs = [Image.open(f) for f in tmp]
    imgs[-1].save(ASSETS / "icon.ico", sizes=[(s, s) for s in sizes], append_images=imgs[:-1])
    for f in tmp:
        f.unlink()
    (ASSETS / "design").mkdir(exist_ok=True)
    (ASSETS / "design" / "icon.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><defs><linearGradient id="g" x1="0" y1="0" '
        'x2="1" y2="1"><stop offset="0" stop-color="#14B8A6"/><stop offset="1" stop-color="#0F766E"/></linearGradient>'
        '</defs><rect width="100" height="100" rx="22" fill="url(#g)"/><rect x="36" y="17" width="20" height="58" rx="6.4" '
        'fill="#fff"/><rect x="17" y="36" width="58" height="20" rx="6.4" fill="#fff"/><g transform="translate(76 76) '
        'rotate(-45)"><rect x="-13" y="-6" width="26" height="12" rx="6" fill="#CCFBF1"/><path d="M0 -6h7a6 6 0 0 1 0 12h-7z" '
        'fill="#FDE68A"/></g></svg>', encoding="utf-8")
    print("assets written to", ASSETS)


if __name__ == "__main__":
    main()
