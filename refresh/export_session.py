"""Log in once on your own computer and save the session for GitHub Actions.

    python -m refresh.export_session naukri
    python -m refresh.export_session linkedin

A Firefox window opens. Log in (password or OTP), wait until your home page or
feed is showing, then come back to this terminal and press Enter. The session
is written to `secrets_out/<platform>_state.txt` (ignored by git). Save that
file's content as a repository secret, for example with the GitHub CLI:

    Get-Content -Raw secrets_out/naukri_state.txt | gh secret set NAUKRI_STATE   # PowerShell
    gh secret set NAUKRI_STATE < secrets_out/naukri_state.txt                    # bash

Treat the file like a password: anyone holding it is logged in as you.
Delete it after saving the secret.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from playwright.async_api import async_playwright

from refresh.state import DEFAULT_USER_AGENT, pack

LOGIN_URLS = {
    "naukri": "https://www.naukri.com/nlogin/login",
    "linkedin": "https://www.linkedin.com/login",
}
OUT_DIR = Path(__file__).resolve().parent.parent / "secrets_out"
SECRET_NAMES = {"naukri": "NAUKRI_STATE", "linkedin": "LINKEDIN_STATE"}


async def export(platform: str) -> Path:
    async with async_playwright() as pw:
        browser = await pw.firefox.launch(headless=False)
        context = await browser.new_context(
            user_agent=DEFAULT_USER_AGENT,
            viewport={"width": 1366, "height": 768},
            locale="en-IN",
            timezone_id="Asia/Kolkata",
        )
        page = await context.new_page()
        await page.goto(LOGIN_URLS[platform], wait_until="domcontentloaded")
        await asyncio.to_thread(
            input,
            f"\nLog in to {platform} in the Firefox window, then press Enter here... ",
        )
        state = await context.storage_state()
        await browser.close()

    OUT_DIR.mkdir(exist_ok=True)
    out = OUT_DIR / f"{platform}_state.txt"
    bundle = pack(state, DEFAULT_USER_AGENT)
    if len(bundle) > 48_000:
        print(f"Warning: session is {len(bundle)} characters; GitHub secrets "
              "hold at most 48 KB. Log out of other tabs and try again.")
    out.write_text(bundle, encoding="ascii")
    return out


def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] not in LOGIN_URLS:
        sys.exit("usage: python -m refresh.export_session {naukri|linkedin}")
    platform = sys.argv[1]
    out = asyncio.run(export(platform))
    print(f"\nSaved session to {out}")
    print("Now save it as a GitHub secret (PowerShell):")
    print(f"  Get-Content -Raw \"{out}\" | gh secret set {SECRET_NAMES[platform]}")
    print("Then delete the file.")


if __name__ == "__main__":
    main()
