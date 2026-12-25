"""Lead claims shared by bot copies running different IndiaMART accounts on one PC.

Before buying, a copy claims the lead by creating a file named after it. Creating
a file that must not exist yet is atomic, so when two copies try at the same moment
exactly one wins; the other skips the lead. A second file, named after the lead's
title and city, stops both accounts buying the same buyer under a new lead id
(the same check as Store.similar_attempted, but across accounts).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
from datetime import date, datetime, timedelta
from pathlib import Path

log = logging.getLogger("bot.claims")

KEEP_DAYS = 7


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name)


class Claims:
    def __init__(self, folder: Path, account: str):
        self.root = Path(folder)
        self.account = account

    def _day(self) -> Path:
        return self.root / date.today().strftime("%Y%m%d")

    def _files(self, lead) -> list[Path]:
        day = self._day()
        files = [day / f"id_{_safe(lead.lead_id)}.json"]
        title = (lead.title or "").strip().lower()
        city = (lead.city or "").strip().lower()
        if title and city:
            key = hashlib.sha1(f"{title}|{city}".encode()).hexdigest()[:16]
            files.append(day / f"tc_{key}.json")
        return files

    def _owner(self, path: Path) -> str:
        try:
            return json.loads(path.read_text(encoding="utf-8")).get("account", "?")
        except (OSError, ValueError):
            return "?"  # being written right now by the other copy

    def _create(self, path: Path, lead) -> bool:
        """True if this call created the file (the claim is ours)."""
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return False
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"account": self.account, "lead_id": lead.lead_id, "title": lead.title,
                       "city": lead.city, "at": datetime.now().isoformat(timespec="seconds")}, f)
        return True

    def claim(self, lead) -> tuple[bool, str]:
        """(True, "") if this account may buy the lead, else (False, other account's name)."""
        self._day().mkdir(parents=True, exist_ok=True)
        made: list[Path] = []
        for path in self._files(lead):
            if self._create(path, lead):
                made.append(path)
                continue
            owner = self._owner(path)
            if owner == self.account:
                continue  # our own claim from an earlier try
            for p in made:  # give back what this call took
                p.unlink(missing_ok=True)
            return False, owner
        return True, ""

    def release(self, lead) -> None:
        """Drop our claim so the other account may try this lead."""
        for path in self._files(lead):
            if path.exists() and self._owner(path) == self.account:
                path.unlink(missing_ok=True)

    def done(self, lead, status: str) -> None:
        """Note the buy result in our claim (for people reading the folder)."""
        path = self._files(lead)[0]
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("account") == self.account:
                data["status"] = status
                path.write_text(json.dumps(data), encoding="utf-8")
        except (OSError, ValueError):
            pass

    def clean_old(self, keep_days: int = KEEP_DAYS) -> None:
        if not self.root.exists():
            return
        oldest = (date.today() - timedelta(days=keep_days)).strftime("%Y%m%d")
        for d in self.root.iterdir():
            if d.is_dir() and d.name.isdigit() and d.name < oldest:
                shutil.rmtree(d, ignore_errors=True)
