"""Local dashboard for job-apply-mcp.

    python app.py            -> opens http://127.0.0.1:5310

Standard library only (no web framework). It listens on 127.0.0.1, so only
this computer can reach it, and refuses requests from other websites.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import shutil
import sqlite3
import tempfile
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from config import PROJECT_DIR, load_config, save_config
from tools.apply import bulk_apply
from tools.search import filter_jobs, search_jobs
from tools.session import (
    BROWSER_PROFILES_DIR, PERSISTENT_PROFILE_PLATFORMS, SUPPORTED_PLATFORMS,
    _cookie_path, interactive_login,
)
from tools.tracker import get_applications, is_already_applied
from webapp import refresh_local
from webapp.tasks import TaskRunner

logger = logging.getLogger("dashboard")
STATIC_DIR = Path(__file__).resolve().parent / "static"
RESUME_DIR = PROJECT_DIR / "resumes"
MAX_BODY = 15 * 1024 * 1024

PORTAL_NAMES = {
    "linkedin": "LinkedIn", "naukri": "Naukri", "wellfound": "Wellfound",
    "indeed": "Indeed", "hirist": "Hirist", "glassdoor": "Glassdoor",
    "instahyre": "Instahyre", "cutshort": "Cutshort", "foundit": "Foundit",
}

runner = TaskRunner()
last_search: dict[str, Any] = {"jobs": [], "when": None, "total": 0}


# --------------------------------------------------------------------------
# Portals
# --------------------------------------------------------------------------

def _session_marker(platform: str) -> Path:
    if platform in PERSISTENT_PROFILE_PLATFORMS:
        return BROWSER_PROFILES_DIR / platform / "cookies.sqlite"
    return _cookie_path(platform)


# Cookie that only exists while logged in, per persistent-profile portal.
LOGIN_COOKIES = {"linkedin": "li_at"}


def _profile_has_login(platform: str) -> bool:
    """True if the Firefox profile holds the portal's login cookie.

    The profile folder also appears after a search without logging in, so
    its existence alone does not mean the portal is connected. The cookie
    database is copied first because Firefox locks it while running.
    """
    db = _session_marker(platform)
    if not db.is_file():
        return False
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "cookies.sqlite"
        try:
            shutil.copyfile(db, copy)
            conn = sqlite3.connect(str(copy))
            try:
                row = conn.execute(
                    "SELECT 1 FROM moz_cookies WHERE name = ? AND value != '' LIMIT 1",
                    (LOGIN_COOKIES.get(platform, ""),),
                ).fetchone()
            finally:
                conn.close()
        except (OSError, sqlite3.Error):
            return False
    return row is not None


def is_connected(platform: str) -> bool:
    if platform in PERSISTENT_PROFILE_PLATFORMS:
        return _profile_has_login(platform)
    return _session_marker(platform).is_file()


def portals_state() -> list[dict[str, Any]]:
    cfg = load_config()
    out = []
    for platform in SUPPORTED_PLATFORMS:
        marker = _session_marker(platform)
        connected = is_connected(platform)
        out.append({
            "id": platform,
            "name": PORTAL_NAMES.get(platform, platform.title()),
            "connected": connected,
            "connected_at": (
                datetime.fromtimestamp(marker.stat().st_mtime).strftime("%d %b %Y, %H:%M")
                if connected else None
            ),
            "in_search": platform in cfg.platforms,
            "refresh_supported": platform in refresh_local.REFRESH_PLATFORMS,
        })
    return out


def connect(platform: str) -> dict[str, Any]:
    if platform not in SUPPORTED_PLATFORMS:
        raise ValueError("unknown portal")
    task = runner.submit("connect", f"Connect {PORTAL_NAMES[platform]}",
                         lambda: interactive_login(platform))
    return {"task": task.id}


def disconnect(platform: str) -> dict[str, Any]:
    if platform not in SUPPORTED_PLATFORMS:
        raise ValueError("unknown portal")
    if platform in PERSISTENT_PROFILE_PLATFORMS:
        shutil.rmtree(BROWSER_PROFILES_DIR / platform, ignore_errors=True)
    else:
        _cookie_path(platform).unlink(missing_ok=True)
    return {"ok": True}


def set_search_portals(platforms: list[str]) -> dict[str, Any]:
    cfg = load_config()
    cfg.platforms = [p for p in SUPPORTED_PLATFORMS if p in platforms]
    save_config(cfg)
    return {"ok": True}


# --------------------------------------------------------------------------
# Profile
# --------------------------------------------------------------------------

PROFILE_LIST_FIELDS = ("target_roles", "default_search_keywords", "title_must_contain",
                       "skills", "avoid_keywords")
AUTOFILL_TEXT_FIELDS = ("gender", "date_of_birth", "notice_period", "current_ctc",
                        "expected_ctc", "total_experience", "primary_cloud",
                        "current_status", "last_working_day", "contract_based",
                        "willing_to_relocate", "willing_to_work_hybrid",
                        "willing_to_work_onsite")
AUTOFILL_LIST_FIELDS = ("preferred_locations", "avoid_companies", "certifications")


def profile_state() -> dict[str, Any]:
    cfg = load_config()
    profile = cfg.profile
    return {
        "name": cfg.name, "email": cfg.email, "phone": cfg.phone,
        "location": cfg.location, "experience_years": cfg.experience_years,
        "active_profile": cfg.active_profile,
        "profiles": list(cfg.profiles.keys()),
        "resume_path": profile.get("resume_path", ""),
        "resume_exists": cfg.resume_exists,
        "lists": {k: profile.get(k, []) for k in PROFILE_LIST_FIELDS},
        "autofill": {
            **{k: cfg.autofill.get(k, "") for k in AUTOFILL_TEXT_FIELDS},
            **{k: cfg.autofill.get(k, []) for k in AUTOFILL_LIST_FIELDS},
            "experience": cfg.autofill.get("experience", {}),
        },
    }


def _clean_list(value: Any) -> list[str]:
    if isinstance(value, str):
        value = value.split(",")
    return [str(v).strip() for v in value or [] if str(v).strip()]


def save_profile(payload: dict[str, Any]) -> dict[str, Any]:
    cfg = load_config()
    for key in ("name", "email", "phone", "location"):
        if key in payload:
            setattr(cfg, key, str(payload[key]).strip())
    if "experience_years" in payload:
        cfg.experience_years = int(float(payload["experience_years"] or 0))
    if payload.get("active_profile") in cfg.profiles:
        cfg.active_profile = payload["active_profile"]

    profile = cfg.profiles.setdefault(cfg.active_profile, {})
    for key in PROFILE_LIST_FIELDS:
        if key in payload.get("lists", {}):
            profile[key] = _clean_list(payload["lists"][key])

    autofill = profile.setdefault("autofill", {})
    incoming = payload.get("autofill", {})
    for key in AUTOFILL_TEXT_FIELDS:
        if key in incoming:
            autofill[key] = str(incoming[key]).strip()
    for key in AUTOFILL_LIST_FIELDS:
        if key in incoming:
            autofill[key] = _clean_list(incoming[key])
    if "experience" in incoming:
        exp = {}
        for part in _clean_list(incoming["experience"]):
            skill, _, years = part.partition("=")
            if skill.strip() and years.strip():
                exp[skill.strip().lower()] = years.strip()
        autofill["experience"] = exp
    save_config(cfg)
    return {"ok": True}


def switch_profile(name: str, copy_from: str | None) -> dict[str, Any]:
    cfg = load_config()
    name = re.sub(r"[^a-z0-9_]+", "_", name.strip().lower()).strip("_")
    if not name:
        raise ValueError("give the profile a name")
    if name not in cfg.profiles:
        source = cfg.profiles.get(copy_from or cfg.active_profile, {})
        cfg.profiles[name] = json.loads(json.dumps(source))
    cfg.active_profile = name
    save_config(cfg)
    return {"ok": True}


def upload_resume(filename: str, data_b64: str) -> dict[str, Any]:
    suffix = Path(filename).suffix.lower()
    if suffix not in (".pdf", ".doc", ".docx"):
        raise ValueError("resume must be a PDF or Word file")
    data = base64.b64decode(data_b64)
    if len(data) > 10 * 1024 * 1024:
        raise ValueError("resume is larger than 10 MB")
    cfg = load_config()
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(filename).stem)[:60] or "resume"
    RESUME_DIR.mkdir(exist_ok=True)
    target = RESUME_DIR / f"{cfg.active_profile}_{safe}{suffix}"
    target.write_bytes(data)
    cfg.profiles.setdefault(cfg.active_profile, {})["resume_path"] = f"resumes/{target.name}"
    save_config(cfg)
    return {"ok": True, "resume_path": f"resumes/{target.name}"}


# --------------------------------------------------------------------------
# Search and apply
# --------------------------------------------------------------------------

def start_search(payload: dict[str, Any]) -> dict[str, Any]:
    cfg = load_config()
    requested = payload.get("platforms")
    platforms = [p for p in (cfg.platforms if requested is None else requested)
                 if p in SUPPORTED_PLATFORMS]
    if not platforms:
        raise ValueError("choose at least one portal")
    keywords = _clean_list(payload.get("keywords")) or list(cfg.profile.get("default_search_keywords", []))
    if not keywords:
        raise ValueError("add search keywords in My profile, or type some")
    days = int(payload.get("days") or 7)
    min_score = float(payload.get("min_score") or 0.25)
    location = str(payload.get("location") or cfg.location or "India")
    fetch_jd = bool(payload.get("fetch_jd", False))

    async def job() -> dict[str, Any]:
        found, seen = [], set()
        for kw in keywords:
            logger.info("Searching %s for '%s'", ", ".join(platforms), kw)
            jobs = await search_jobs(
                keywords=[kw], location=location,
                experience_years=cfg.experience_years, platforms=platforms,
                days=days, fetch_jd=fetch_jd,
            )
            for j in jobs:
                url = j.get("apply_url")
                if url and url not in seen:
                    seen.add(url)
                    found.append(j)
            logger.info("  +%d jobs (total %d)", len(jobs), len(found))
        ranked = filter_jobs(found, min_match_score=min_score, max_days_old=days)
        for j in ranked:
            j["already_applied"] = is_already_applied(j["apply_url"])
            j.pop("description", None)
        last_search.update(jobs=ranked, total=len(found),
                           when=datetime.now().strftime("%d %b, %H:%M"))
        logger.info("Done: %d found, %d match your profile", len(found), len(ranked))
        return {"total": len(found), "matched": len(ranked)}

    task = runner.submit("search", f"Search: {', '.join(keywords[:3])}"
                         + ("…" if len(keywords) > 3 else ""), job)
    return {"task": task.id}


def start_apply(payload: dict[str, Any]) -> dict[str, Any]:
    urls = set(payload.get("urls") or [])
    jobs = [j for j in last_search["jobs"] if j["apply_url"] in urls]
    if not jobs:
        raise ValueError("select at least one job from the search results")
    dry_run = bool(payload.get("dry_run", True))
    per_company = payload.get("max_per_company", 2)
    per_company = int(per_company) if per_company not in (None, "", 0, "0") else None
    cfg = load_config()
    if not dry_run and not cfg.resume_exists:
        raise ValueError("upload your resume in My profile first")

    async def job() -> dict[str, Any]:
        result = await bulk_apply(jobs=jobs, max_applications=len(jobs), dry_run=dry_run,
                                  max_per_company=per_company)
        for j in last_search["jobs"]:
            j["already_applied"] = is_already_applied(j["apply_url"])
        return result.get("summary", result)

    mode = "Preview" if dry_run else "Apply"
    task = runner.submit("apply", f"{mode}: {len(jobs)} job(s)", job)
    return {"task": task.id}


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------

def _state() -> dict[str, Any]:
    connected = {p: is_connected(p) for p in SUPPORTED_PLATFORMS}
    return {
        "portals": portals_state(),
        "refresh": refresh_local.public_settings(connected),
        "tasks": runner.list(),
        "search": {"when": last_search["when"], "total": last_search["total"],
                   "jobs": last_search["jobs"]},
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "JobApplyDashboard"

    def log_message(self, fmt: str, *args: Any) -> None:  # keep the console quiet
        pass

    # -- guards -------------------------------------------------------------
    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        parsed = urlparse(origin)
        return parsed.hostname in ("127.0.0.1", "localhost") and parsed.port == self.server.server_port

    # -- responses ----------------------------------------------------------
    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data: Any, status: int = 200) -> None:
        self._send(status, json.dumps(data, default=str).encode(), "application/json")

    # -- routes -------------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        if not self._host_ok():
            return self._json({"error": "forbidden"}, 403)
        url = urlparse(self.path)
        if url.path in ("/", "/index.html"):
            body = (STATIC_DIR / "index.html").read_bytes()
            return self._send(200, body, "text/html; charset=utf-8")
        if url.path == "/api/state":
            return self._json(_state())
        if url.path == "/api/profile":
            return self._json(profile_state())
        if url.path == "/api/applications":
            days = int(parse_qs(url.query).get("days", ["30"])[0])
            return self._json({"applications": get_applications(days)})
        match = re.fullmatch(r"/api/task/(\d+)", url.path)
        if match:
            task = runner.get(int(match.group(1)))
            return self._json(task.public(with_log=True) if task else {"error": "not found"},
                              200 if task else 404)
        return self._json({"error": "not found"}, 404)

    def do_POST(self) -> None:  # noqa: N802
        if not (self._host_ok() and self._origin_ok()):
            return self._json({"error": "forbidden"}, 403)
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self._json({"error": "JSON only"}, 415)
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            return self._json({"error": "request too large"}, 413)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            return self._json({"error": "bad JSON"}, 400)

        routes = {
            "/api/portals/connect": lambda: connect(payload.get("platform", "")),
            "/api/portals/disconnect": lambda: disconnect(payload.get("platform", "")),
            "/api/portals/search": lambda: set_search_portals(payload.get("platforms", [])),
            "/api/profile": lambda: save_profile(payload),
            "/api/profile/switch": lambda: switch_profile(payload.get("name", ""), payload.get("copy_from")),
            "/api/resume": lambda: upload_resume(payload.get("filename", ""), payload.get("data", "")),
            "/api/search": lambda: start_search(payload),
            "/api/apply": lambda: start_apply(payload),
            "/api/refresh/settings": lambda: refresh_local.update_settings(payload) or {"ok": True},
            "/api/refresh/run": lambda: {"task": refresh_local.queue_refresh(
                runner, _refresh_platform(payload.get("platform", ""))).id},
        }
        route = routes.get(urlparse(self.path).path)
        if not route:
            return self._json({"error": "not found"}, 404)
        try:
            return self._json(route())
        except (ValueError, KeyError) as exc:
            return self._json({"error": str(exc)}, 400)
        except Exception as exc:  # noqa: BLE001
            logger.exception("request failed")
            return self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)


def _refresh_platform(platform: str) -> str:
    if platform not in refresh_local.REFRESH_PLATFORMS:
        raise ValueError("profile refresh works on Naukri and LinkedIn only")
    if not is_connected(platform):
        raise ValueError(f"connect {PORTAL_NAMES[platform]} first")
    return platform


class _Server(ThreadingHTTPServer):
    # On Windows, address reuse would let two servers share a port silently.
    allow_reuse_address = False
    daemon_threads = True


def serve(port: int = 5310) -> ThreadingHTTPServer:
    """Bind to *port*, or the next free one if something else is using it."""
    last_error: OSError | None = None
    for candidate in range(port, port + 20):
        try:
            httpd = _Server(("127.0.0.1", candidate), Handler)
            break
        except OSError as exc:
            last_error = exc
    else:
        raise OSError(f"no free port between {port} and {port + 19}") from last_error
    refresh_local.start_scheduler(runner, is_connected)
    return httpd
