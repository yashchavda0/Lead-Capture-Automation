"""Local SQLite record: which leads were seen, why they were accepted or
rejected, and which ones were bought. Used for dedupe and the daily cap."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS seen_leads (
    lead_id TEXT PRIMARY KEY,
    first_seen TEXT NOT NULL,
    title TEXT,
    text TEXT
);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id TEXT NOT NULL,
    at TEXT NOT NULL,
    match INTEGER NOT NULL,
    score REAL,
    reasons TEXT,
    title TEXT
);
CREATE TABLE IF NOT EXISTS captured_leads (
    lead_id TEXT PRIMARY KEY,
    at TEXT NOT NULL,
    title TEXT,
    status TEXT NOT NULL,      -- captured | dry_run | failed | sold_out | no_credit
    detail TEXT,
    text TEXT,
    city TEXT
);
"""


class Store:
    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        # WAL: fast commits, and the settings app can read while the bot writes.
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)
        # Columns added after the first version: add them to older databases.
        for table, col in (("captured_leads", "city"), ("seen_leads", "lead_json"),
                           ("decisions", "tier"), ("captured_leads", "tier")):
            cols = {r[1] for r in self.db.execute(f"PRAGMA table_info({table})")}
            if col not in cols:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")
        self.db.commit()

    @staticmethod
    def _now() -> str:
        return datetime.now().isoformat(timespec="seconds")

    def is_seen(self, lead_id: str) -> bool:
        return self.db.execute("SELECT 1 FROM seen_leads WHERE lead_id=?", (lead_id,)).fetchone() is not None

    def mark_seen(self, lead) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO seen_leads (lead_id, first_seen, title, text, lead_json) VALUES (?,?,?,?,?)",
            (lead.lead_id, self._now(), lead.title, lead.text,
             json.dumps(asdict(lead), ensure_ascii=False)),
        )
        self.db.commit()

    def leads_seen_since(self, since: str) -> list[dict]:
        """Saved lead fields (for --recheck), oldest first."""
        rows = self.db.execute(
            "SELECT first_seen, lead_json FROM seen_leads WHERE first_seen >= ? AND lead_json IS NOT NULL "
            "ORDER BY first_seen", (since,),
        ).fetchall()
        return [{"first_seen": at, **json.loads(js)} for at, js in rows]

    def save_batch(self, items) -> None:
        """Seen leads and their decisions from one check, in one commit: [(lead, decision), ...]."""
        now = self._now()
        for lead, decision in items:
            self.db.execute(
                "INSERT OR IGNORE INTO seen_leads (lead_id, first_seen, title, text, lead_json) VALUES (?,?,?,?,?)",
                (lead.lead_id, now, lead.title, lead.text, json.dumps(asdict(lead), ensure_ascii=False)))
            self.db.execute(
                "INSERT INTO decisions (lead_id, at, match, score, reasons, title, tier) VALUES (?,?,?,?,?,?,?)",
                (lead.lead_id, now, int(decision.match), decision.score,
                 json.dumps(decision.reasons, ensure_ascii=False), lead.title,
                 getattr(decision, "tier", "") or ("match" if decision.match else "reject")))
        self.db.commit()

    def record_decision(self, lead, decision) -> None:
        self.db.execute(
            "INSERT INTO decisions (lead_id, at, match, score, reasons, title, tier) VALUES (?,?,?,?,?,?,?)",
            (lead.lead_id, self._now(), int(decision.match), decision.score,
             json.dumps(decision.reasons, ensure_ascii=False), lead.title,
             getattr(decision, "tier", "") or ("match" if decision.match else "reject")),
        )
        self.db.commit()

    # Rows that only say why a lead was NOT bought; they do not block a later buy.
    NOT_ATTEMPTS = ("skipped_cap",)
    # Rows where a credit may really have been spent.
    REAL_BUYS = ("captured", "failed", "sold_out", "no_credit")

    def already_attempted(self, lead_id: str) -> bool:
        marks = ",".join("?" * len(self.NOT_ATTEMPTS))
        return self.db.execute(
            f"SELECT 1 FROM captured_leads WHERE lead_id=? AND status NOT IN ({marks})",
            (lead_id, *self.NOT_ATTEMPTS),
        ).fetchone() is not None

    def seen_title_today(self, lead) -> bool:
        """A lead with this title was already read today under another id (e.g. while it was
        still buyable, before its card turned "Sold Out")."""
        today = datetime.now().date().isoformat()
        return self.db.execute(
            "SELECT 1 FROM seen_leads WHERE title=? AND first_seen >= ? AND lead_id != ?",
            (lead.title, today, lead.lead_id),
        ).fetchone() is not None

    def similar_attempted(self, lead, hours: int = 24) -> bool:
        """Same title + city already tried recently (second guard against double buying)."""
        since = (datetime.now() - timedelta(hours=hours)).isoformat(timespec="seconds")
        marks = ",".join("?" * len(self.REAL_BUYS))
        return self.db.execute(
            f"SELECT 1 FROM captured_leads WHERE title=? AND city=? AND at >= ? AND lead_id != ? "
            f"AND status IN ({marks})",
            (lead.title, lead.city, since, lead.lead_id, *self.REAL_BUYS),
        ).fetchone() is not None

    def record_capture(self, lead, status: str, detail: str = "", tier: str = "") -> None:
        """tier: why it was bought - match, flex, or backup (slow day)."""
        self.db.execute(
            "INSERT OR REPLACE INTO captured_leads (lead_id, at, title, status, detail, text, city, tier) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (lead.lead_id, self._now(), lead.title, status, detail, lead.text, lead.city, tier),
        )
        self.db.commit()

    def captures_today(self) -> int:
        # 'failed' counts too: an unclear result may still have used a credit,
        # so the daily cap stays safe.
        today = datetime.now().date().isoformat()
        return self.db.execute(
            "SELECT COUNT(*) FROM captured_leads WHERE status IN ('captured','failed') AND at >= ?",
            (today,),
        ).fetchone()[0]

    def held_leads_today(self) -> set[str]:
        """Ids of today's BACKUP leads (held for a slow day) not yet tried."""
        today = datetime.now().date().isoformat()
        rows = self.db.execute(
            "SELECT d.lead_id FROM decisions d WHERE d.tier = 'backup' AND d.at >= ? "
            "AND d.at = (SELECT MAX(at) FROM decisions WHERE lead_id = d.lead_id) "
            "AND d.lead_id NOT IN (SELECT lead_id FROM captured_leads)", (today,)).fetchall()
        return {r[0] for r in rows}

    def last_capture_at(self, include_dry_run: bool = False) -> datetime | None:
        """Time of the latest buy today (captured or failed; also would-buys in test mode)."""
        today = datetime.now().date().isoformat()
        statuses = ("captured", "failed", "dry_run") if include_dry_run else ("captured", "failed")
        marks = ",".join("?" * len(statuses))
        row = self.db.execute(
            f"SELECT MAX(at) FROM captured_leads WHERE status IN ({marks}) AND at >= ?",
            (*statuses, today)).fetchone()
        return datetime.fromisoformat(row[0]) if row and row[0] else None
