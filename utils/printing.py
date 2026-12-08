"""Direct printing of invoice PDFs to a Windows/OS printer (no PDF viewer needed).

Uses Qt's own PDF renderer (QtPdf) and print system (QtPrintSupport), so it
works the same in the packaged app. Falls back to opening the PDF in the
default viewer if printing isn't possible.
"""
from pathlib import Path


def printer_names():
    try:
        from PySide6.QtPrintSupport import QPrinterInfo
        return list(QPrinterInfo.availablePrinterNames())
    except Exception:
        return []


def default_printer_name():
    try:
        from PySide6.QtPrintSupport import QPrinterInfo
        return QPrinterInfo.defaultPrinterName()
    except Exception:
        return ""


def print_pdf(path, printer_name="", parent=None, ask=False):
    """Prints every page of the PDF. Returns (ok, message).

    ask=True shows the system print dialog first (choose printer, copies)."""
    from PySide6.QtCore import QRectF, QSize, Qt
    from PySide6.QtGui import QPainter
    from PySide6.QtPdf import QPdfDocument
    from PySide6.QtPrintSupport import QPrintDialog, QPrinter, QPrinterInfo

    path = Path(path)
    if not path.exists():
        return False, "The invoice PDF wasn't found."
    doc = QPdfDocument(None)
    err = doc.load(str(path))
    if doc.pageCount() <= 0:
        return False, f"The invoice PDF couldn't be read ({err})."

    printer = QPrinter(QPrinter.HighResolution)
    if printer_name:
        if printer_name not in QPrinterInfo.availablePrinterNames():
            return False, f"Printer “{printer_name}” isn't available. Choose another in Settings → Printing."
        printer.setPrinterName(printer_name)
    elif not QPrinterInfo.availablePrinterNames():
        return False, "No printer is installed on this PC."
    printer.setDocName(path.stem)
    printer.setFullPage(True)
    if ask:
        dlg = QPrintDialog(printer, parent)
        if dlg.exec() != QPrintDialog.Accepted:
            return False, "Printing cancelled."

    painter = QPainter()
    if not painter.begin(printer):
        return False, "The printer couldn't be started. Check it's switched on and has paper."
    try:
        for i in range(doc.pageCount()):
            if i:
                printer.newPage()
            target = QRectF(painter.viewport())
            pts = doc.pagePointSize(i)
            if pts.width() <= 0:
                continue
            scale = min(target.width() / pts.width(), target.height() / pts.height())
            w, h = int(pts.width() * scale), int(pts.height() * scale)
            img = doc.render(i, QSize(w, h))
            # thermal rolls: print at the top; A4: centre horizontally
            x = target.x() + (target.width() - w) / 2
            painter.drawImage(QRectF(x, target.y(), w, h), img)
    finally:
        painter.end()
        doc.close()
    return True, f"Sent to {printer.printerName() or 'the printer'}."


def open_pdf(path):
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
