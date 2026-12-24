# MyTasks — LLM-powered task management

Self-hosted task application (FastAPI + SQLite + [uikit](https://github.com/bkemmler/uikit) web UI) that turns free-form text into structured tasks — primarily via local rule-based extraction, with an optional Ollama model as fallback.

**Version:** 1.2.0 (Server) · Android-App 1.3.0 (separates Release, siehe unten)

Changelog 1.2.0: uikit 0.21.0. Direct links: every view and every open task has its own address, also through the login. Categories have a free colour and show it in the task list; titles there use up to two lines. Deleting a user for good also removes their LLM settings, LLM jobs, corrections and tags, so a new user with the reused id no longer inherits them.
Changelog 1.1.0: uikit 0.11.0. Task list with a checkbox per row, clickable priority and ⚠, sorting by column header, 8 s undo; wider task dialog; view, sorting and column widths are kept per user (`ui-prefs.json` next to the database). Reopening a recurring task removes its untouched follow-up instance. Sessions end at once when a user is deactivated or deleted or a password changes. The daily summary to all users is sent in the background with progress and cancel.
Changelog 1.0.1: the title in the task detail dialog is a multi-line field, so long titles wrap and stay readable; line breaks are saved as spaces.
Changelog 1.0.0: switch to the uikit web UI. The React UI and Node.js/npm are gone; the web UI runs on port 5001 and `/api/v1` on port 5000 now listens on `127.0.0.1` only. `update.sh` moves existing installs over (tasks.env, systemd unit, removes `/opt/tasks/static`). **Point the Pangolin resource to port 5001 with WebSocket support.** Android app 1.3.0 supports Pangolin SSO only.
Changelog 0.15.0: uikit web UI phase 7 — admin tab: create users, toggle admin and active, deactivate or delete, reset password; system info (status, version, uptime, Ollama check); test email, send daily summary now, summary preview. Resetting a password via the API is now written to the audit log.
Changelog 0.14.0: uikit web UI phase 6 — reports tab: key figure tiles (overdue turns red above 0), open/done list with search, status and period filter, CSV and JSON export as download.
Changelog 0.13.0: uikit web UI phase 5 — settings tab: profile (display name, email, time zone, daily summary time), change own password, LLM configuration (test and load models, save, delete) and mail configuration (SMTP data, password as secret field, test email, delete).
Changelog 0.12.0: uikit web UI phase 4 — categories tab: create, rename, recolour (fixed colour list), delete with confirmation; tasks of a deleted category are kept without a category.
Changelog 0.11.1: install fix — depend on `sqlalchemy[asyncio]` so pip installs `greenlet`; SQLAlchemy 2.1 no longer pulls it in and the API failed to start on fresh installs.
Changelog 0.11.0: uikit web UI phase 3 — task detail dialog (double-click, Enter, Alt+D or context menu): title, due date with +1/+2/+3 days and clear, original due date, recurrence, category, status, priority, waiting for, description, notes, subtasks, raw text. Save writes only the fields changed in the dialog; setting the status to done creates the next recurrence instance.
Changelog 0.10.0: uikit web UI phase 2 — capture (field, Ctrl+Enter, Ctrl+K dialog) and task list (view tabs, filters, paged table, complete with undo, priority, review, reparse, delete, live update from the worker).
Changelog 0.9.0: new web UI on uikit, phase 1 (login against the user table, admin role, language per user) on port 5001, in parallel to the React UI on 5000.

## Requirements

- Debian 13 LXC or VM (2 vCPU, 2 GB RAM, 16 GB disk)
- Python 3.13
- Ollama (optional — without it, local extraction keeps working)
- Root privileges for installation

## Installation

```bash
# 1. Unzip
unzip MyTasks.zip && cd MyTasks

# 2. Install (with remote Ollama)
sudo ./install.sh --ollama-url http://your-ollama-server:11434

# OR: with local Ollama
sudo ./install.sh --install-ollama

# OR: without LLM (local extraction only; enable LLM later in the app)
sudo ./install.sh

# 3. Open in browser
# http://<server-ip>:5001/
```

The installer creates an admin user interactively. Behind Pangolin, point the resource to port 5001 and make sure WebSockets are passed through; the API on port 5000 is reachable from the server itself only.

## Update

```bash
cd MyTasks
sudo ./update.sh
```

Syncs the complete code state including the web UI (all changes since the last update in one run), runs DB migrations, creates a database backup beforehand and restarts the services. The version number is maintained via Git; optionally increment with `--bump patch|minor|major`.

## Configuration

All settings live in `/etc/tasks/tasks.env`:

| Variable | Description |
|----------|-------------|
| `TASKS_BIND_HOST` | Interface of the REST API `/api/v1` (default: `127.0.0.1`) |
| `TASKS_BIND_PORT` | Port of the REST API (default: `5000`) |
| `TASKS_UI_HOST` | Interface of the web UI (default: `0.0.0.0`) |
| `TASKS_UI_PORT` | Port of the web UI (default: `5001`) |
| `TASKS_UI_ENABLED` | `false` switches the web UI off (default: `true`) |

The systemd unit passes `--host 127.0.0.1 --port 5000` to uvicorn; change it there as well if you move the API.

### Web UI (uikit)

Since 1.0.0 the web UI is built on [uikit](https://github.com/bkemmler/uikit) (see `REQUIREMENTS.md`). It runs in the backend process on port 5001 and talks to the browser over a WebSocket:

- Sign in with your MyTasks user name and password (user names are case-insensitive here). Lockout after failed attempts works as in the API.
- Language (DE/EN) is taken from and saved to the user profile.
- Deactivating or deleting a user or resetting a password in the admin tab ends that user's web sessions at once. In addition, every action checks that the user is still active (covers changes made through the API).
- No TLS on the port itself: use it behind Pangolin/HTTPS or in a trusted network only.
- **Tasks tab:** capture field (send with the button or Ctrl+Enter; Ctrl+K opens a capture dialog from anywhere), view tabs (Today … All), filters, and a paged task table (titles use up to two lines, categories are shown in their colour). In a row, the checkbox completes or reopens the task, a click on the priority switches to the next one (P1 → … → P4 → P1) and a click on ⚠ confirms the review. The context menu (right-click) has all actions, the toolbar has details, reparse, delete (with confirmation) and undo (8 s after completing). Alt+X completes and Alt+1…4 set the priority of the selected task, in this tab only. Click a column header (title, priority, due, category) to sort; "reset sorting" goes back to the default (due date, inbox newest first). The table reloads when the LLM worker changes a task.
- **Direct links:** the address follows what is open, e.g. `/?view=week`, `/?view=reports` or `/?view=today&task=<uuid>`, so views and tasks can be bookmarked and Back/Forward work. Views: `today`, `tomorrow`, `week`, `next_week`, `inbox`, `review`, `all`, `categories`, `reports`, `settings`, `admin`. If a login is needed, the link opens after it. A task link works for the owner only; for everyone else it says "not found". Back closes an open task dialog and discards unsaved edits, like Cancel. View and dialog are shared by all windows of a user, so a link opened in a second tab changes the first one too.
- **Kept per user:** view, sorting and column widths survive a restart in `ui-prefs.json` next to the database. Filters and capture text live in memory and reset on server restart. The file is not part of the backup; without it everyone starts with the defaults.
- **Task details:** double-click a row, press Enter, Alt+D or use the context menu. Edit title (multi-line field so long titles wrap; line breaks become spaces), due date and time (+1/+2/+3 days, ✕ clears it), recurrence, category, status, priority, waiting for, description and notes; subtasks and the original raw text are shown read-only. Save (Enter) writes only the fields you changed, so a concurrent LLM update to other fields is kept; Cancel or Escape discards.
- **Categories tab:** add a category (name + colour), edit it (double-click, Enter, toolbar or context menu) to rename or recolour, delete with confirmation; tasks of a deleted category are kept without a category. The colour is chosen freely with the browser's colour picker and shown on the category name here and in the task list.
- **Settings tab:** profile (an empty email clears it), change own password (dialog; a wrong current password counts towards the login lockout; afterwards you are signed out on all devices), LLM configuration (test the URL to load the model list, otherwise type the model; empty model = disabled) and mail configuration (the SMTP password is a secret field: leave it empty to keep the stored one; the test email goes to the profile email, else to the from address). LLM and mail use the same code as the API, including the audit log. Passwords are never logged or kept in the UI state.
- **Reports tab:** tiles for created, completed, completion rate, overdue (red above 0) and average completion time over the chosen period (7/30/90/365 days). The list shows open tasks (or done ones in the "Done" view, with the extra "Completed" column), filtered by search and status, at most 500 rows. Unlike the React UI, "Open" hides done and cancelled tasks unless a status is chosen, and there is no reopen button. Data reloads on connect, when the tab is opened and on every filter change. Export (CSV/JSON) always covers all own tasks, as the API export does, and arrives as a one-time download link.
- **Admin tab** (admins only): create users (new users must change their password; user names are checked case-insensitively because the uikit login ignores case), toggle admin and active, reset a password (dialog) and delete (dialog: deactivate or delete for good). Unlike the API, an admin cannot change or delete their own account here. System info shows status, version and uptime; the Ollama tile tests the admin's own LLM configuration on click (the server has no global Ollama). Mail: send a test email, send the daily summary to all active users except yourself, and preview your own summary as plain text. Sending to all runs in the background: every admin sees the progress and may cancel (it stops after the current mail). The result shows "sent/total" only, the reasons for failed mails are in the log. A server restart stops the run and it is not resumed.
- uikit is a vendored copy in `backend/vendor/uikit/`; the version is in `UIKIT_VERSION`. To update, copy `python/uikit`, `web`, `schema` and `themes` from uikit again.
- Tests: `uv run --no-sync --directory backend pytest tests/test_ui_auth.py tests/test_ui_tasks.py tests/test_ui_list.py tests/test_ui_links.py tests/test_ui_categories.py tests/test_ui_settings.py tests/test_ui_reports.py tests/test_ui_admin.py`

LLM and email are configured **per user** in the app under **Settings**:

- **AI assistant (LLM):** Ollama base URL + model (offered as a dropdown after connection test). Optional — without configuration, extraction runs fully locally (~1 ms). When local detection is unsure, the LLM is used as fallback.
- **Email sending:** Your own SMTP credentials for test emails and the daily summary. The password is stored encrypted. Without configuration no emails are sent.

### Languages

The web UI is available in German and English. The language is stored in the user profile and switched in the UI. Email summaries follow the user's language choice.

## Backup & Restore

```bash
# Daily backup runs automatically at 03:00 via cron.
# A rolling backup is also created before every update (last 3 kept).

# Manual backup:
/opt/tasks/deploy/backup.sh

# Restore:
sudo /opt/tasks/deploy/restore.sh /var/lib/tasks/backups/daily/tasks-YYYYMMDD.db
```

## Uninstall

```bash
sudo ./uninstall.sh
# Database is backed up for safety
```

## Android app

A lightweight native WebView wrapper for use behind [Pangolin](https://github.com/fosrl/pangolin) — the web UI, no separate feature set. Login via **Pangolin SSO** only (one-time login in the app window, session via cookie); the access-token mode was dropped in 1.3.0 because the uikit WebSocket cannot carry custom headers from the WebView. The server URL is stored in EncryptedSharedPreferences, HTTPS-only, `allowBackup=false`.

- Current version: **1.3.0** (`versionCode 10`, minSdk 26 / Android 8.0+), needs server 1.0.0 behind Pangolin on port 5001
- Download the signed debug APK from [GitHub Releases](https://github.com/bkemmler/MyTasks/releases), uninstall any previous build first if the signature changed, then enter the server URL in the config screen
- Details (security, build in Android Studio): [`android/README.md`](android/README.md)

## Architecture

```
Browser / Android WebView → Pangolin (HTTPS) → http://server:5001/
         └── uikit web UI (WebSocket), same process as the API

Local only → http://127.0.0.1:5000/
         ├── FastAPI REST API (/api/v1/), health
         └── SSE (/api/v1/events)

Task pipeline → Local extraction (rule-based, ~1 ms)
              → Ollama HTTP as fallback when confidence is low (optional)

Worker (systemd) → Scheduler (summaries, recurring tasks)
                 → SQLite (WAL)
                 → Per-user SMTP → email delivery
```

## Recurring tasks

Recurring tasks are supported daily/weekly/monthly/yearly:
- Detected from text while capturing ("every monday", "daily", "every 2 weeks", "monthly on the 1st.")
- Editable per task in the detail view via a dropdown
- On completion, the next instance is created automatically
- Reopening a completed task (checkbox or undo) removes that next instance again, unless it was edited, completed or has subtasks

## Database

SQLite with WAL mode. Location: `/var/lib/tasks/tasks.db`. Schema migrations run automatically at startup (`init_db`).

## Logs

```bash
journalctl -u tasks-api -f
journalctl -u tasks-worker -f
```
