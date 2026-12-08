# Building and checking PharmAssist on Windows

There are two ways to get `PharmAssist.exe` and the installer. Both finish with
the same built-in **self-test**, which runs inside the packaged program and
checks that it really works: database, purchases, the NLEM list, icons,
all 15 screens, a complete sale with its invoice PDF, the 2.1 features (reprint with UPI QR, accountant
workbook, QtPdf for direct printing, Tamil, recovery code), and backup/restore. The
self-test always uses a throwaway folder and never touches real pharmacy data.

## Option A — automatic (recommended): GitHub Actions

1. Put the `medbill_pro` folder in a GitHub repository (it is the repository root:
   `.github/workflows/` sits inside it).
2. Open **Actions → Build Windows app → Run workflow** (it also runs on every
   pull request and on tags like `v2.1.0`).
3. A green run means all of the following passed on a real Windows machine:
   - the unit tests;
   - the self-test from source;
   - the self-test inside the packaged `.exe`, once headless and once with the normal Windows display.
4. Download the **PharmAssist-windows** artifact:
   - `PharmAssist-Setup-<version>.exe`: the installer to give to pharmacies.
   - `PharmAssist-portable-windows.zip`: runs without installing, e.g. from a USB drive.
   - `selftest-*.json`: the self-test reports.

## Option B — by hand on a Windows 10/11 PC

```bat
py -3.11 -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python main.py --self-test
pyinstaller --noconfirm build.spec
rem (run it from the medbill_pro folder; the spec stops with a message if it can't find the screens)
dist\PharmAssist\PharmAssist.exe --self-test --report selftest.json
type selftest.json
rem Optional installer (needs Inno Setup 6 from jrsoftware.org):
iscc /DAppVersion=2.1.0 installer\PharmAssist.iss
```

`selftest.json` must show `"ok": true`.

## Checking an installed copy at a pharmacy

Start menu → **PharmAssist → Check PharmAssist installation**. It writes
`PharmAssist-selftest.json` to the desktop; send it to support if `"ok"` is false.

## Things the automated build cannot check (do these in the pilot)

- [ ] Display scaling at 100%, 125% and 150% (Settings → Display → Scale): text sharp, nothing cut off
- [ ] A USB barcode scanner: scan a strip in Billing, the item is added straight away
- [ ] An 80 mm thermal printer with Settings → Invoice format = Thermal: Ctrl+P after a sale prints correctly
- [ ] Antivirus/SmartScreen: an unsigned installer shows a warning; plan code-signing before wide release
- [ ] Upgrade over MedBill Pro 2.0: data in `%APPDATA%\MedBillPro` is copied to `%APPDATA%\PharmAssist` on first start and opens normally; the admin is shown a recovery code once
- [ ] Taskbar: the PharmAssist icon shows on the taskbar, in Alt+Tab and on the desktop shortcut (pin it, restart, check it's still the right icon)
- [ ] Direct printing: Settings → Printing → choose the counter printer → Print a test page; then save a bill with auto-print on
- [ ] Tamil / Hindi: Settings → Language, sign out and in; menus and billing are readable (Windows uses the Nirmala UI font for these scripts)
- [ ] Double-click the shortcut twice quickly: a second copy says PharmAssist is already open

## What a new installation contains

Nothing but the program. There's no medicine list, stock, customers or bills; the
database is created empty on first start (only the `admin` / `admin123` login,
which must be changed at first sign-in). Each PC keeps its own data.

## Where data lives

`%APPDATA%\PharmAssist\medbill.db`, backups in `%APPDATA%\PharmAssist\backups`.
Uninstalling never deletes these. To protect against losing the PC, use
**Backup & restore → Save backup file** to a USB drive regularly; to move to a
new PC, install there and use **Restore from a backup file**. Set `PHARMASSIST_DATA_DIR` to keep data elsewhere
(e.g. a portable install on a USB drive); invoices then go to its `invoices`
subfolder instead of `Documents\PharmAssist Invoices`.
