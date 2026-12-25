"""Open alerts shared between the bot and the settings app.

Every beep is also written to alerts.json in the logs folder, so the settings
app can show what the beep was for. The user dismisses an alert in the app,
which removes it from the file. The full story stays in the bot's log file.
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime
from pathlib import Path

FILE_NAME = "alerts.json"


def load(path: Path) -> list[dict]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return [a for a in data if isinstance(a, dict) and a.get("id")]
    except (OSError, ValueError, TypeError):
        return []


def _save(path: Path, alerts: list[dict]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(alerts, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def add(path: Path, kind: str, msg: str) -> None:
    """Record an alert. The same message again only updates its time and count."""
    alerts = load(path)
    now = datetime.now().isoformat(timespec="seconds")
    for a in alerts:
        if a.get("kind") == kind and a.get("msg") == msg:
            a["last"] = now
            a["count"] = int(a.get("count", 1)) + 1
            break
    else:
        alerts.append({"id": uuid.uuid4().hex[:12], "kind": kind, "msg": msg,
                       "first": now, "last": now, "count": 1})
    _save(path, alerts)


def remove(path: Path, ids=None, kinds=None) -> None:
    """Drop alerts by id or by kind. With neither, drop all."""
    alerts = load(path)
    keep = [a for a in alerts
            if not ((ids is None and kinds is None)
                    or (ids is not None and a["id"] in ids)
                    or (kinds is not None and a.get("kind") in kinds))]
    if len(keep) != len(alerts):
        _save(path, keep)
