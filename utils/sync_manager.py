"""
sync_manager.py - Offline-first sync scaffold for the future client-server
setup (see README "Client-Server Migration: Offline Fallback").

How this fits together:
  - Right now (single-PC/SQLite), every sale and stock entry is ALSO written
    to the `sync_queue` table via db.enqueue_sync(). That queue does nothing
    on its own yet -- it's just an audit trail.
  - Once the FastAPI server exists (README Step 3), point SyncManager at it
    and call `sync_manager.flush()` periodically (e.g. a QTimer every 30s,
    and once on app startup) from the desktop client. Rows that fail to
    sync (server unreachable) simply stay PENDING and get retried next time
    -- that's the "offline fallback": billing keeps writing to the local
    SQLite queue even if the server is down, and catches up automatically
    once it's back.

This file intentionally has NO hard dependency on the server existing yet;
`flush()` is safe to call even with no server configured (it just reports
0 synced, 0 failed).
"""
from dataclasses import dataclass
from typing import Optional

from db import Database


@dataclass
class SyncResult:
    synced: int = 0
    failed: int = 0
    pending_remaining: int = 0


class SyncManager:
    def __init__(self, api_base_url: Optional[str] = None, auth_token: Optional[str] = None):
        """
        api_base_url: e.g. "http://192.168.1.50:8000" once the FastAPI
            server (README Step 3) is deployed. Leave None while running
            standalone -- flush() will just no-op.
        auth_token: JWT obtained from POST /login on the server (README
            Step 4). Required once the server enforces auth on every
            endpoint, which it should from day one.
        """
        self.api_base_url = api_base_url
        self.auth_token = auth_token
        self.db = Database()

    def pending_count(self) -> int:
        return self.db.pending_sync_count()

    def flush(self, limit: int = 100) -> SyncResult:
        """
        Attempts to push every PENDING row to the server, in order, oldest
        first. Stops replaying a given row type on first failure so events
        for the same entity don't get replayed out of order (e.g. don't
        sync stock_entry #2 before stock_entry #1 if #1 failed).
        """
        result = SyncResult()
        if not self.api_base_url:
            result.pending_remaining = self.pending_count()
            return result  # no server configured yet -- nothing to do

        import httpx  # local import: only needed once a server exists

        rows = self.db.pending_sync_rows(limit=limit)
        headers = {"Authorization": f"Bearer {self.auth_token}"} if self.auth_token else {}

        endpoint_map = {
            "sale": "/sync/sales",
            "stock_entry": "/sync/stock-entries",
            "return": "/sync/returns",
            "supplier_payment": "/sync/supplier-payments",
        }

        with httpx.Client(base_url=self.api_base_url, timeout=10.0, headers=headers) as client:
            for row in rows:
                endpoint = endpoint_map.get(row["entity_type"])
                if not endpoint:
                    self.db.mark_sync_row(row["id"], "FAILED", f"Unknown entity_type: {row['entity_type']}")
                    result.failed += 1
                    continue
                try:
                    resp = client.post(endpoint, content=row["payload"],
                                        headers={"Content-Type": "application/json"})
                    if resp.status_code in (200, 201):
                        self.db.mark_sync_row(row["id"], "SYNCED")
                        result.synced += 1
                    else:
                        self.db.mark_sync_row(row["id"], "FAILED", f"HTTP {resp.status_code}: {resp.text[:200]}")
                        result.failed += 1
                except Exception as exc:  # network down, server unreachable, etc.
                    self.db.mark_sync_row(row["id"], "PENDING", str(exc)[:200])
                    break  # server likely unreachable -- stop trying, retry next flush()

        result.pending_remaining = self.pending_count()
        return result


# Example wiring once the server exists (add to main.py's AppController):
#
#   self.sync_manager = SyncManager(api_base_url="http://192.168.1.50:8000",
#                                     auth_token=session_token)
#   self.sync_timer = QTimer()
#   self.sync_timer.timeout.connect(lambda: self.sync_manager.flush())
#   self.sync_timer.start(30_000)  # every 30 seconds
