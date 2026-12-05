"""Daily profile refresh for Naukri and LinkedIn.

Opens the profile with a saved session, changes the headline slightly (adds
or removes a trailing full stop), saves, waits a random while, then puts the
original headline back and saves again. The profile ends the day unchanged,
but both portals record it as recently updated.

Runs headless on GitHub Actions. The session comes from an environment
variable (a GitHub secret) created with `python -m refresh.export_session`.

Nothing personal is printed: on a public repository the Actions logs are
public, so the logs only say which step ran and whether it worked.

Usage:
    python -m refresh.profile_refresh naukri
    python -m refresh.profile_refresh linkedin
Exit codes: 0 done, 2 session expired / needs re-login, 1 other failure.
"""

from __future__ import annotations

import asyncio
import logging
import os
import random
import re
import sys
from pathlib import Path

from playwright.async_api import Locator, Page, async_playwright

from refresh.state import unpack

STATE_ENV = {"naukri": "NAUKRI_STATE", "linkedin": "LINKEDIN_STATE"}
LOGIN_MARKERS = ("login", "checkpoint", "authwall", "signin", "uas/")


class SessionExpired(Exception):
    """The saved session no longer logs in; a fresh export is needed."""


class StepFailed(Exception):
    """The page did not look like expected (the site may have changed)."""


logger = logging.getLogger("refresh")


def log(message: str) -> None:
    logger.info(message)


def toggled(text: str) -> str:
    """Add a trailing full stop, or remove it if there is one."""
    text = text.rstrip()
    return text[:-1].rstrip() if text.endswith(".") else text + "."


async def human_pause(page: Page, low: float = 1.0, high: float = 3.0) -> None:
    await page.wait_for_timeout(random.uniform(low, high) * 1000)


async def type_like_human(page: Page, field: Locator, text: str) -> None:
    await field.click()
    await field.press("Control+a")
    await field.press("Delete")
    await human_pause(page, 0.3, 0.8)
    await field.press_sequentially(text, delay=random.randint(40, 110))


def check_logged_in(page: Page) -> None:
    url = page.url.lower()
    if any(marker in url for marker in LOGIN_MARKERS):
        raise SessionExpired(f"redirected to a login page ({page.url.split('?')[0]})")


async def first_visible(candidates: list[Locator], what: str, timeout: int = 15_000) -> Locator:
    """Return the first candidate locator that becomes visible."""
    deadline = asyncio.get_running_loop().time() + timeout / 1000
    while asyncio.get_running_loop().time() < deadline:
        for candidate in candidates:
            try:
                if await candidate.first.is_visible():
                    return candidate.first
            except Exception:
                pass
        await asyncio.sleep(0.5)
    raise StepFailed(f"could not find {what}")


# --------------------------------------------------------------------------
# Naukri: Resume headline
# --------------------------------------------------------------------------

NAUKRI_PROFILE_URL = "https://www.naukri.com/mnjuser/profile"


async def naukri_edit_headline(page: Page, make_new) -> None:
    await page.goto(NAUKRI_PROFILE_URL, wait_until="domcontentloaded", timeout=60_000)
    await human_pause(page, 3, 6)
    check_logged_in(page)

    section = page.locator(".resumeHeadline, #lazyResumeHead, .widgetHead:has-text('Resume headline')")
    edit = await first_visible(
        [
            section.locator(".edit, .editIcon, [class*='edit']"),
            page.locator("span.edit:near(:text('Resume headline'))"),
        ],
        "the Resume headline edit button",
    )
    await edit.click()
    await human_pause(page)

    field = await first_visible(
        [
            page.locator("#resumeHeadlineTxt"),
            page.locator("form textarea:visible"),
        ],
        "the Resume headline text box",
    )
    current = await field.input_value()
    if not current.strip():
        raise StepFailed("the Resume headline is empty; add one on Naukri first")
    await type_like_human(page, field, make_new(current))
    await human_pause(page)

    save = await first_visible(
        [
            page.get_by_role("button", name=re.compile(r"^\s*save\s*$", re.I)),
            page.locator("button[type='submit']:visible"),
        ],
        "the Save button",
    )
    await save.click()
    await human_pause(page, 3, 5)


async def refresh_naukri(page: Page) -> None:
    original: dict[str, str] = {}

    def change(current: str) -> str:
        original["text"] = current
        return toggled(current)

    log("Naukri: editing resume headline")
    await naukri_edit_headline(page, change)
    pause = random.uniform(45, 150)
    log(f"Naukri: saved change, restoring in {pause:.0f}s")
    await page.wait_for_timeout(pause * 1000)
    await naukri_edit_headline(page, lambda _current: original["text"])
    log("Naukri: original headline restored")


# --------------------------------------------------------------------------
# LinkedIn: Headline in the intro card
# --------------------------------------------------------------------------

LINKEDIN_FEED_URL = "https://www.linkedin.com/feed/"
LINKEDIN_INTRO_URL = "https://www.linkedin.com/in/me/edit/intro/"


async def linkedin_edit_headline(page: Page, make_new) -> None:
    await page.goto(LINKEDIN_INTRO_URL, wait_until="domcontentloaded", timeout=60_000)
    await human_pause(page, 4, 7)
    check_logged_in(page)

    field = await first_visible(
        [
            page.get_by_label(re.compile(r"^\s*headline", re.I)),
            page.locator("[role='dialog'] textarea[id*='headline' i], [role='dialog'] input[id*='headline' i]"),
            page.locator("textarea[id*='headline' i], input[id*='headline' i]"),
        ],
        "the Headline field",
        timeout=25_000,
    )
    current = await field.input_value()
    if not current.strip():
        raise StepFailed("the LinkedIn headline is empty; add one first")
    await type_like_human(page, field, make_new(current))
    await human_pause(page)

    save = await first_visible(
        [
            page.locator("[role='dialog']").get_by_role("button", name=re.compile(r"^\s*save\s*$", re.I)),
            page.get_by_role("button", name=re.compile(r"^\s*save\s*$", re.I)),
        ],
        "the Save button",
    )
    await save.click()
    await human_pause(page, 4, 7)


async def refresh_linkedin(page: Page) -> None:
    # Land on the feed first, the way a person would, before opening the editor.
    await page.goto(LINKEDIN_FEED_URL, wait_until="domcontentloaded", timeout=60_000)
    await human_pause(page, 4, 8)
    check_logged_in(page)

    original: dict[str, str] = {}

    def change(current: str) -> str:
        original["text"] = current
        return toggled(current)

    log("LinkedIn: editing headline")
    await linkedin_edit_headline(page, change)
    pause = random.uniform(60, 180)
    log(f"LinkedIn: saved change, restoring in {pause:.0f}s")
    await page.wait_for_timeout(pause * 1000)
    await linkedin_edit_headline(page, lambda _current: original["text"])
    log("LinkedIn: original headline restored")


# --------------------------------------------------------------------------

REFRESHERS = {"naukri": refresh_naukri, "linkedin": refresh_linkedin}


async def run(platform: str) -> int:
    bundle = os.environ.get(STATE_ENV[platform], "")
    if not bundle.strip():
        log(f"::error::{STATE_ENV[platform]} secret is not set. "
            f"Run `python -m refresh.export_session {platform}` and save it as a secret.")
        return 2
    storage_state, user_agent = unpack(bundle)

    async with async_playwright() as pw:
        browser = await pw.firefox.launch(headless=True)
        context = await browser.new_context(
            storage_state=storage_state,
            user_agent=user_agent,
            viewport={"width": 1366, "height": 768},
            locale="en-IN",
            timezone_id="Asia/Kolkata",
        )
        page = await context.new_page()
        try:
            await REFRESHERS[platform](page)
            return 0
        except SessionExpired as exc:
            log(f"::error::{platform}: session expired, {exc}. "
                f"Export a fresh session and update the {STATE_ENV[platform]} secret.")
            return 2
        except StepFailed as exc:
            log(f"::error::{platform}: {exc}. The site layout may have changed.")
            return 1
        except Exception as exc:  # noqa: BLE001 - report any failure as a red run
            log(f"::error::{platform}: {type(exc).__name__}: {str(exc).splitlines()[0][:200]}")
            return 1
        finally:
            await browser.close()


async def _refresh_page(platform: str, page: Page) -> int:
    try:
        await REFRESHERS[platform](page)
        return 0
    except SessionExpired as exc:
        log(f"{platform}: session expired, {exc}. Connect the portal again.")
        return 2
    except StepFailed as exc:
        log(f"{platform}: {exc}. The site layout may have changed.")
        return 1
    except Exception as exc:  # noqa: BLE001
        log(f"{platform}: {type(exc).__name__}: {str(exc).splitlines()[0][:200]}")
        return 1


async def run_local(platform: str, headless: bool = True) -> int:
    """Refresh using the login saved on this computer by the dashboard / run.py.

    Naukri uses the saved cookie jar (and writes back the refreshed cookies);
    LinkedIn uses the persistent Firefox profile, like search and apply do.
    """
    # Imported here so GitHub Actions does not need the rest of the project.
    from config import get_user_agent
    from tools.session import (
        BROWSER_PROFILES_DIR, has_session, load_cookies, save_cookies_from_context,
    )

    if platform not in REFRESHERS:
        raise ValueError(f"unsupported platform {platform}")

    async with async_playwright() as pw:
        if platform == "linkedin":
            profile_dir = BROWSER_PROFILES_DIR / "linkedin"
            if not Path(profile_dir).is_dir():
                log("linkedin: not connected yet")
                return 2
            context = await pw.firefox.launch_persistent_context(
                str(profile_dir), headless=headless,
                viewport={"width": 1366, "height": 768},
                locale="en-IN", timezone_id="Asia/Kolkata",
            )
            try:
                page = context.pages[0] if context.pages else await context.new_page()
                return await _refresh_page(platform, page)
            finally:
                await context.close()

        if not has_session(platform):
            log(f"{platform}: not connected yet")
            return 2
        browser = await pw.firefox.launch(headless=headless)
        try:
            context = await browser.new_context(
                user_agent=get_user_agent(),
                viewport={"width": 1366, "height": 768},
                locale="en-IN", timezone_id="Asia/Kolkata",
            )
            await load_cookies(context, platform)
            page = await context.new_page()
            code = await _refresh_page(platform, page)
            if code == 0:
                await save_cookies_from_context(context, platform)
            return code
        finally:
            await browser.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    if len(sys.argv) != 2 or sys.argv[1] not in REFRESHERS:
        sys.exit(f"usage: python -m refresh.profile_refresh {{{'|'.join(REFRESHERS)}}}")
    sys.exit(asyncio.run(run(sys.argv[1])))


if __name__ == "__main__":
    main()
