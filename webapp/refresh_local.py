"""Profile refresh on this computer, while the dashboard is open.

Settings and history live in ~/.job-apply-mcp/refresh.json. A scheduler
thread checks once a minute whether a slot (around 10:00 / 15:00 / 19:00
India time, random minute) is due for each enabled portal, and queues the
refresh. Each slot is tried once, whatever the outcome.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
from datetime import datetime
from typing import Any

from config import APP_DIR, ensure_dirs
from refresh.profile_refresh import run_local
from refresh.schedule import DEFAULT_JITTER, DEFAULT_SLOTS, IST, day_plan, due_slot, parse_slots

SETTINGS_PATH = APP_DIR / "refresh.json"
REFRESH_PLATFORMS = ("naukri", "linkedin")
_lock = threading.Lock()


def load_settings() -> dict[str, Any]:
    ensure_dirs()
    data: dict[str, Any] = {}
    if SETTINGS_PATH.exists():
        try:
            data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            data = {}
    data.setdefault("enabled", False)
    data.setdefault("platforms", list(REFRESH_PLATFORMS))
    data.setdefault("slots", DEFAULT_SLOTS)
    data.setdefault("jitter", DEFAULT_JITTER)
    data.setdefault("done", {})
    data.setdefault("history", [])
    if not data.get("seed"):
        data["seed"] = secrets.token_hex(16)
        save_settings(data)
    return data


def save_settings(data: dict[str, Any]) -> None:
    ensure_dirs()
    today = datetime.now(IST).strftime("%Y-%m-%d")
    # Only today's done-markers matter.
    data["done"] = {p: {d: s for d, s in days.items() if d == today}
                    for p, days in data.get("done", {}).items()}
    data["history"] = data.get("history", [])[-60:]
    SETTINGS_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")


def public_settings(connected: dict[str, bool]) -> dict[str, Any]:
    data = load_settings()
    now = datetime.now(IST)
    today = now.strftime("%Y-%m-%d")
    slots = parse_slots(data["slots"])
    plans = {}
    for platform in REFRESH_PLATFORMS:
        done = data["done"].get(platform, {}).get(today, [])
        plans[platform] = [
            {**entry, "done": entry["slot"] in done}
            for entry in day_plan(platform, now, data["seed"], slots, int(data["jitter"]))
        ]
    return {
        "enabled": data["enabled"],
        "platforms": data["platforms"],
        "slots": data["slots"],
        "jitter": data["jitter"],
        "today": today,
        "now": now.strftime("%H:%M"),
        "plans": plans,
        "connected": {p: connected.get(p, False) for p in REFRESH_PLATFORMS},
        "history": list(reversed(data["history"]))[:20],
    }


def update_settings(payload: dict[str, Any]) -> None:
    with _lock:
        data = load_settings()
        if "enabled" in payload:
            data["enabled"] = bool(payload["enabled"])
        if "platforms" in payload:
            data["platforms"] = [p for p in payload["platforms"] if p in REFRESH_PLATFORMS]
        if "slots" in payload:
            parse_slots(payload["slots"])          # raises on bad input
            data["slots"] = payload["slots"]
        if "jitter" in payload:
            data["jitter"] = max(0, min(120, int(payload["jitter"])))
        save_settings(data)


def record_result(platform: str, slot: str, code: int | None, error: str | None = None) -> None:
    labels = {0: "refreshed", 2: "not connected / login expired", 1: "failed"}
    with _lock:
        data = load_settings()
        data["history"].append({
            "time": datetime.now(IST).strftime("%Y-%m-%d %H:%M"),
            "platform": platform,
            "slot": slot,
            "result": error or labels.get(code, "failed"),
            "ok": code == 0,
        })
        save_settings(data)


def queue_refresh(runner, platform: str, slot: str = "manual"):
    def done(task) -> None:
        record_result(platform, slot, task.result if task.status == "done" else None, task.error)

    title = f"Profile refresh: {platform}" + ("" if slot == "manual" else f" ({slot[:2]}:{slot[2:]} slot)")
    return runner.submit("refresh", title, lambda: run_local(platform), on_done=done)


def start_scheduler(runner, is_connected) -> None:
    """Check every minute whether a refresh slot is due."""

    def loop() -> None:
        while True:
            try:
                tick(runner, is_connected)
            except Exception:  # noqa: BLE001 - keep the scheduler alive
                pass
            time.sleep(60)

    threading.Thread(target=loop, name="refresh-scheduler", daemon=True).start()


def tick(runner, is_connected) -> None:
    with _lock:
        data = load_settings()
        if not data["enabled"]:
            return
        now = datetime.now(IST)
        today = now.strftime("%Y-%m-%d")
        slots = parse_slots(data["slots"])
        to_run = []
        for platform in data["platforms"]:
            if not is_connected(platform):
                continue
            slot = due_slot(platform, now, data["seed"], slots, int(data["jitter"]))
            done_today = data["done"].setdefault(platform, {}).setdefault(today, [])
            if slot and slot not in done_today:
                done_today.append(slot)      # one attempt per slot
                to_run.append((platform, slot))
        if to_run:
            save_settings(data)
    for platform, slot in to_run:
        queue_refresh(runner, platform, slot)
