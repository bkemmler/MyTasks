# Framework gaps (uikit) found by tasky

uikit commit used: `8bf1c89` (0.21.0; first check: `ac8d53a`). Nothing here is rebuilt inside tasky; each gap lists the interim workaround.

**Still open: G8, G12, G16.** None of them blocks tasky; all are cosmetic or rarely used. uikit 0.11.0 closed G5, G13 and G15 (used since tasky 1.1.0). uikit 0.21.0 closed G3, G4, G6 and G7 (used since tasky 1.2.0) and G10, G11 and G14 (available, deliberately not used by tasky).

| # | Missing | Needed for | Urgency | Workaround for now |
|---|---|---|---|---|
| ~~G1~~ | ~~Per-connection/per-user state~~ Closed by package E1: top-level `me.` is per user with `users`/`user_header`; `notify`, `set_lang`, `refresh_rows`, `focus`, `download` inside a handler go to the caller only (README "Per-user state", protocol.md "Per-user state") | Each user's filters, detail pane, settings forms, language (`frontend/src/pages/Tasks.tsx:45-162`, `Settings.tsx:88-533`, `Layout.tsx:135-148`) | closed | — |
| ~~G2~~ | ~~Login against the app's own user DB, roles, proxy user~~ Closed by package E1: `App(users=check)` with `check(name, password) -> bool`, roles via `me.role` set in `on("uikit.connect")`, `user_header` for an authenticating proxy (README "Login option"). User management and own password change are the application's handlers on its own DB. | Login (`frontend/src/pages/Login.tsx:29-66`), admin-only parts (`App.tsx:49-52`, `Layout.tsx:150-192`), user admin (`Admin.tsx:64-176`) | closed | — |
| ~~G3~~ | ~~Deep links / URL per view~~ Closed by uikit 0.21.0: `app.link(**params)` and the event `uikit.link`, also through the login | Routes `/tasks/:view`, `/reports`, `/settings`, `/admin/*` and bookmarks (`frontend/src/App.tsx:27-52`), link from a report row to its task (`Reports.tsx:195-270`) | closed | — (used for views, tabs and tasks; report rows do not link) |
| ~~G4~~ | ~~Narrow-window behaviour of `split` and `table`~~ Closed by uikit 0.21.0: `split` stacks below 600 px, tables scroll sideways (schema `el_split`, column `width`) | Use on Android phones via the WebView wrapper (`android/…/MainActivity.kt:25-40`) | closed | — (tasky keeps the detail `dialog`; not verified in a browser at phone width) |
| ~~G5~~ | ~~Interactive cells in a table~~ Closed by uikit 0.11.0: column `edit: "checkbox"` with `on_edit`, `on_click` per column | Complete checkbox per row (`TaskRow.tsx:61-74`), prio cycle badge (`TaskRow.tsx:87-99`), review confirm (`TaskRow.tsx:119-127`), "reopen" in Reports (`Reports.tsx:195-270`), admin toggle badges (`Admin.tsx:134-176`); concept 9.4 "inline editierbar" | closed | — (used in the task list; Reports and admin table unchanged) |
| ~~G6~~ | ~~Input kind `color`~~ Closed by uikit 0.21.0 (schema `input.kind`) | Category colour picker (`Categories.tsx:29-73`) | closed | — |
| ~~G7~~ | ~~Free (hex) colours on table badges~~ Closed by uikit 0.21.0: column `badges` bound to a state map with hex colours | Category colour on chips and row border (`TaskRow.tsx:47-58`, `Tasks.tsx:258-288`), Ollama health dot (`Layout.tsx:116-131`) | closed | — (category badge in both tables; no coloured row border, health stays text) |
| G8 | Repeating elements generated from a list (no repeat element in the schema) | Category chip buttons with counts (`Tasks.tsx:258-288`) | low | Category `select` with counts in the option labels. |
| ~~G9~~ | ~~`visible` on menu items~~ Closed by package E1 (schema `menu_item.visible`, also table `context_menu`) | Admin entry for admins only (`Layout.tsx:150-192`) | closed | — |
| ~~G10~~ | ~~Enter-submits for multiline inputs~~ Closed by uikit 0.21.0: input `enter_submits` | Capture field Enter vs Shift+Enter toggle (`CaptureInput.tsx:13-21, 46-62, 94-101`) | closed | Not used: Ctrl+Enter stays the only way to send. |
| ~~G11~~ | ~~Install as app~~ Closed by uikit 0.21.0: web manifest when the app has an icon (no offline shell; the UI needs its server anyway) | Install as app, offline shell (`frontend/public/manifest.json`, `frontend/public/sw.js`) | closed | Not used: Android wrapper only. |
| G12 | Own HTTP routes with path parameters (`App.route` is exact path) | `/api/v1/tasks/{uuid}/…` if external clients use the API | low | Keep FastAPI for `/api/v1` next to uikit. |
| ~~G13~~ | ~~End a user's sessions at once with `users=check`~~ Closed by uikit 0.11.0: `app.logout(user)` | Admin deactivates or deletes a user, admin resets a password (`Admin.tsx:134-176`, backend `admin/users` reset-password) | closed | — (handlers still check that the user is active, for changes made through the API) |
| ~~G14~~ | ~~Shortcuts without modifier~~ Closed by uikit 0.21.0: `keys` accepts single letters, digits and `/` | Concept 9.3 keyboard use: `x` complete, `1`–`4` priority, `t` tomorrow, `/` search; advertised in `Tasks.tsx:302-304` but not implemented in tasky today | closed | Not used: toolbar buttons with `Alt+X`, `Alt+1`…`Alt+4`, `Alt+T` acting on the selected row. |
| ~~G15~~ | ~~Dialog width and textarea height~~ Closed by uikit 0.11.0: dialog `width`, input `rows` | Task detail dialog: long titles and the two-column grid are cramped (found in use after 1.0.0) | closed | — |
| G16 | `refresh_rows` for one user from outside a handler (no `user=`, unlike `set`) | The worker changed a task: only the owner's tables need to reload (`backend/app/ui/tasks.py` `follow_worker`) | low | Every open window reloads; each still gets only its own user's rows. |

## Mapping (covered by uikit)

| Project part (file:line) | uikit | Evidence | Native |
|---|---|---|---|
| Login with tasky's user DB (`Login.tsx:29-66`, `backend/app/routers` auth) | `App(users=check)`, check against `User` password hash | README "Own user database" | no (users is web only, `app.py` raises for native) |
| Admin role (`App.tsx:49-52`) | `me.role` set in `on("uikit.connect")`, `visible` on tabs/menu items, check in handlers | README "Per-user state" | n/a |
| Per-user filters, view, detail, settings forms | paths under `me.` | README "Per-user state"; protocol.md "Per-user state" | n/a |
| Task list per user | paged `table` whose row provider filters by `app.user`, or rows under `me.` | README Python library `rows`, `user` | n/a |
| Header nav Inbox/Review/All/Categories/Reports, Today-Tomorrow toggles (`Layout.tsx:65-114`) | `tabs` with empty `tab` children, `value` `{me.keep.view}` + `on_change`; toggles as `button` with bound `text` | schema `el_tabs`/`el_tab`; check tool ok on `.scratch/gapcheck.ui.json` | n/a |
| Admin sub-tabs (`Admin.tsx:12-32`) | `tabs`, `tab.visible` | schema `el_tab` (now native too) | n/a |
| User dropdown Settings/Admin/Logout (`Layout.tsx:150-192`) | `menu` with submenu, `{uikit.user}`, `visible` on Admin, `uikit.logout` | schema `menu_item.visible`; README Login option | n/a |
| Version badge (`Layout.tsx:132-134`) | `text` style `mono` | schema `el_text` | yes |
| Ollama health + 10 s poll (`Layout.tsx:116-131`, `queries.ts:134-138`) | `text` with `tooltip`, background thread `app.set` (shared path) | schema `el_text`; README Python library | yes (no colour, G7) |
| DE/EN switch (`Layout.tsx:135-148`) | `app.set_lang` inside the handler (caller only) | README Python library `set_lang` | n/a |
| Ctrl/Cmd+K capture modal, Escape (`Layout.tsx:31-44, 197-216`) | `dialog` + `button.shortcut` `Ctrl+K` + `app.focus` | schema `shortcut`, `el_dialog`; README "Dialogs close with Escape" | n/a |
| Capture textarea, counter, error (`CaptureInput.tsx:76-111`) | `input` kind `multiline`, `live`, `error`; counter as bound `text`; send button `Ctrl+Enter` | schema `el_input` | n/a |
| SSE live updates (`lib/sse.ts`) | worker → `app.set(…, user=)` / `refresh_rows` | protocol.md patch; README Python library | n/a |
| Filters: search, status, prio, category, sort, undated/completed (`Tasks.tsx:186-256`) | `input` `live`, `select`, `checkbox` bound to `me.filter.*` | schema `el_input`, `el_select`, `el_checkbox` | n/a |
| Task list (`Tasks.tsx:290-299`, `TaskRow.tsx`) | `table` with `row_key`, `selected`, `sortable`, `badges`, `on_select`, `on_activate`, `context_menu` | schema `el_table` | n/a |
| Undo for 4 s (`Tasks.tsx:64-75`, `TaskRow.tsx:100-110`) | `notify` (caller only) + `button` with `visible` on `me.undo` | README `notify`; schema `el_button` | n/a |
| Prio, recurrence, review, LLM pending badges (`TaskRow.tsx:87-135`) | `table.columns.badges` | schema `el_table` | n/a (click actions: G5) |
| Detail pane (`TaskRow.tsx:173-347`) | `split` or `dialog` with `column` card, `grid` columns 2, bound `input`/`select`, `button` | schema `el_split`, `el_grid`, `el_dialog` | n/a |
| Due date + time (`TaskRow.tsx:527-653`) | `input` kind `datetime`, +1/+2/+3 and ✕ as `button`s | schema `input.kind` | n/a |
| Summary time (`Settings.tsx:137-143`) | `input` kind `time`, `enabled` condition | schema `input.kind` | n/a |
| Notes saved on blur (`TaskRow.tsx:296-315`) | `input` multiline `on_change` | schema `el_input` | n/a |
| Subtasks (`TaskRow.tsx:316-321`) | `table` with done badge column | schema `el_table` | n/a |
| Raw text `<details>` (`TaskRow.tsx:322-329`) | `switch` + `text` `mono` with `visible` | schema `el_switch`, `el_text` | n/a |
| `confirm()` before delete (`TaskRow.tsx:340-347`, `Admin.tsx:134-176`, `Categories.tsx:50-73`, `Settings.tsx:239`) | `dialog` with danger `button` `default` | schema `el_button`, `el_dialog` | n/a |
| Reports stat tiles, red overdue (`Reports.tsx:118-129, 283-302`) | `stat` in `grid` columns 5, `variant` `{me.stats.overdue_variant}` | schema `el_stat.variant` | n/a |
| Open/completed toggle, search, status, days (`Reports.tsx:132-165`) | `tabs` or `select`, `input` `live` | schema | n/a |
| Report table, column only in completed view (`Reports.tsx:195-278`) | `table` with `columns.visible` condition | schema `el_table` | n/a |
| CSV/JSON export (`Reports.tsx:94-112, 176-186`) | `app.download` (caller only) | README Python library `download` | n/a |
| Profile, LLM, mail settings forms (`Settings.tsx:88-533`) | `column` card, `input`, `select`, `checkbox`, `enabled`/`visible`, `button` `validate`, `notify` | schema; README | n/a |
| Email address field (`Settings.tsx:107`) | `input` with `pattern` | schema `el_input` | n/a |
| Passwords: SMTP, new user, own password (`Settings.tsx:482`, `Admin.tsx:64-98`) | `input` `secret` | schema `input.secret` | n/a |
| Admin system info (`Admin.tsx:178-213`) | `grid` of `text`/`stat` | schema | n/a |
| Summary preview in new window (`Admin.tsx:244-275, 306-313`) | `app.route` serving the HTML + `embed`, or `richtext` | README `route`; schema `el_embed` | n/a |
| Health endpoint | `app.route(..., public=True)` | README `route` | n/a |
| TLS | `tls` option, or TLS at Pangolin | README Login option | n/a |

Hints (how tasky would use uikit, not gaps):
- tasky is web only; `users`/`user_header` refuse the native renderer, so the Native column is "n/a" for anything per user.
- Android token mode injects `P-Access-Token` headers into fetch/XHR/EventSource (`android/…/inject.js`); the uikit WebSocket cannot carry them. Decision: Android uses Pangolin SSO mode only; to be confirmed by a test behind Pangolin.
- `Reports.tsx` links to `/tasks/{uuid}`, which `App.tsx:36-38` treats as a view name: broken in tasky itself.
- Hiding a button or menu entry is no access control: admin handlers check `app.get("me.role")` (README "Per-user state").
- Per-user state stays in memory until restart, except what `app.keep` writes to a file (tasky: view, sorting, column widths under `me.keep`). The language stays in tasky's DB, because the mails need it too.
