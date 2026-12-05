# Profile refresh on GitHub Actions

> Prefer running everything on your own computer? Use the dashboard instead:
> double-click `start.bat` (see README). It has the same refresh schedule.

Recruiters on Naukri and LinkedIn see recently updated profiles first. This
workflow keeps your profile "recently updated" without you doing anything:

- **Three times a day**, around **10:00, 15:00 and 19:00** India time, it opens
  your profile. Each time lands at a random minute up to 40 minutes either
  side, re-drawn every day and different for each portal, so it never runs at
  a fixed time.
- It changes your **headline** slightly (adds a full stop at the end, or removes
  one), saves, waits 1–3 minutes, then puts the **original headline back** and
  saves again. Your profile looks exactly the same afterwards, but the portal
  records that it was updated today.
- It runs on GitHub's servers, so your computer does not need to be on.

Files: `.github/workflows/profile-refresh.yml`, `refresh/`.

---

## 1. Get your own copy of the repository

Create your copy with **Fork** (or **Use this template**) on GitHub. On a fork,
open the **Actions** tab and click **I understand my workflows, go ahead and
enable them** — GitHub turns scheduled workflows off on forks until you do.

## 2. Save your login sessions (on your own computer)

GitHub cannot type an OTP for you, so you log in once on your computer and
save the session as a secret.

```powershell
git clone https://github.com/<you>/<repo>.git
cd <repo>
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m playwright install firefox

python -m refresh.export_session naukri
python -m refresh.export_session linkedin
```

A Firefox window opens. Log in, wait until your Naukri home page / LinkedIn
feed is showing, then press **Enter** in the terminal. The session is written
to `secrets_out\naukri_state.txt` / `secrets_out\linkedin_state.txt`.

> These files are as good as your password. They are ignored by git. Delete
> them after the next step and never paste them anywhere public.

## 3. Add the secrets to your repository

In your repository: **Settings → Secrets and variables → Actions → New
repository secret**, or with the GitHub CLI (`gh auth login` first):

```powershell
Get-Content -Raw secrets_out\naukri_state.txt   | gh secret set NAUKRI_STATE
Get-Content -Raw secrets_out\linkedin_state.txt | gh secret set LINKEDIN_STATE
gh secret set REFRESH_SEED --body "$(New-Guid)"
Remove-Item secrets_out\*_state.txt
```

| Secret | What it is |
|---|---|
| `NAUKRI_STATE` | Your saved Naukri login |
| `LINKEDIN_STATE` | Your saved LinkedIn login |
| `REFRESH_SEED` | Any random text; makes your daily times unpredictable |

## 4. Optional settings (repository variables)

**Settings → Secrets and variables → Actions → Variables tab**:

| Variable | Default | Meaning |
|---|---|---|
| `REFRESH_PLATFORMS` | `naukri,linkedin` | Which portals to refresh, e.g. `naukri` only |
| `REFRESH_SLOTS` | `10:00,15:00,19:00` | Times of day (India time) to refresh around |
| `JITTER_MINUTES` | `40` | How far (±) from each time the refresh may land |

## 5. Test it

**Actions → Daily profile refresh → Run workflow**, tick **Run now**, and run.
Both portals should finish green within a few minutes. After that it runs on
its own every day.

---

## When something goes wrong

GitHub emails you when a run fails. Each time slot is tried at most **once**,
even when it fails, so a problem never causes repeated logins.

| Message in the log | What to do |
|---|---|
| `session expired` | Sessions do not last forever. Repeat steps 2–3 for that portal. |
| `could not find the ... button / field` | The portal changed its page. The selectors are in `refresh/profile_refresh.py`. |
| `headline is empty` | Add a headline on the portal first. |
| Workflow stopped running after ~2 months | GitHub pauses schedules in repositories with no activity for 60 days. Open **Actions** and re-enable the workflow. |

## Things to know

- **The repository is public, so its Actions logs are public too.** The script
  never prints your name, headline or any profile content, only which step ran.
- **LinkedIn is the risky one.** GitHub's servers are in data centres abroad,
  and LinkedIn may answer a login from there with a security check or restrict
  the account. If it keeps failing, set `REFRESH_PLATFORMS` to `naukri` and
  refresh LinkedIn by hand.
- Automating your account is against both portals' terms of use. Use it on
  your own account and at your own risk.
- Only the headline is changed. Name and date of birth are never touched:
  LinkedIn limits name changes and can flag accounts that change them often.
