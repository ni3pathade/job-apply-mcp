"""Pack / unpack a logged-in browser session for storage in a GitHub secret.

A bundle is gzip + base64 of {"user_agent": ..., "storage_state": {...}}.
The user agent is kept with the cookies so the GitHub runner presents the same
browser identity the session was created with; a mismatch makes the portals
more likely to ask for a fresh login.
"""

from __future__ import annotations

import base64
import gzip
import json
from typing import Any

# Firefox on Windows: matches the browser most people export the session from.
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:128.0) "
    "Gecko/20100101 Firefox/128.0"
)


def pack(storage_state: dict[str, Any], user_agent: str) -> str:
    raw = json.dumps({"user_agent": user_agent, "storage_state": storage_state})
    return base64.b64encode(gzip.compress(raw.encode("utf-8"))).decode("ascii")


def unpack(bundle: str) -> tuple[dict[str, Any], str]:
    data = json.loads(gzip.decompress(base64.b64decode(bundle.strip())))
    return data["storage_state"], data.get("user_agent") or DEFAULT_USER_AGENT
