"""Decide whether this hourly GitHub Actions tick should refresh a profile.

Each platform gets one target time per day, picked at random inside a window
(India time). The pick is derived from a private seed + the date + the
platform, so it changes every day, differs between platforms, and cannot be
guessed from the public repository. The workflow runs every hour; the first
run at or after the target time does the refresh, and an Actions cache entry
marks the day as done so later runs skip.

Usage (writes date=/due= to $GITHUB_OUTPUT when set):
    python -m refresh.schedule <platform>
"""

from __future__ import annotations

import hashlib
import os
import sys
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))


def _int_env(name: str, default: int) -> int:
    value = os.environ.get(name, "").strip()
    return int(value) if value else default


def target_minute(platform: str, day: str, seed: str, start_hour: int, end_hour: int) -> int:
    """Minute of the day (IST) at which `platform` should refresh on `day`."""
    span = max(1, (end_hour - start_hour) * 60)
    digest = hashlib.sha256(f"{seed}|{day}|{platform}".encode()).digest()
    return start_hour * 60 + int.from_bytes(digest[:8], "big") % span


def decide(platform: str, now: datetime | None = None) -> dict[str, str]:
    now = (now or datetime.now(IST)).astimezone(IST)
    seed = os.environ.get("REFRESH_SEED", "")
    start = _int_env("WINDOW_START_HOUR", 9)
    end = _int_env("WINDOW_END_HOUR", 21)
    day = now.strftime("%Y-%m-%d")
    target = target_minute(platform, day, seed, start, end)
    current = now.hour * 60 + now.minute
    # GitHub can delay or drop scheduled runs, so any run after the target
    # still counts, up to two hours past the window's end.
    due = target <= current <= end * 60 + 120
    if os.environ.get("FORCE_RUN", "").lower() == "true":
        due = True
    return {"date": day, "due": "true" if due else "false"}


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("usage: python -m refresh.schedule <platform>")
    if not os.environ.get("REFRESH_SEED"):
        print("::warning::REFRESH_SEED secret is not set; times are predictable.")
    result = decide(sys.argv[1])
    print(f"{sys.argv[1]}: date={result['date']} due={result['due']}")
    output_file = os.environ.get("GITHUB_OUTPUT")
    if output_file:
        with open(output_file, "a", encoding="utf-8") as fh:
            for key, value in result.items():
                fh.write(f"{key}={value}\n")


if __name__ == "__main__":
    main()
