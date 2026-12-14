"""
components.py - Shared UI building blocks for every PharmAssist screen.

The previous screens each hand-rolled their own headings, label/field rows,
table setup and colour styles, which is why spacing, fonts and behaviour
differed from page to page (some tables editable, some not; some sortable,
none with an empty state). Everything here gives one consistent look and
one consistent behaviour:

  Page / PageHeader   standard page frame: title, subtitle, action buttons
  Card                white panel with optional header row
  Field / FormGrid    label-above-input form fields laid out in a grid
  make_table          read-only, row-selecting, sortable table with an
                      empty-state message and status "pill" rendering
  toast               non-blocking confirmation (instead of an OK popup
                      after every save)
  confirm             yes/no dialog with a clearly labelled action button
  fmt_money           Indian-format currency (₹1,23,456.00)
"""
from PySide6.QtCore import Qt, QTimer, Signal, QRect, QSize, QPoint, QEvent
from PySide6.QtGui import QColor, QPainter, QFont, QFontMetrics, QAction, QKeySequence
from PySide6.QtWidgets import (
    QWidget, QFrame, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QStyledItemDelegate,
    QStyle, QLineEdit, QMessageBox, QScrollArea, QSizePolicy, QButtonGroup, QGraphicsOpacityEffect,
    QApplication,
)

from ui.theme import Colors, STATUS_STYLES, Spacing
from ui import icons

STATUS_ROLE = Qt.UserRole + 41   # table item data: status key for pill rendering
SORT_ROLE = Qt.UserRole + 42     # table item data: raw value used for sorting


# ---------------------------------------------------------------- formatting
_currency_cache = {"symbol": "₹"}


def set_currency_symbol(symbol):
    _currency_cache["symbol"] = symbol or "₹"


def currency_symbol():
    return _currency_cache["symbol"]


def _indian_group(int_part: str) -> str:
    if len(int_part) <= 3:
        return int_part
    head, tail = int_part[:-3], int_part[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups) + "," + tail


def fmt_number(value, decimals=2) -> str:
    value = float(value or 0)
    sign = "-" if value < 0 else ""
    text = f"{abs(value):.{decimals}f}"
    if decimals:
        int_part, frac = text.split(".")
        return f"{sign}{_indian_group(int_part)}.{frac}"
    return f"{sign}{_indian_group(text)}"


def fmt_money(value, decimals=2) -> str:
    return f"{currency_symbol()}{fmt_number(value, decimals)}"


def fmt_date(iso_text) -> str:
    """'2026-12-08' or '2026-12-08 10:15:00' -> '08 Dec 2026'."""
    if not iso_text:
        return "-"
    from datetime import datetime
    text = str(iso_text)
    for fmt, size in (("%Y-%m-%d %H:%M:%S", 19), ("%Y-%m-%d", 10)):
        try:
            return datetime.strptime(text[:size], fmt).strftime("%d %b %Y")
        except ValueError:
            continue
    return text


def fmt_datetime_short(utc_text) -> str:
    """Compact local time for narrow columns: '08 Dec, 11:28 AM'."""
    if not utc_text:
        return "-"
    from datetime import datetime, timezone
    try:
        dt = datetime.strptime(str(utc_text)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        return dt.astimezone().strftime("%d %b, %I:%M %p")
    except ValueError:
        return str(utc_text)


def fmt_datetime_local(utc_text) -> str:
    """SQLite datetime('now') values are UTC; show them in local time."""
    if not utc_text:
        return "-"
    from datetime import datetime, timezone
    try:
        dt = datetime.strptime(str(utc_text)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        return dt.astimezone().strftime("%d %b %Y, %I:%M %p")
    except ValueError:
        return str(utc_text)


# ---------------------------------------------------------------- primitives
def repolish(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def label(text="", role=None, wrap=False, selectable=False):
    lbl = QLabel(text)
    if role:
        lbl.setProperty("role", role)
    if wrap:
        lbl.setWordWrap(True)
    if selectable:
        lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return lbl


def button(text, variant=None, icon_name=None, on_click=None, size=None, tooltip=None, shortcut_hint=None):
    btn = QPushButton(text)
    btn.setCursor(Qt.PointingHandCursor)
    if variant:
        btn.setProperty("variant", variant)
    if size:
        btn.setProperty("size", size)
    if icon_name:
        color = {
            "primary": "#FFFFFF", "success": "#FFFFFF", "danger-solid": "#FFFFFF",
            "danger": Colors.DANGER_DARK,
        }.get(variant, Colors.TEXT_SECONDARY)
        btn.setIcon(icons.icon(icon_name, color, 16))
        btn.setIconSize(QSize(16, 16))
    if on_click:
        btn.clicked.connect(on_click)
    tip = tooltip or ""
    if shortcut_hint:
        tip = f"{tip}  ({shortcut_hint})" if tip else shortcut_hint
    if tip:
        btn.setToolTip(tip)
    return btn


def divider():
    line = QFrame()
    line.setProperty("divider", True)
    return line


def hbox(*widgets, spacing=Spacing.SM, margins=(0, 0, 0, 0), stretch_after=False):
    lay = QHBoxLayout()
    lay.setSpacing(spacing)
    lay.setContentsMargins(*margins)
    for w in widgets:
        if w is None:
            lay.addStretch()
        elif isinstance(w, int):
            lay.addSpacing(w)
        elif hasattr(w, "addWidget") and not isinstance(w, QWidget):
            lay.addLayout(w)
        else:
            lay.addWidget(w)
    if stretch_after:
        lay.addStretch()
    return lay


class Badge(QLabel):
    """Small coloured pill: Badge("Schedule H", "danger")."""

    def __init__(self, text="", tone="neutral"):
        super().__init__(text)
        self.set_tone(tone)

    def set_tone(self, tone):
        fg, bg = STATUS_STYLES.get(tone, STATUS_STYLES["neutral"])
        self.setStyleSheet(
            f"QLabel {{ color: {fg}; background: {bg}; border-radius: 9px; padding: 2px 9px;"
            f" font-size: 11px; font-weight: 700; border: none; }}"
        )

    def set(self, text, tone):
        self.setText(text)
        self.set_tone(tone)
        self.setVisible(bool(text))


class IconLabel(QLabel):
    def __init__(self, icon_name, color=Colors.TEXT_MUTED, size=18):
        super().__init__()
        self.setPixmap(icons.pixmap(icon_name, color, size))
        self.setFixedSize(size + 2, size + 2)
        self.setAlignment(Qt.AlignCenter)


class Card(QFrame):
    """White panel. Card("Title", "subtitle") adds a header row; put
    content in card.body (a QVBoxLayout); header actions via add_action()."""

    def __init__(self, title=None, subtitle=None, icon_name=None, padding=18, spacing=12):
        super().__init__()
        self.setProperty("card", True)
        self._outer = QVBoxLayout(self)
        self._outer.setContentsMargins(padding, padding - 2, padding, padding)
        self._outer.setSpacing(spacing)
        self._header = None
        if title:
            self._header = QHBoxLayout()
            self._header.setSpacing(8)
            if icon_name:
                self._header.addWidget(IconLabel(icon_name, Colors.PRIMARY, 18))
            titles = QVBoxLayout()
            titles.setSpacing(1)
            self.title_label = label(title, "h3")
            titles.addWidget(self.title_label)
            if subtitle:
                self.subtitle_label = label(subtitle, "caption", wrap=True)
                titles.addWidget(self.subtitle_label)
            self._header.addLayout(titles, 1)
            self._outer.addLayout(self._header)
        self.body = QVBoxLayout()
        self.body.setSpacing(spacing)
        self.body.setContentsMargins(0, 0, 0, 0)
        self._outer.addLayout(self.body, 1)

    def add_action(self, widget):
        if self._header is None:
            self._header = QHBoxLayout()
            self._header.addStretch()
            self._outer.insertLayout(0, self._header)
        self._header.addWidget(widget)
        return widget


class Callout(QFrame):
    """Tinted message box: Callout("info", "Title", "Body text")."""

    def __init__(self, tone="info", title=None, text="", icon_name=None):
        super().__init__()
        self.setProperty("tone", tone)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 11, 14, 11)
        lay.setSpacing(10)
        fg = STATUS_STYLES.get(tone, STATUS_STYLES["info"])[0]
        icon_name = icon_name or {"warning": "alert", "danger": "alert", "primary": "info"}.get(tone, "info")
        ic = IconLabel(icon_name, fg, 18)
        self._icon = ic
        self._icon_explicit = icon_name if icon_name != {"warning": "alert", "danger": "alert",
                                                         "primary": "info"}.get(tone, "info") else None
        lay.addWidget(ic, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.title_label = None
        if title:
            self.title_label = QLabel(title)
            self.title_label.setStyleSheet(f"font-weight: 700; color: {fg}; border: none;")
            col.addWidget(self.title_label)
        self.text_label = QLabel(text)
        self.text_label.setWordWrap(True)
        self.text_label.setTextFormat(Qt.RichText)
        self.text_label.setStyleSheet(f"color: {Colors.TEXT_SECONDARY}; border: none;")
        col.addWidget(self.text_label)
        lay.addLayout(col, 1)

    def set_text(self, text):
        self.text_label.setText(text)

    def set_tone(self, tone):
        """Change colour, icon and title colour together (2.2: the backup
        status kept a warning icon after turning green)."""
        self.setProperty("tone", tone)
        fg = STATUS_STYLES.get(tone, STATUS_STYLES["info"])[0]
        name = self._icon_explicit or {"warning": "alert", "danger": "alert", "primary": "check"}.get(tone, "info")
        lay = self.layout()
        new = IconLabel(name, fg, 18)
        lay.replaceWidget(self._icon, new)
        self._icon.deleteLater()
        self._icon = new
        if self.title_label is not None:
            self.title_label.setStyleSheet(f"font-weight: 700; color: {fg}; border: none;")
        self.style().unpolish(self)
        self.style().polish(self)


class PageHeader(QWidget):
    def __init__(self, title, subtitle=None):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.title_label = label(title, "h1")
        col.addWidget(self.title_label)
        self.subtitle_label = label(subtitle or "", "muted", wrap=True)
        self.subtitle_label.setVisible(bool(subtitle))
        col.addWidget(self.subtitle_label)
        lay.addLayout(col, 1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        lay.addLayout(self.actions)

    def add_action(self, widget):
        self.actions.addWidget(widget)
        return widget


class Page(QWidget):
    """Standard page: header + body with consistent padding.
    scroll=True wraps the body in a scroll area (forms); tables usually
    want scroll=False so the table itself scrolls and fills the page."""

    def __init__(self, title, subtitle=None, scroll=False):
        super().__init__()
        self.setObjectName("Page")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.header = PageHeader(title, subtitle)

        content = QWidget()
        content.setObjectName("PageBody")
        self.body = QVBoxLayout(content)
        self.body.setContentsMargins(Spacing.PAGE, Spacing.PAGE - 4, Spacing.PAGE, Spacing.PAGE)
        self.body.setSpacing(Spacing.LG)
        self.body.addWidget(self.header)

        if scroll:
            area = QScrollArea()
            area.setObjectName("PageScroll")
            area.setWidgetResizable(True)
            area.setFrameShape(QFrame.NoFrame)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            content.setObjectName("PageScrollBody")
            area.setWidget(content)
            outer.addWidget(area)
        else:
            outer.addWidget(content)

    def add_action(self, widget):
        return self.header.add_action(widget)


# ---------------------------------------------------------------- forms
class Field(QWidget):
    """Label above input, optional hint/error text below."""

    def __init__(self, label_text, widget, hint=None, required=False):
        super().__init__()
        self.widget = widget
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(5)
        text = label_text + (" <span style='color:#DC2626'>*</span>" if required else "")
        self.label = label(text, "field")
        self.label.setTextFormat(Qt.RichText)
        lay.addWidget(self.label)
        lay.addWidget(widget)
        self.hint = label(hint or "", "caption", wrap=True)
        self.hint.setVisible(bool(hint))
        lay.addWidget(self.hint)
        self._hint_text = hint or ""

    def set_error(self, message):
        self.widget.setProperty("invalid", bool(message))
        repolish(self.widget)
        if message:
            self.hint.setText(message)
            self.hint.setProperty("role", "error")
            self.hint.setVisible(True)
        else:
            self.hint.setText(self._hint_text)
            self.hint.setProperty("role", "caption")
            self.hint.setVisible(bool(self._hint_text))
        repolish(self.hint)


class FormGrid(QGridLayout):
    """Lays Field widgets out in N columns: grid.add(field, span=1)."""

    def __init__(self, columns=2, h_spacing=16, v_spacing=12):
        super().__init__()
        self.columns = columns
        self.setHorizontalSpacing(h_spacing)
        self.setVerticalSpacing(v_spacing)
        self._row = 0
        self._col = 0
        for c in range(columns):
            self.setColumnStretch(c, 1)

    def add(self, widget, span=1):
        if self._col + span > self.columns:
            self._row += 1
            self._col = 0
        self.addWidget(widget, self._row, self._col, 1, span, Qt.AlignTop)
        self._col += span
        if self._col >= self.columns:
            self._row += 1
            self._col = 0
        return widget

    def new_row(self):
        if self._col:
            self._row += 1
            self._col = 0


class SearchBox(QLineEdit):
    """QLineEdit with a leading magnifier icon and Esc-to-clear."""

    def __init__(self, placeholder="Search", large=False):
        super().__init__()
        self.setPlaceholderText(placeholder)
        self.setClearButtonEnabled(True)
        self.addAction(icons.icon("search", Colors.TEXT_FAINT, 16), QLineEdit.LeadingPosition)
        if large:
            self.setProperty("size", "large")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and self.text():
            self.clear()
            event.accept()
            return
        super().keyPressEvent(event)


class SegmentedControl(QWidget):
    changed = Signal(str)

    def __init__(self, options, current=None):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons = {}
        for opt in options:
            b = QPushButton(opt)
            b.setCheckable(True)
            b.setProperty("segment", True)
            b.setCursor(Qt.PointingHandCursor)
            self.group.addButton(b)
            lay.addWidget(b)
            self.buttons[opt] = b
            b.clicked.connect(lambda _=False, o=opt: self.changed.emit(o))
        self.set_value(current or options[0])

    def value(self):
        b = self.group.checkedButton()
        return b.text() if b else None

    def set_value(self, value):
        if value in self.buttons:
            self.buttons[value].setChecked(True)


# ---------------------------------------------------------------- tables
class PillDelegate(QStyledItemDelegate):
    """Draws cells that carry a STATUS_ROLE value as a rounded status pill."""

    def paint(self, painter, option, index):
        status = index.data(STATUS_ROLE)
        if not status:
            return super().paint(painter, option, index)
        # Background (selection/alternate) first, without the text.
        opt = option
        self.initStyleOption(opt, index)
        text = opt.text
        opt.text = ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)
        if not text:
            return
        fg, bg = STATUS_STYLES.get(status, STATUS_STYLES["neutral"])
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        font = QFont(option.font)
        font.setPointSizeF(max(7.5, font.pointSizeF() * 0.88))
        font.setBold(True)
        painter.setFont(font)
        fm = QFontMetrics(font)
        w = fm.horizontalAdvance(text) + 18
        h = fm.height() + 6
        r = option.rect
        x = r.x() + 8
        y = r.y() + (r.height() - h) // 2
        pill = QRect(x, y, min(w, r.width() - 12), h)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(pill, h / 2, h / 2)
        painter.setPen(QColor(fg))
        painter.drawText(pill, Qt.AlignCenter, fm.elidedText(text, Qt.ElideRight, pill.width() - 8))
        painter.restore()


class SortItem(QTableWidgetItem):
    """Sorts by SORT_ROLE when present (numbers, ISO dates) instead of text."""

    def __lt__(self, other):
        a, b = self.data(SORT_ROLE), other.data(SORT_ROLE)
        if a is not None and b is not None:
            try:
                return a < b
            except TypeError:
                pass
        # Never call super().__lt__ here: PySide routes it straight back to
        # this override, recursing until the stack overflows (crash).
        return (self.text() or "").casefold() < (other.text() or "").casefold()


class DataTable(QTableWidget):
    """Read-only table with consistent behaviour across the app:
    row selection, alternating rows, sorting, double-click/Enter signal,
    and a centred empty-state message when there are no rows."""

    activated_row = Signal(int)

    def __init__(self, headers, stretch_col=0, sortable=True, row_height=38, empty_text="Nothing to show yet.",
                 min_stretch=200):
        super().__init__(0, len(headers))
        self.setHorizontalHeaderLabels(headers)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setFocusPolicy(Qt.StrongFocus)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(row_height)
        self.verticalHeader().setMinimumSectionSize(row_height)
        hh = self.horizontalHeader()
        hh.setHighlightSections(False)
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        hh.setMinimumSectionSize(60)
        hh.setSectionResizeMode(QHeaderView.Interactive)
        hh.setStretchLastSection(False)
        self._stretch_col = stretch_col
        self._min_stretch = min_stretch
        self._stretching = False
        if stretch_col is not None:
            hh.setSectionResizeMode(stretch_col, QHeaderView.Stretch)
            self._stretching = True
        self.setSortingEnabled(sortable)
        self._sortable = sortable
        self.setItemDelegate(PillDelegate(self))
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.cellDoubleClicked.connect(lambda r, _c: self.activated_row.emit(r))

        self._empty = QLabel(empty_text, self.viewport())
        self._empty.setAlignment(Qt.AlignCenter)
        self._empty.setWordWrap(True)
        self._empty.setStyleSheet(f"color: {Colors.TEXT_MUTED}; font-size: 13px; background: transparent;")
        self._empty.hide()

    def set_empty_text(self, text):
        self._empty.setText(text)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_stretch()
        self._place_empty()

    def _fit_stretch(self):
        """A Stretch column happily shrinks to a few pixels when the window
        is narrow (the Medicine column became "Dol..."). Below its minimum,
        fix it at the minimum and let the table scroll sideways instead."""
        col = self._stretch_col
        if col is None:
            return
        hh = self.horizontalHeader()
        others = sum(hh.sectionSize(c) for c in range(self.columnCount()) if c != col and not hh.isSectionHidden(c))
        available = self.viewport().width() - others
        if available < self._min_stretch:
            if self._stretching:
                hh.setSectionResizeMode(col, QHeaderView.Interactive)
                self._stretching = False
            hh.resizeSection(col, self._min_stretch)
        elif not self._stretching:
            hh.setSectionResizeMode(col, QHeaderView.Stretch)
            self._stretching = True

    def _place_empty(self):
        vp = self.viewport().rect()
        self._empty.setGeometry(vp.adjusted(24, 12, -24, -12))

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and self.currentRow() >= 0:
            self.activated_row.emit(self.currentRow())
            event.accept()
            return
        super().keyPressEvent(event)

    def set_rows(self, rows, keys=None, aligns=None, statuses=None, sort_values=None, colors=None):
        """
        rows:        list of lists of display strings
        keys:        optional list (one per row) stored on column 0 (Qt.UserRole)
        aligns:      {col: Qt.Alignment} e.g. right-align money columns
        statuses:    list of {col: status_key} per row -> pill rendering
        sort_values: list of {col: raw value} per row for numeric/date sort
        colors:      list of {col: hex} per row for text colour
        """
        self.setSortingEnabled(False)
        self.clearContents()
        self.setRowCount(len(rows))
        aligns = aligns or {}
        for r, values in enumerate(rows):
            for c, val in enumerate(values):
                item = SortItem("" if val is None else str(val))
                align = aligns.get(c, Qt.AlignLeft)
                item.setTextAlignment(align | Qt.AlignVCenter)
                if statuses and statuses[r] and c in statuses[r]:
                    item.setData(STATUS_ROLE, statuses[r][c])
                if sort_values and sort_values[r] and c in sort_values[r]:
                    item.setData(SORT_ROLE, sort_values[r][c])
                if colors and colors[r] and c in colors[r]:
                    item.setForeground(QColor(colors[r][c]))
                self.setItem(r, c, item)
            if keys is not None:
                self.item(r, 0).setData(Qt.UserRole, keys[r])
        self.setSortingEnabled(self._sortable)
        self._empty.setVisible(len(rows) == 0)
        self._place_empty()

    def selected_key(self):
        row = self.currentRow()
        if row < 0 or not self.selectionModel().hasSelection():
            return None
        item = self.item(row, 0)
        return item.data(Qt.UserRole) if item else None

    def key_at(self, row):
        item = self.item(row, 0)
        return item.data(Qt.UserRole) if item else None

    def fit_columns(self, widths):
        """widths: {col: px} initial widths for non-stretch columns."""
        for col, w in widths.items():
            if col != self._stretch_col:
                self.setColumnWidth(col, w)
        self._fit_stretch()


RIGHT = Qt.AlignRight
CENTER = Qt.AlignHCenter


# ---------------------------------------------------------------- feedback
class _Toast(QFrame):
    def __init__(self, parent, message, tone):
        super().__init__(parent)
        self.setObjectName("Toast")
        self.setProperty("tone", tone)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 16, 10)
        lay.setSpacing(10)
        icon_name = {"success": "check", "error": "alert", "warning": "alert"}.get(tone, "info")
        lay.addWidget(IconLabel(icon_name, "#FFFFFF", 16))
        text = QLabel(message)
        text.setWordWrap(True)
        width = text.fontMetrics().horizontalAdvance(message) + 12
        text.setMinimumWidth(min(width, 420))
        text.setMaximumWidth(420)
        text.setStyleSheet("font-weight: 600; color: white;")
        lay.addWidget(text)
        self.adjustSize()


def toast(widget, message, tone="success", msec=3200):
    """Brief non-blocking confirmation in the bottom-right corner of the
    window. Replaces the "Saved -> OK" popup that used to interrupt the
    user after every routine save."""
    window = widget.window() if widget else None
    if window is None:
        return
    old = getattr(window, "_active_toast", None)
    if old is not None:
        try:
            old.deleteLater()
        except RuntimeError:
            pass
    t = _Toast(window, message, tone)
    margin = 20
    t.move(window.width() - t.width() - margin, window.height() - t.height() - margin - 26)
    t.show()
    t.raise_()
    window._active_toast = t

    def _close():
        try:
            t.deleteLater()
        except RuntimeError:
            pass
        if getattr(window, "_active_toast", None) is t:
            window._active_toast = None

    QTimer.singleShot(msec, _close)
    return t


def confirm(parent, title, text, ok_text="Confirm", danger=False, informative=None):
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setIcon(QMessageBox.Warning if danger else QMessageBox.Question)
    box.setText(text)
    if informative:
        box.setInformativeText(informative)
    ok = box.addButton(ok_text, QMessageBox.AcceptRole)
    cancel = box.addButton("Cancel", QMessageBox.RejectRole)
    ok.setProperty("variant", "danger-solid" if danger else "primary")
    box.setDefaultButton(cancel if danger else ok)
    box.exec()
    return box.clickedButton() is ok


def show_error(parent, title, text):
    QMessageBox.warning(parent, title, text)


class StatCard(QFrame):
    """KPI tile. Clickable when on_click is given (navigates to detail)."""

    def __init__(self, title, icon_name, tone="primary", on_click=None, hint=None):
        super().__init__()
        self.setProperty("card", True)
        self._on_click = on_click
        if on_click:
            self.setCursor(Qt.PointingHandCursor)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(8)
        fg, bg = STATUS_STYLES.get(tone, STATUS_STYLES["primary"])
        chip = QLabel()
        chip.setFixedSize(30, 30)
        chip.setAlignment(Qt.AlignCenter)
        chip.setPixmap(icons.pixmap(icon_name, fg, 16))
        chip.setStyleSheet(f"background: {bg}; border-radius: 8px; border: none;")
        top.addWidget(chip)
        t = label(title, "overline")
        t.setText(title.upper())
        top.addWidget(t, 1)
        if on_click:
            top.addWidget(IconLabel("chevron_right", Colors.TEXT_FAINT, 14))
        lay.addLayout(top)
        self.value_label = label("—", "kpi")
        lay.addWidget(self.value_label)
        self.hint_label = label(hint or "", "caption")
        lay.addWidget(self.hint_label)

    def set_value(self, value, hint=None):
        self.value_label.setText(str(value))
        if hint is not None:
            self.hint_label.setText(hint)

    def mouseReleaseEvent(self, event):
        if self._on_click and event.button() == Qt.LeftButton:
            self._on_click()
        super().mouseReleaseEvent(event)


def kbd(text):
    """Inline keyboard-shortcut chip for labels/hints."""
    return (f"<span style='background:{Colors.SURFACE_SUNKEN}; border:1px solid {Colors.BORDER_STRONG};"
            f" border-radius:4px; padding:1px 5px; font-size:11px; color:{Colors.TEXT_SECONDARY};'>{text}</span>")
