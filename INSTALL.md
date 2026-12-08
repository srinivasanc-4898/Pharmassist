# Installing PharmAssist on a Fresh System

Two separate guides below: a new **Windows laptop** (the desktop app, fully
working today), and a new **phone** (honest status: not yet functional —
see why, and what unlocks it).

---

## A. New Windows laptop

You have two options depending on whether this laptop needs to *build* the
app or just *run* it.

### Option 1 — This laptop will just RUN the app (most staff computers)

Use this when you've already built `PharmAssist.exe` on one machine (see
Option 2) and just want to install it on additional shop computers — no
Python or developer tools needed at all.

1. Copy the entire `dist\PharmAssist` folder (not just the `.exe` — it needs
   the DLLs sitting next to it) onto a USB drive or shared network folder.
2. Paste the whole folder onto the new laptop, e.g. `C:\PharmAssist`.
3. Double-click `PharmAssist.exe` inside that folder.
4. First launch creates the database automatically at
   `%APPDATA%\PharmAssist\medbill.db` — no setup step needed.
5. Log in with `admin` / `admin123`, then immediately go to **Settings**
   (once built — see roadmap Step 1) or update the database directly to
   set a real password and store details.
6. Optional: right-click `PharmAssist.exe` → **Create shortcut** → drag the
   shortcut to the Desktop, so staff don't need to navigate into the folder.

That's it — nothing else to install on this laptop.

### Option 2 — This laptop will BUILD the app from source

Use this the first time, or whenever you've changed the code and need a
new `.exe`.

1. **Install Python 3.11 or newer**: download from python.org, run the
   installer, and make sure you tick **"Add Python to PATH"** on the first
   screen — this is the most common setup mistake.
2. **Get the code**: extract the `medbill_pro` folder from the zip onto the
   laptop, e.g. `C:\Dev\medbill_pro`.
3. **Open Command Prompt** in that folder (type `cmd` in the folder's
   address bar in File Explorer, or right-click → "Open in Terminal").
4. **Create a virtual environment and install dependencies**:
   ```powershell
   python -m venv venv
   venv\Scripts\activate
   pip install -r requirements.txt
   ```
5. **(Optional) seed demo data to try it out**:
   ```powershell
   python sample_data.py
   ```
6. **Run it directly** (no exe needed for this):
   ```powershell
   python main.py
   ```
   If this opens the login window and you can log in, everything's working.
7. **Build the standalone `.exe`**:
   ```powershell
   pyinstaller build.spec
   ```
   Output lands in `dist\PharmAssist\PharmAssist.exe`. This folder is what
   you copy to other laptops per Option 1 above — those laptops need
   nothing installed, not even Python.
8. **(Optional) run the test suite** before trusting a change you made:
   ```powershell
   pip install -r requirements-dev.txt
   pytest
   ```

**Common first-run snags:**
- *"python is not recognized"* → Python wasn't added to PATH during
  install; rerun the Python installer and tick that box, or reinstall.
- *App window doesn't appear / crashes instantly* → run `python main.py`
  from Command Prompt (not by double-clicking) so you can see the error
  text instead of a silently closing window.
- *PyInstaller build works but the exe won't start on another laptop* →
  you copied only the `.exe`, not the whole `dist\PharmAssist` folder next
  to it (the DLLs are required).

---

## B. New phone (Android)

**Honest current status: there is nothing to install on a phone yet.**
Here's exactly why, so it's clear this isn't an oversight:

PharmAssist today is a single-PC desktop app with its own local SQLite
database — there is no server for a phone to talk to, and the desktop UI
toolkit (PySide6) doesn't run on Android at all. A phone app only becomes
meaningful once the **Client-Server Migration** (see `README.md`) is
built: a FastAPI server on a PC in your shop, which both the desktop app
and a phone can then connect to over WiFi.

**Once that's done**, phone installation will look like this:

### B1. Mobile web app (works immediately, no app store)
1. Make sure your phone is connected to the same WiFi as the shop server
   PC.
2. Open your phone's browser and go to `http://<server-ip>:8000` (e.g.
   `http://192.168.1.50:8000` — the exact address depends on the server
   PC's local IP, set in README "Client-Server Migration" Step 1).
3. Log in with your PharmAssist username/password.
4. Optional: in the browser menu, choose **"Add to Home Screen"** — this
   gives you an app-like icon without installing a real `.apk`.

### B2. Native `.apk` (real home-screen app, via Capacitor)
Once the mobile web app above exists and works, wrapping it as an
installable `.apk` (see README "Client-Server Migration" Step 12) is a
one-time build step done on a development machine, producing a single
`.apk` file. Installing that file on a phone:
1. Transfer the `.apk` file to the phone (USB cable, email attachment, or
   a cloud drive).
2. On the phone, open **Settings → Security** (or **Apps → Special
   access**, varies by Android version) and enable **"Install unknown
   apps"** for whichever app you used to open the file (Files, Chrome,
   Gmail, etc.) — this is required because the app isn't from the Play
   Store.
3. Open the `.apk` file from wherever you saved it; tap **Install**.
4. Open the app, log in — it behaves like any other app icon, but still
   needs shop WiFi to reach the server (see the "offline fallback"
   discussion in the README for what happens if that connection drops).

**What this can't do**: work with zero connectivity to your shop server —
it's a client, not a standalone app with its own data. A fully offline
phone app (own local database, no dependency on the shop PC) is possible
but is a separate, larger rebuild — not a natural next step given the
architecture you've already chosen.

---

## Quick reference

| Situation | What to do |
|---|---|
| New shop PC, just needs to run the app | Copy `dist\PharmAssist` folder, run the `.exe` |
| New dev machine, building from source | Python 3.11+ → venv → `pip install -r requirements.txt` → `pyinstaller build.spec` |
| New phone, today | Nothing to install yet — desktop-only until the server exists |
| New phone, after server is built | Browser → `http://<server-ip>:8000` (instant), or install the `.apk` (one-time build) |
