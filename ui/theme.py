"""
theme.py - PharmAssist design system.

Single source of truth for color, spacing, type and the global stylesheet.
Widgets reference these constants (Colors.PRIMARY, ...) and set a few
dynamic properties instead of writing their own one-off stylesheets:

    button.setProperty("variant", "primary")   # primary | secondary | danger | ghost | success
    frame.setProperty("card", True)             # white raised panel
    label.setProperty("role", "h1")             # h1 | h2 | h3 | muted | caption | overline | money

Palette rationale:
  - Teal primary reads as clinical/trustworthy and matches the logo.
  - Amber / red / green / purple are reserved ONLY for status meaning
    (low stock, expiry, danger, success, recalled) -- never decorative.
  - Slate-tinted off-white canvas so white cards read as raised without
    drop shadows (QGraphicsDropShadowEffect blurs text on fractional
    Windows scaling and slows table scrolling, so the rework drops them).

Rework notes (what changed vs. the previous theme and why):
  - The old global `QWidget { background-color: ... }` painted a grey box
    behind every label placed on a white card, which is why individual
    screens had dozens of `background: transparent` patches. Backgrounds
    are now set only on windows, pages and cards.
  - Every QPushButton used to be solid teal, so "Delete", "Refresh" and
    "Save" all looked equally important. Buttons default to a neutral
    secondary style; only the one main action per screen is primary.
  - Spin box / combo box arrows are explicit images, so they always render
    (styled subcontrols with no arrow image can vanish under Fusion).
"""
from pathlib import Path

ASSETS_UI = (Path(__file__).resolve().parent.parent / "assets" / "ui").as_posix()


class Colors:
    # Brand
    PRIMARY = "#0F766E"          # Teal 700 -- primary actions, brand
    PRIMARY_HOVER = "#0D9488"    # Teal 600
    PRIMARY_DARK = "#115E59"     # Teal 800 -- pressed
    PRIMARY_LIGHT = "#14B8A6"    # Teal 500
    PRIMARY_TINT = "#CCFBF1"     # Teal 100
    PRIMARY_TINT_SOFT = "#F0FDFA"  # Teal 50

    # Sidebar
    SIDEBAR_BG = "#0F172A"       # Slate 900
    SIDEBAR_BG_HOVER = "#1E293B" # Slate 800
    SIDEBAR_ACTIVE = "#134E4A"
    SIDEBAR_ACCENT = "#2DD4BF"   # Teal 400
    SIDEBAR_TEXT = "#CBD5E1"     # Slate 300
    SIDEBAR_TEXT_ACTIVE = "#FFFFFF"
    SIDEBAR_TEXT_MUTED = "#64748B"
    SIDEBAR_SECTION = "#475569"

    # Surfaces
    BACKGROUND = "#F4F6F9"
    SURFACE = "#FFFFFF"
    SURFACE_ALT = "#F8FAFC"
    SURFACE_SUNKEN = "#F1F5F9"
    BORDER = "#E2E8F0"
    BORDER_STRONG = "#CBD5E1"

    # Text
    TEXT_PRIMARY = "#0F172A"
    TEXT_SECONDARY = "#475569"
    TEXT_MUTED = "#64748B"
    TEXT_FAINT = "#94A3B8"
    TEXT_ON_PRIMARY = "#FFFFFF"

    # Status (meaning-only)
    SUCCESS = "#15803D"
    SUCCESS_TINT = "#DCFCE7"
    WARNING = "#B45309"
    WARNING_TINT = "#FEF3C7"
    DANGER = "#DC2626"
    DANGER_DARK = "#B91C1C"
    DANGER_TINT = "#FEE2E2"
    INFO = "#0369A1"
    INFO_TINT = "#E0F2FE"
    RECALLED = "#7E22CE"
    RECALLED_TINT = "#F3E8FF"
    NEUTRAL = "#475569"
    NEUTRAL_TINT = "#E2E8F0"
    NEUTRAL_DISABLED = "#CBD5E1"


# status key -> (text color, background tint); used by badges & table pills
STATUS_STYLES = {
    "success": (Colors.SUCCESS, Colors.SUCCESS_TINT),
    "warning": (Colors.WARNING, Colors.WARNING_TINT),
    "danger": (Colors.DANGER_DARK, Colors.DANGER_TINT),
    "info": (Colors.INFO, Colors.INFO_TINT),
    "recalled": (Colors.RECALLED, Colors.RECALLED_TINT),
    "neutral": (Colors.NEUTRAL, Colors.NEUTRAL_TINT),
    "primary": (Colors.PRIMARY_DARK, Colors.PRIMARY_TINT),
}


class Spacing:
    XS = 4
    SM = 8
    MD = 12
    LG = 16
    XL = 24
    XXL = 32
    PAGE = 24


class Radius:
    SM = 6
    MD = 8
    LG = 12
    PILL = 999


FONT_FAMILY = '"Segoe UI", "Inter", -apple-system, "Helvetica Neue", Arial, sans-serif'


def global_stylesheet() -> str:
    c = Colors
    ui = ASSETS_UI
    return f"""
        /* ---------- Base ---------- */
        QWidget {{
            color: {c.TEXT_PRIMARY};
            font-family: {FONT_FAMILY};
            font-size: 13px;
        }}
        QMainWindow, QDialog, QMessageBox {{ background-color: {c.BACKGROUND}; }}
        QWidget#Page, QWidget#PageBody, QScrollArea#PageScroll, QWidget#PageScrollBody,
        QStackedWidget#MainStack {{
            background-color: {c.BACKGROUND};
        }}
        QLabel {{ background: transparent; }}
        QToolTip {{
            background-color: {c.TEXT_PRIMARY}; color: white; border: none;
            padding: 6px 8px; border-radius: {Radius.SM}px;
        }}

        /* ---------- Typography ---------- */
        QLabel[role="h1"] {{ font-size: 22px; font-weight: 700; color: {c.TEXT_PRIMARY}; }}
        QLabel[role="h2"] {{ font-size: 16px; font-weight: 700; color: {c.TEXT_PRIMARY}; }}
        QLabel[role="h3"] {{ font-size: 13.5px; font-weight: 700; color: {c.TEXT_PRIMARY}; }}
        QLabel[role="muted"] {{ color: {c.TEXT_SECONDARY}; }}
        QLabel[role="caption"] {{ font-size: 11.5px; color: {c.TEXT_MUTED}; }}
        QLabel[role="overline"] {{
            font-size: 10.5px; font-weight: 700; color: {c.TEXT_MUTED}; letter-spacing: 0.6px;
        }}
        QLabel[role="field"] {{ font-size: 12px; font-weight: 600; color: {c.TEXT_SECONDARY}; }}
        QLabel[role="kpi"] {{ font-size: 24px; font-weight: 700; color: {c.TEXT_PRIMARY}; }}
        QLabel[role="total"] {{ font-size: 28px; font-weight: 800; color: {c.PRIMARY_DARK}; }}
        QLabel[role="error"] {{ font-size: 11.5px; color: {c.DANGER}; }}

        /* ---------- Cards ---------- */
        QFrame[card="true"] {{
            background-color: {c.SURFACE};
            border: 1px solid {c.BORDER};
            border-radius: {Radius.LG}px;
        }}
        QFrame[card="true"] QLabel {{ border: none; }}
        QFrame[tone="primary"] {{ background-color: {c.PRIMARY_TINT_SOFT}; border: 1px solid #99F6E4; border-radius: {Radius.MD}px; }}
        QFrame[tone="info"] {{ background-color: {c.INFO_TINT}; border: 1px solid #BAE6FD; border-radius: {Radius.MD}px; }}
        QFrame[tone="warning"] {{ background-color: #FFFBEB; border: 1px solid #FDE68A; border-radius: {Radius.MD}px; }}
        QFrame[tone="danger"] {{ background-color: #FEF2F2; border: 1px solid #FECACA; border-radius: {Radius.MD}px; }}
        QFrame[tone="neutral"] {{ background-color: {c.SURFACE_SUNKEN}; border: 1px solid {c.BORDER}; border-radius: {Radius.MD}px; }}
        QFrame[divider="true"] {{ background-color: {c.BORDER}; border: none; max-height: 1px; min-height: 1px; }}

        /* ---------- Inputs ---------- */
        QLineEdit, QTextEdit, QPlainTextEdit {{
            background-color: {c.SURFACE};
            border: 1px solid {c.BORDER_STRONG};
            border-radius: {Radius.MD}px;
            padding: 7px 10px;
            min-height: 20px;
            selection-background-color: {c.PRIMARY_TINT};
            selection-color: {c.TEXT_PRIMARY};
        }}
        QLineEdit:hover, QTextEdit:hover {{ border-color: {c.TEXT_FAINT}; }}
        QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus {{ border: 2px solid {c.PRIMARY}; padding: 6px 9px; }}
        QLineEdit:read-only {{ background-color: {c.SURFACE_SUNKEN}; color: {c.TEXT_SECONDARY}; }}
        QLineEdit:disabled {{ background-color: {c.SURFACE_SUNKEN}; color: {c.TEXT_FAINT}; }}
        QLineEdit[invalid="true"] {{ border: 2px solid {c.DANGER}; padding: 6px 9px; }}
        QLineEdit[search="true"] {{ padding-left: 34px; }}
        QLineEdit[search="true"]:focus {{ padding-left: 33px; }}
        QLineEdit[size="large"] {{ font-size: 15px; min-height: 26px; }}

        QComboBox, QDateEdit, QSpinBox, QDoubleSpinBox {{
            background-color: {c.SURFACE};
            border: 1px solid {c.BORDER_STRONG};
            border-radius: {Radius.MD}px;
            padding: 6px 28px 6px 10px;
            min-height: 22px;
            selection-background-color: {c.PRIMARY_TINT};
            selection-color: {c.TEXT_PRIMARY};
        }}
        QComboBox:hover, QDateEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover {{ border-color: {c.TEXT_FAINT}; }}
        QComboBox:focus, QDateEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border: 2px solid {c.PRIMARY}; padding: 5px 27px 5px 9px; }}
        QComboBox:disabled, QDateEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
            background-color: {c.SURFACE_SUNKEN}; color: {c.TEXT_FAINT};
        }}
        QSpinBox[invalid="true"], QDoubleSpinBox[invalid="true"], QDateEdit[invalid="true"] {{ border: 2px solid {c.DANGER}; }}

        QComboBox::drop-down, QDateEdit::drop-down {{
            subcontrol-origin: padding; subcontrol-position: center right;
            width: 26px; border: none;
        }}
        QComboBox::down-arrow, QDateEdit::down-arrow {{
            image: url({ui}/chevron_down.svg); width: 12px; height: 12px;
        }}
        QComboBox::down-arrow:disabled, QDateEdit::down-arrow:disabled {{ image: url({ui}/chevron_down_disabled.svg); }}
        QComboBox QAbstractItemView {{
            background: {c.SURFACE}; border: 1px solid {c.BORDER}; border-radius: {Radius.MD}px;
            padding: 4px; outline: none;
            selection-background-color: {c.PRIMARY_TINT_SOFT}; selection-color: {c.TEXT_PRIMARY};
        }}

        QSpinBox::up-button, QDoubleSpinBox::up-button {{
            subcontrol-origin: border; subcontrol-position: top right;
            width: 22px; border: none; border-left: 1px solid {c.BORDER}; border-top-right-radius: {Radius.MD}px;
            background: transparent;
        }}
        QSpinBox::down-button, QDoubleSpinBox::down-button {{
            subcontrol-origin: border; subcontrol-position: bottom right;
            width: 22px; border: none; border-left: 1px solid {c.BORDER}; border-bottom-right-radius: {Radius.MD}px;
            background: transparent;
        }}
        QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
        QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{ background: {c.SURFACE_SUNKEN}; }}
        QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url({ui}/chevron_up.svg); width: 10px; height: 10px; }}
        QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url({ui}/chevron_down.svg); width: 10px; height: 10px; }}
        QSpinBox::up-arrow:disabled, QDoubleSpinBox::up-arrow:disabled {{ image: url({ui}/chevron_up_disabled.svg); }}
        QSpinBox::down-arrow:disabled, QDoubleSpinBox::down-arrow:disabled {{ image: url({ui}/chevron_down_disabled.svg); }}

        QCheckBox {{ spacing: 8px; background: transparent; }}
        QCheckBox::indicator {{
            width: 18px; height: 18px; border-radius: 5px;
            border: 1px solid {c.BORDER_STRONG}; background: {c.SURFACE};
        }}
        QCheckBox::indicator:hover {{ border-color: {c.PRIMARY}; }}
        QCheckBox::indicator:checked {{
            background: {c.PRIMARY}; border-color: {c.PRIMARY}; image: url({ui}/check_white.svg);
        }}

        QCalendarWidget QWidget {{ alternate-background-color: {c.SURFACE_ALT}; }}
        QCalendarWidget QToolButton {{ color: {c.TEXT_PRIMARY}; background: transparent; font-weight: 600; padding: 4px 8px; }}
        QCalendarWidget QWidget#qt_calendar_navigationbar {{ background: {c.SURFACE_SUNKEN}; }}

        /* ---------- Buttons ---------- */
        QPushButton {{
            background-color: {c.SURFACE};
            color: {c.TEXT_PRIMARY};
            border: 1px solid {c.BORDER_STRONG};
            border-radius: {Radius.MD}px;
            padding: 7px 14px;
            font-weight: 600;
            min-height: 20px;
        }}
        QPushButton:hover {{ background-color: {c.SURFACE_SUNKEN}; border-color: {c.TEXT_FAINT}; }}
        QPushButton:pressed {{ background-color: {c.BORDER}; }}
        QPushButton:focus {{ border: 2px solid {c.PRIMARY_LIGHT}; padding: 6px 13px; }}
        QPushButton:disabled {{ background-color: {c.SURFACE_SUNKEN}; color: {c.TEXT_FAINT}; border-color: {c.BORDER}; }}

        QPushButton[variant="primary"] {{ background-color: {c.PRIMARY}; color: white; border: 1px solid {c.PRIMARY}; }}
        QPushButton[variant="primary"]:hover {{ background-color: {c.PRIMARY_HOVER}; border-color: {c.PRIMARY_HOVER}; }}
        QPushButton[variant="primary"]:pressed {{ background-color: {c.PRIMARY_DARK}; }}
        QPushButton[variant="primary"]:focus {{ border: 2px solid {c.PRIMARY_DARK}; }}
        QPushButton[variant="primary"]:disabled {{ background-color: {c.NEUTRAL_DISABLED}; border-color: {c.NEUTRAL_DISABLED}; color: white; }}

        QPushButton[variant="success"] {{ background-color: #16A34A; color: white; border: 1px solid #16A34A; }}
        QPushButton[variant="success"]:hover {{ background-color: #15803D; border-color: #15803D; }}
        QPushButton[variant="success"]:disabled {{ background-color: {c.NEUTRAL_DISABLED}; border-color: {c.NEUTRAL_DISABLED}; color: white; }}

        QPushButton[variant="danger"] {{ background-color: {c.SURFACE}; color: {c.DANGER_DARK}; border: 1px solid #FCA5A5; }}
        QPushButton[variant="danger"]:hover {{ background-color: {c.DANGER_TINT}; border-color: {c.DANGER}; }}
        QPushButton[variant="danger"]:disabled {{ background-color: {c.SURFACE_SUNKEN}; color: {c.TEXT_FAINT}; border-color: {c.BORDER}; }}
        QPushButton[variant="danger-solid"]:disabled {{ background-color: {c.NEUTRAL_DISABLED}; border-color: {c.NEUTRAL_DISABLED}; color: white; }}
        QPushButton[variant="ghost"]:disabled {{ background-color: transparent; color: {c.TEXT_FAINT}; }}
        QPushButton[variant="danger-solid"] {{ background-color: {c.DANGER}; color: white; border: 1px solid {c.DANGER}; }}
        QPushButton[variant="danger-solid"]:hover {{ background-color: {c.DANGER_DARK}; }}

        QPushButton[variant="ghost"] {{ background-color: transparent; border: 1px solid transparent; color: {c.TEXT_SECONDARY}; }}
        QPushButton[variant="ghost"]:hover {{ background-color: {c.SURFACE_SUNKEN}; color: {c.TEXT_PRIMARY}; }}

        QPushButton[size="large"] {{ padding: 11px 18px; font-size: 14px; border-radius: 10px; }}
        QPushButton[size="small"] {{ padding: 4px 10px; font-size: 12px; min-height: 16px; }}

        /* Segmented control (payment method, filters) */
        QPushButton[segment="true"] {{
            background: {c.SURFACE}; color: {c.TEXT_SECONDARY}; border: 1px solid {c.BORDER_STRONG};
            border-radius: {Radius.MD}px; padding: 7px 10px; font-weight: 600;
        }}
        QPushButton[segment="true"]:hover {{ background: {c.SURFACE_SUNKEN}; }}
        QPushButton[segment="true"]:checked {{
            background: {c.PRIMARY_TINT_SOFT}; color: {c.PRIMARY_DARK}; border: 2px solid {c.PRIMARY}; padding: 6px 9px;
        }}

        /* ---------- Tables ---------- */
        QTableView, QTableWidget {{
            background-color: {c.SURFACE};
            alternate-background-color: {c.SURFACE_ALT};
            border: 1px solid {c.BORDER};
            border-radius: {Radius.LG}px;
            gridline-color: transparent;
            selection-background-color: {c.PRIMARY_TINT_SOFT};
            selection-color: {c.TEXT_PRIMARY};
            outline: none;
        }}
        QTableView::item, QTableWidget::item {{ padding: 4px 8px; border-bottom: 1px solid #EEF2F6; }}
        QTableView::item:selected, QTableWidget::item:selected {{
            background-color: {c.PRIMARY_TINT_SOFT}; color: {c.TEXT_PRIMARY};
        }}
        QHeaderView {{ background: transparent; border: none; }}
        QHeaderView::section {{
            background-color: {c.SURFACE_ALT};
            color: {c.TEXT_MUTED};
            padding: 8px 8px;
            border: none;
            border-bottom: 1px solid {c.BORDER};
            font-size: 11.5px;
            font-weight: 700;
        }}
        QHeaderView::section:first {{ border-top-left-radius: {Radius.LG}px; }}
        QTableCornerButton::section {{ background: {c.SURFACE_ALT}; border: none; }}

        /* ---------- Lists ---------- */
        QListWidget {{
            background-color: {c.SURFACE};
            border: 1px solid {c.BORDER};
            border-radius: {Radius.MD}px;
            outline: none;
        }}
        QListWidget::item {{ padding: 8px 10px; border-bottom: 1px solid #EEF2F6; }}
        QListWidget::item:hover {{ background-color: {c.SURFACE_ALT}; }}
        QListWidget::item:selected {{ background-color: {c.PRIMARY_TINT_SOFT}; color: {c.TEXT_PRIMARY}; }}
        QListWidget[flat="true"] {{ border: none; background: transparent; }}

        /* ---------- Tabs ---------- */
        QTabWidget::pane {{ border: none; background: transparent; top: 0px; }}
        QTabWidget::tab-bar {{ left: 0px; }}
        QTabBar {{ background: transparent; }}
        QTabBar::tab {{
            background: transparent; color: {c.TEXT_MUTED};
            padding: 9px 14px; margin-right: 4px; font-weight: 600;
            border: none; border-bottom: 2px solid transparent;
        }}
        QTabBar::tab:selected {{ color: {c.PRIMARY_DARK}; border-bottom: 2px solid {c.PRIMARY}; }}
        QTabBar::tab:hover:!selected {{ color: {c.TEXT_PRIMARY}; border-bottom: 2px solid {c.BORDER_STRONG}; }}

        /* ---------- Scrollbars ---------- */
        QScrollArea {{ border: none; background: transparent; }}
        QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
        QScrollBar::handle:vertical {{ background: {c.BORDER_STRONG}; border-radius: 3px; min-height: 28px; }}
        QScrollBar::handle:vertical:hover {{ background: {c.TEXT_FAINT}; }}
        QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
        QScrollBar::handle:horizontal {{ background: {c.BORDER_STRONG}; border-radius: 3px; min-width: 28px; }}
        QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
        QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

        /* ---------- Sidebar ---------- */
        QFrame#Sidebar {{ background-color: {c.SIDEBAR_BG}; border: none; }}
        QFrame#Sidebar QLabel {{ color: {c.SIDEBAR_TEXT}; }}
        QLabel#SidebarSection {{
            color: {c.SIDEBAR_SECTION}; font-size: 10.5px; font-weight: 700; letter-spacing: 0.8px;
            padding: 10px 22px 4px 22px;
        }}
        QPushButton#NavButton {{
            text-align: left; padding: 7px 12px 7px 14px; margin: 1px 12px;
            color: {c.SIDEBAR_TEXT}; background: transparent; border: none; border-radius: {Radius.MD}px;
            font-size: 13px; font-weight: 500;
        }}
        QPushButton#NavButton:hover {{ background-color: {c.SIDEBAR_BG_HOVER}; color: white; }}
        QPushButton#NavButton:checked {{ background-color: {c.SIDEBAR_ACTIVE}; color: white; font-weight: 700; }}
        QPushButton#NavButton:focus {{ border: none; padding: 7px 12px 7px 14px; }}
        QFrame#UserCard {{ background-color: {c.SIDEBAR_BG_HOVER}; border-radius: 10px; }}
        QPushButton#LogoutButton {{
            background: transparent; color: #FCA5A5; border: 1px solid #7F1D1D; border-radius: {Radius.MD}px;
            padding: 8px; margin: 0px 16px; font-weight: 600;
        }}
        QPushButton#LogoutButton:hover {{ background: #7F1D1D; color: white; }}

        /* ---------- Top bar & status bar ---------- */
        QFrame#TopBar {{ background: {c.SURFACE}; border: none; border-bottom: 1px solid {c.BORDER}; }}
        QStatusBar {{ background: {c.SURFACE}; border-top: 1px solid {c.BORDER}; color: {c.TEXT_MUTED}; font-size: 11.5px; }}
        QStatusBar::item {{ border: none; }}
        QStatusBar QLabel {{ color: {c.TEXT_MUTED}; font-size: 11.5px; padding: 0 6px; }}

        /* ---------- Toast ---------- */
        QFrame#Toast {{ background: {c.TEXT_PRIMARY}; border-radius: 10px; }}
        QFrame#Toast QLabel {{ color: white; }}
        QFrame#Toast[tone="success"] {{ background: #14532D; }}
        QFrame#Toast[tone="error"] {{ background: #7F1D1D; }}
        QFrame#Toast[tone="warning"] {{ background: #78350F; }}

        QMessageBox QLabel {{ font-size: 13px; }}
        QMessageBox QPushButton {{ min-width: 80px; }}
    """
