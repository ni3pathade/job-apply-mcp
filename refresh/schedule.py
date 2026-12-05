"""When to refresh a profile: three times a day, near fixed times, never exact.

Each day has slots (default 10:00, 15:00 and 19:00 India time). For every
slot, every platform and every day a random offset of up to +/- JITTER
minutes is picked, so the refresh lands "around 10 am" but at a different
minute each day and for each portal. The offsets come from a private seed +
the date + the platform + the slot, so they cannot be guessed from the code.

A slot is due from its target time until GRACE minutes later; after that it
is treated as missed, so a late run never piles several refreshes together.

The same rules drive both GitHub Actions (hourly ticks, cache marks a slot
done) and the local dashboard (checks every minute, a state file marks it).

Usage on GitHub Actions (writes date=, slot=, due= to $GITHUB_OUTPUT):
    python -m refresh.schedule <platform>
"""

from __future__ import annotations

import hashlib
import os
import sys
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
DEFAULT_SLOTS = "10:00,15:00,19:00"
DEFAULT_JITTER = 40   # minutes either side of each slot
GRACE = 150           # minutes a slot stays due after its target


def parse_slots(text: str | None = None) -> list[int]:
    """'10:00,15:00,19' -> [600, 900, 1140] (minutes after midnight)."""
    minutes = []
    for part in (text or DEFAULT_SLOTS).split(","):
        part = part.strip()
        if not part:
            continue
        hour, _, minute = part.partition(":")
        try:
            value = int(hour) * 60 + int(minute or 0)
        except ValueError:
            raise ValueError(f"'{part}' is not a time like 10:00") from None
        if not 0 <= value < 24 * 60:
            raise ValueError(f"'{part}' is not a time like 10:00")
        minutes.append(value)
    return sorted(minutes)


def slot_label(slot_minute: int) -> str:
    return f"{slot_minute // 60:02d}{slot_minute % 60:02d}"


def target_minute(platform: str, day: str, slot_minute: int, seed: str, jitter: int) -> int:
    """Minute of the day (IST) at which this slot's refresh should happen."""
    digest = hashlib.sha256(f"{seed}|{day}|{platform}|{slot_minute}".encode()).digest()
    offset = int.from_bytes(digest[:8], "big") % (2 * jitter + 1) - jitter
    return min(max(slot_minute + offset, 0), 24 * 60 - 1)


def day_plan(platform: str, now: datetime, seed: str, slots: list[int], jitter: int) -> list[dict]:
    """Today's targets for one platform: [{slot, label, target, time}]."""
    day = now.astimezone(IST).strftime("%Y-%m-%d")
    plan = []
    for slot in slots:
        target = target_minute(platform, day, slot, seed, jitter)
        plan.append({
            "slot": slot_label(slot),
            "target": target,
            "time": f"{target // 60:02d}:{target % 60:02d}",
        })
    return plan


def due_slot(platform: str, now: datetime, seed: str, slots: list[int], jitter: int) -> str | None:
    """Label of the slot that should run now, or None."""
    now = now.astimezone(IST)
    current = now.hour * 60 + now.minute
    due = None
    for entry in day_plan(platform, now, seed, slots, jitter):
        if entry["target"] <= current <= entry["target"] + GRACE:
            due = entry["slot"]   # the latest slot whose time has come wins
    return due


def _env_settings() -> tuple[str, list[int], int]:
    seed = os.environ.get("REFRESH_SEED", "")
    slots = parse_slots(os.environ.get("REFRESH_SLOTS") or None)
    jitter_text = os.environ.get("JITTER_MINUTES", "").strip()
    jitter = int(jitter_text) if jitter_text else DEFAULT_JITTER
    return seed, slots, jitter


def decide(platform: str, now: datetime | None = None) -> dict[str, str]:
    now = (now or datetime.now(IST)).astimezone(IST)
    seed, slots, jitter = _env_settings()
    slot = due_slot(platform, now, seed, slots, jitter)
    if os.environ.get("FORCE_RUN", "").lower() == "true":
        slot = slot or "manual"
    return {
        "date": now.strftime("%Y-%m-%d"),
        "slot": slot or "none",
        "due": "true" if slot else "false",
    }


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("usage: python -m refresh.schedule <platform>")
    if not os.environ.get("REFRESH_SEED"):
        print("::warning::REFRESH_SEED secret is not set; times are predictable.")
    result = decide(sys.argv[1])
    print(f"{sys.argv[1]}: date={result['date']} slot={result['slot']} due={result['due']}")
    output_file = os.environ.get("GITHUB_OUTPUT")
    if output_file:
        with open(output_file, "a", encoding="utf-8") as fh:
            for key, value in result.items():
                fh.write(f"{key}={value}\n")


if __name__ == "__main__":
    main()
