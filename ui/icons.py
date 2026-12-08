"""
icons.py - Small line-icon set for PharmAssist, drawn as inline SVG.

Original 24x24 stroke icons (no external icon font or image files needed,
so nothing extra to bundle in the .exe). icon("billing", "#fff") returns a
QIcon tinted to any color, which lets the same icon serve the dark sidebar,
light buttons, and disabled states.
"""
from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

# Each entry is the inner SVG markup (paths/shapes) for a 24x24 viewBox.
_PATHS = {
    "dashboard": '<rect x="3" y="3" width="7.5" height="9" rx="1.5"/><rect x="13.5" y="3" width="7.5" height="5" rx="1.5"/>'
                 '<rect x="13.5" y="11" width="7.5" height="10" rx="1.5"/><rect x="3" y="15" width="7.5" height="6" rx="1.5"/>',
    "billing": '<path d="M6 2.5h12a1 1 0 0 1 1 1V21l-2.5-1.5L14 21l-2-1.5L10 21l-2.5-1.5L5 21V3.5a1 1 0 0 1 1-1z"/>'
               '<path d="M8.5 7.5h7M8.5 11h7M8.5 14.5h4"/>',
    "returns": '<path d="M3.5 12a8.5 8.5 0 1 0 2.5-6"/><path d="M3 3.5V8h4.5"/>',
    "stock_entry": '<path d="M21 8.5V17a1 1 0 0 1-.55.9l-7.9 3.95a1 1 0 0 1-.9 0L3.55 17.9A1 1 0 0 1 3 17V8.5"/>'
                   '<path d="M3.3 7.6 12 12l8.7-4.4"/><path d="M12 12v9.5"/><path d="M7.5 5.2 16.5 9.7"/>'
                   '<path d="M3.3 7.6 11.55 3.5a1 1 0 0 1 .9 0l8.25 4.1"/>',
    "inventory": '<path d="M12 2.8 21 7.3l-9 4.5-9-4.5z"/><path d="m3 12 9 4.5 9-4.5"/><path d="m3 16.7 9 4.5 9-4.5"/>',
    "suppliers": '<path d="M2.5 5.5h11v10h-11z"/><path d="M13.5 9h4l3.5 3.5v3h-7.5"/>'
                 '<circle cx="6.5" cy="17.5" r="2"/><circle cx="17" cy="17.5" r="2"/>',
    "reports": '<path d="M3.5 20.5h17"/><rect x="5" y="11" width="3" height="7" rx=".8"/>'
               '<rect x="10.5" y="6" width="3" height="12" rx=".8"/><rect x="16" y="13.5" width="3" height="4.5" rx=".8"/>',
    "settings": '<path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0"/>'
                '<circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/>',
    "users": '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0"/>'
             '<path d="M16 4.6a3.5 3.5 0 0 1 0 6.8M18 14.3a6.5 6.5 0 0 1 3.5 5.7"/>',
    "logout": '<path d="M9.5 21H5a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h4.5"/><path d="M15.5 16.5 20 12l-4.5-4.5"/><path d="M20 12H9"/>',
    "search": '<circle cx="11" cy="11" r="6.5"/><path d="m20.5 20.5-4.9-4.9"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "minus": '<path d="M5 12h14"/>',
    "trash": '<path d="M4 6.5h16"/><path d="M9.5 6.5V4.5a1 1 0 0 1 1-1h3a1 1 0 0 1 1 1v2"/>'
             '<path d="M6.5 6.5 7.4 20a1 1 0 0 0 1 .9h7.2a1 1 0 0 0 1-.9l.9-13.5"/>',
    "edit": '<path d="M15.5 4.5 19.5 8.5 8.5 19.5H4.5v-4z"/><path d="m13.5 6.5 4 4"/>',
    "refresh": '<path d="M20.5 12a8.5 8.5 0 0 1-14.8 5.7"/><path d="M3.5 12A8.5 8.5 0 0 1 18.3 6.3"/>'
               '<path d="M18.5 2.5v4h-4"/><path d="M5.5 21.5v-4h4"/>',
    "download": '<path d="M12 3.5v12"/><path d="m7 10.5 5 5 5-5"/><path d="M4 20.5h16"/>',
    "check": '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
    "x": '<path d="M6 6l12 12M18 6 6 18"/>',
    "alert": '<path d="M12 3.5 21.5 20H2.5z"/><path d="M12 10v4.5"/><path d="M12 17.5v.01"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v5.5"/><path d="M12 7.6v.01"/>',
    "printer": '<path d="M7 8.5V3.5h10v5"/><rect x="3.5" y="8.5" width="17" height="8" rx="1.5"/>'
               '<path d="M7 13.5h10v7H7z"/>',
    "calendar": '<rect x="3.5" y="5" width="17" height="15.5" rx="1.5"/><path d="M3.5 10h17M8 3v4M16 3v4"/>',
    "lock": '<rect x="4.5" y="10.5" width="15" height="10" rx="1.5"/><path d="M8 10.5V7.5a4 4 0 0 1 8 0v3"/>',
    "box": '<path d="M3.5 7.5 12 3l8.5 4.5v9L12 21l-8.5-4.5z"/><path d="M3.5 7.5 12 12l8.5-4.5M12 12v9"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.5 2"/>',
    "rupee": '<path d="M6.5 4h11M6.5 8.5h11M9 4c5.5 0 5.5 9-1 9h-1.5l8 7"/>',
    "chevron_down": '<path d="m6 9 6 6 6-6"/>',
    "chevron_up": '<path d="m6 15 6-6 6 6"/>',
    "chevron_right": '<path d="m9 6 6 6-6 6"/>',
    "keyboard": '<rect x="2.5" y="6" width="19" height="12" rx="1.5"/>'
                '<path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M7.5 14h9"/>',
    "shield": '<path d="M12 2.8 19.5 6v5.5c0 4.6-3.2 8.4-7.5 9.7-4.3-1.3-7.5-5.1-7.5-9.7V6z"/><path d="m8.8 12 2.2 2.2 4.2-4.4"/>',
    "backup": '<path d="M7 18.5a4.5 4.5 0 0 1-.6-9 6 6 0 0 1 11.6 1.3 3.9 3.9 0 0 1-.5 7.7"/>'
              '<path d="M12 12v8.5M9 15l3-3 3 3"/>',
    "folder": '<path d="M3.5 6.5a1 1 0 0 1 1-1h4.8l2 2.2h8.2a1 1 0 0 1 1 1V18.5a1 1 0 0 1-1 1h-15a1 1 0 0 1-1-1z"/>',
    "file": '<path d="M6 2.5h8l4.5 4.5v14a.5.5 0 0 1-.5.5H6a.5.5 0 0 1-.5-.5V3a.5.5 0 0 1 .5-.5z"/>'
            '<path d="M14 2.5V7h4.5M8.5 12.5h7M8.5 16.5h7"/>',
    "camera": '<path d="M3.5 8a1 1 0 0 1 1-1h3l1.5-2.5h6L16.5 7h3a1 1 0 0 1 1 1v10.5a1 1 0 0 1-1 1h-15a1 1 0 0 1-1-1z"/>'
              '<circle cx="12" cy="13" r="3.5"/>',
    "gift": '<rect x="3.5" y="8" width="17" height="4" rx=".8"/><path d="M5 12v8.5h14V12M12 8v12.5"/>'
            '<path d="M12 8C10.5 4 6.5 4.5 7.5 7c.4 1 4.5 1 4.5 1s4.1 0 4.5-1c1-2.5-3-3-4.5 1z"/>',
    "bell": '<path d="M6 16.5V11a6 6 0 0 1 12 0v5.5l1.5 2h-15z"/><path d="M10 20.5a2 2 0 0 0 4 0"/>',
    "doctor": '<path d="M6 3.5v5a4 4 0 0 0 8 0v-5"/><path d="M10 12.5v2.5a4.5 4.5 0 0 0 9 0v-2"/><circle cx="19" cy="11" r="1.8"/>',
    "globe": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3.2 3 14.8 0 18M12 3c-3 3.2-3 14.8 0 18"/>',
    "search_doc": '<path d="M6 2.5h8l4.5 4.5v6"/><path d="M5.5 3v18h7"/><circle cx="16.5" cy="17" r="3"/><path d="m21 21.5-2.3-2.3"/>',
    "hourglass": '<path d="M6.5 3h11M6.5 21h11M7.5 3c0 5 9 6 9 9s-9 4-9 9M16.5 3c0 5-9 6-9 9s9 4 9 9"/>',
}


def svg_markup(name: str, color: str, stroke_width: float = 1.8) -> str:
    inner = _PATHS.get(name, _PATHS["box"])
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        f'stroke="{color}" stroke-width="{stroke_width}" stroke-linecap="round" '
        f'stroke-linejoin="round">{inner}</svg>'
    )


@lru_cache(maxsize=512)
def pixmap(name: str, color: str = "#475569", size: int = 18, stroke_width: float = 1.8) -> QPixmap:
    renderer = QSvgRenderer(QByteArray(svg_markup(name, color, stroke_width).encode("utf-8")))
    # Render at 2x so icons stay crisp on 125%/150% Windows scaling.
    scale = 2
    pm = QPixmap(size * scale, size * scale)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.Antialiasing)
    renderer.render(painter, QRectF(0, 0, size * scale, size * scale))
    painter.end()
    pm.setDevicePixelRatio(scale)
    return pm


def icon(name: str, color: str = "#475569", size: int = 18, active_color: str = None) -> QIcon:
    """QIcon for `name`. If active_color is given, it's used for the
    checked/selected state (e.g. sidebar nav item)."""
    ic = QIcon()
    ic.addPixmap(pixmap(name, color, size), QIcon.Normal, QIcon.Off)
    if active_color:
        ic.addPixmap(pixmap(name, active_color, size), QIcon.Normal, QIcon.On)
        ic.addPixmap(pixmap(name, active_color, size), QIcon.Active, QIcon.On)
    ic.addPixmap(pixmap(name, "#94A3B8", size), QIcon.Disabled, QIcon.Off)
    return ic


def write_svg_file(path, name: str, color: str, stroke_width: float = 2.2):
    """Used to (re)generate the small static arrow images the global
    stylesheet references for combo boxes, spin boxes and date pickers."""
    path.write_text(svg_markup(name, color, stroke_width), encoding="utf-8")
