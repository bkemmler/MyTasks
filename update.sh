#!/usr/bin/env bash
set -euo pipefail

# ──────────────────────────────────────────────────────────────────────
# MyTasks — Update
# Aktualisiert Backend-Code (inkl. Web-UI), führt Migrationen aus,
# startet Dienste neu. Datenbank bleibt unberührt; seit 1.0.0 wird die
# API (Port 5000) auf 127.0.0.1 umgestellt, die Web-UI läuft auf 5001.
#
# Aufruf:  sudo ./update.sh
#          sudo ./update.sh --skip-migrations
#          sudo ./update.sh --bump patch   (Version +1, sonst kein Bump)
# ──────────────────────────────────────────────────────────────────────

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_ROOT="$SCRIPT_DIR"
BACKEND_DIR="$PROJECT_ROOT/backend"

APP_DIR="/opt/tasks"
DATA_DIR="/var/lib/tasks"
ETC_DIR="/etc/tasks"
SERVICE_USER="tasks"
SERVICE_GROUP="tasks"

DRY_RUN=false
SKIP_MIGRATIONS=false
BUMP="none"

usage() {
    cat <<EOF
Usage: $0 [optionen]
  --dry-run          Zeigt an, was passieren würde, ohne Änderungen
  --skip-migrations  DB-Migrationen überspringen
  --bump LEVEL       Versions-Schritt: patch, minor, major (Default: kein Bump)
  -h, --help         Diese Hilfe
EOF
    exit 1
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run)         DRY_RUN=true; shift ;;
        --skip-frontend)   echo "Hinweis: --skip-frontend ist seit 1.0.0 ohne Wirkung (kein Frontend-Build mehr)"; shift ;;
        --skip-migrations) SKIP_MIGRATIONS=true; shift ;;
        --bump)            BUMP="$2"; shift 2 ;;
        -h|--help)         usage ;;
        *) echo "Unbekannt: $1"; usage ;;
    esac
done

# Hilfsfunktion: Versions-String inkrementieren (SemVer)
bump_version() {
    local v="$1" level="$2"
    local major="${v%%.*}"
    local rest="${v#*.}"
    local minor="${rest%%.*}"
    local patch="${rest#*.}"
    case "$level" in
        major) major=$((major + 1)); minor=0; patch=0 ;;
        minor) minor=$((minor + 1)); patch=0 ;;
        patch) patch=$((patch + 1)) ;;
        *) echo "Unbekannter Bump-Level: $level"; return 1 ;;
    esac
    echo "${major}.${minor}.${patch}"
}

# Hilfsfunktion: Version in app/__init__.py schreiben
write_version() {
    local file="$1" version="$2"
    python3 -c "
import re, sys
from pathlib import Path

p = Path('$file')
text = p.read_text()
new = re.sub(
    r'__version__\s*=\s*[\"\\']([^\"\\']*)[\"\\']',
    '__version__ = \"$version\"',
    text,
    count=1,
)
if new == text:
    print('FEHLER: __version__ nicht gefunden in $file')
    sys.exit(1)
p.write_text(new)
print(f'  $file → $version')
"
}

[[ $EUID -eq 0 ]] || { echo "FEHLER: root-Rechte benötigt"; exit 1; }

log()   { printf '\033[1;34m%s\033[0m\n' "$1"; }
ok()    { printf '  \033[32m✅ %s\033[0m\n' "$1"; }
warn()  { printf '  \033[33m⚠  %s\033[0m\n' "$1"; }
fail()  { printf '  \033[31m❌ %s\033[0m\n' "$1"; exit 1; }

# ── 1. Pre-Check ─────────────────────────────────────────────────────
log "=== MyTasks Update ==="
[[ "$DRY_RUN" == "true" ]] && log "*** DRY RUN — keine Änderungen ***"

# Health vor Update
if curl -sf http://localhost:5000/api/v1/health >/dev/null 2>&1; then
    VERSION=$(curl -s http://localhost:5000/api/v1/health | python3 -c "import sys,json; print(json.load(sys.stdin).get('version','?'))" 2>/dev/null || echo "?")
    log "Aktuelle Version: $VERSION"
else
    warn "API antwortet nicht — Update läuft trotzdem."
    VERSION="?"
fi

# ── 1.1 Pre-Update-Backup ──────────────────────────────────────────
log "» Pre-Update-Backup..."
if [[ "$DRY_RUN" == "true" ]]; then
    log "  [DRY-RUN] würde DB-Backup erstellen"
else
    BACKUP_NAME="pre-update-$(date +%Y%m%d-%H%M%S).db"
    BACKUP_DIR="$DATA_DIR/backups/pre-update"
    mkdir -p "$BACKUP_DIR"
    chown "$SERVICE_USER":"$SERVICE_GROUP" "$BACKUP_DIR"

    if [[ -f "$DATA_DIR/tasks.db" ]]; then
        sqlite3 "$DATA_DIR/tasks.db" "VACUUM INTO '$BACKUP_DIR/$BACKUP_NAME'" 2>&1 || true
        chown "$SERVICE_USER":"$SERVICE_GROUP" "$BACKUP_DIR/$BACKUP_NAME" 2>/dev/null || true
        ok "Backup: $BACKUP_DIR/$BACKUP_NAME"
    else
        warn "Keine DB vorhanden — überspringe Backup"
    fi

    # Nur die letzten 3 Pre-Update-Backups behalten
    find "$BACKUP_DIR" -name "pre-update-*.db" -type f | sort -r | tail -n +4 | xargs -r rm -f
fi

# ── 2. Versions-Erhöhung (optional, --bump) ─────────────────────────
if [[ "$BUMP" == "none" ]]; then
    log "» Versions-Erhöhung übersprungen (Version wird via Git gepflegt)"
else
    log "» Versions-Erhöhung ($BUMP)..."
    CURRENT_VERSION=$(python3 -c "
import re, sys
try:
    text = open('$BACKEND_DIR/app/__init__.py').read()
    m = re.search(r'__version__\s*=\s*[\"\']([^\"\']+)[\"\']\s*$', text, re.M)
    print(m.group(1) if m else '0.0.0')
except FileNotFoundError:
    print('0.0.0')
" 2>/dev/null || echo "0.0.0")
    NEW_VERSION=$(bump_version "$CURRENT_VERSION" "$BUMP")
    log "  $CURRENT_VERSION → $NEW_VERSION"

    if [[ "$DRY_RUN" == "true" ]]; then
        log "  [DRY-RUN] würde app/__init__.py auf $NEW_VERSION setzen"
    else
        if [[ "$CURRENT_VERSION" == "0.0.0" ]]; then
            warn "  app/__init__.py nicht gefunden — überspringe Bump"
        else
            write_version "$BACKEND_DIR/app/__init__.py" "$NEW_VERSION"
        fi
    fi
fi

# ── 2. Backend-Code aktualisieren ───────────────────────────────────
log "» Backend-Code nach $APP_DIR/..."

if [[ "$DRY_RUN" == "true" ]]; then
    log "  [DRY-RUN] rsync $BACKEND_DIR/app/ → $APP_DIR/app/"
else
    rsync -a --delete "$BACKEND_DIR/app/" "$APP_DIR/app/"
    rsync -a --delete "$BACKEND_DIR/vendor/" "$APP_DIR/vendor/"
    cp -f "$BACKEND_DIR/pyproject.toml" "$APP_DIR/"
    cp -rf "$BACKEND_DIR/alembic" "$APP_DIR/"
    cp -f "$BACKEND_DIR/alembic.ini" "$APP_DIR/" 2>/dev/null || true
    cp -f "$BACKEND_DIR/deploy/backup.sh" "$APP_DIR/deploy/" 2>/dev/null || true
    ok "Backend-Code aktualisiert"
fi

# ── 3. Dependencies aktualisieren ───────────────────────────────────
log "» Python-Dependencies..."
if [[ "$DRY_RUN" == "true" ]]; then
    log "  [DRY-RUN] $APP_DIR/venv/bin/pip install -e $APP_DIR"
else
    sudo -u "$SERVICE_USER" "$APP_DIR/venv/bin/pip" install -e "$APP_DIR" -q 2>&1 | tail -3
    ok "Dependencies aktualisiert"
fi

# ── 3.5. Heuristische Bug-Fixes (idempotent) ─────────────────────────
# Fängt Installations-Bugs aus dem Installer ab, ohne manuelles Eingreifen.
# Jeder Fix prüft vorher, ob er nötig ist, und ist nicht-destruktiv.
log "» Heuristische Bug-Fixes prüfen..."

if [[ "$DRY_RUN" == "true" ]]; then
    log "  [DRY-RUN] Bug-Fixes würden geprüft"
else
    # Fix 1: Seit 1.0.0 ist die API (Port 5000) nur lokal; die Web-UI läuft auf 5001
    if grep -q "^TASKS_BIND_HOST=0\.0\.0\.0$" "$ETC_DIR/tasks.env" 2>/dev/null; then
        sed -i 's/^TASKS_BIND_HOST=0\.0\.0\.0$/TASKS_BIND_HOST=127.0.0.1/' "$ETC_DIR/tasks.env"
        ok "tasks.env: BIND_HOST auf 127.0.0.1 umgestellt"
    fi

    # Fix 2: systemd-Unit ebenso auf --host 127.0.0.1
    if grep -q -- "--host 0\.0\.0\.0" /etc/systemd/system/tasks-api.service 2>/dev/null; then
        sed -i 's/--host 0\.0\.0\.0/--host 127.0.0.1/' /etc/systemd/system/tasks-api.service
        systemctl daemon-reload
        ok "systemd: tasks-api.service --host auf 127.0.0.1 umgestellt"
    fi

    # Fix 2b: Alte React-Auslieferung entfernen (seit 1.0.0 ungenutzt)
    if [[ -d "$APP_DIR/static" ]]; then
        rm -rf "$APP_DIR/static"
        ok "Alte React-UI ($APP_DIR/static) entfernt"
    fi

    # Fix 2c: Nginx muss auf die Web-UI (5001, WebSocket) zeigen, nicht mehr auf die API
    if grep -q '127.0.0.1:5000' /etc/nginx/sites-available/kapture 2>/dev/null; then
        warn "Nginx zeigt noch auf :5000. Auf 127.0.0.1:5001 umstellen und WebSocket-Header ergänzen (siehe install.sh, Abschnitt 15)."
    fi

    # Fix 3: Fehlende Pflicht-Dependencies (dateparser, sse-starlette)
    for pkg in dateparser sse-starlette; do
        if ! sudo -u "$SERVICE_USER" "$APP_DIR/venv/bin/pip" show "$pkg" -q 2>/dev/null; then
            log "  Installiere fehlendes Paket: $pkg"
            sudo -u "$SERVICE_USER" "$APP_DIR/venv/bin/pip" install "$pkg" -q 2>&1 | tail -1
            ok "$pkg installiert"
        fi
    done

    # Fix 4: tasks.env Berechtigungen (tasks:tasks, 640, secret.key 600)
    if [[ -d "$ETC_DIR" ]]; then
        chown -R "$SERVICE_USER":"$SERVICE_GROUP" "$ETC_DIR"
        chmod 700 "$ETC_DIR"
        chmod 640 "$ETC_DIR/tasks.env" 2>/dev/null || true
        chmod 600 "$ETC_DIR/secret.key" 2>/dev/null || true
    fi

    # Fix 5: /opt/tasks Berechtigungen
    if [[ -d "$APP_DIR" ]]; then
        chown -R "$SERVICE_USER":"$SERVICE_GROUP" "$APP_DIR"
    fi
fi

# ── 5. DB-Migrationen ───────────────────────────────────────────────
if [[ "$SKIP_MIGRATIONS" == "true" ]]; then
    log "» DB-Migrationen übersprungen"
else
    log "» DB-Migrationen..."
    if [[ "$DRY_RUN" == "true" ]]; then
        log "  [DRY-RUN] alembic upgrade head"
    else
        if [[ -f "$APP_DIR/alembic.ini" ]]; then
            cd "$APP_DIR"
            sudo -u "$SERVICE_USER" env $(grep -v '^#' "$ETC_DIR/tasks.env" | xargs) \
                "$APP_DIR/venv/bin/alembic" -c "$APP_DIR/alembic.ini" upgrade head 2>&1 | tail -5
            cd "$PROJECT_ROOT"
            ok "Migrationen ausgeführt"
        else
            warn "Keine alembic.ini — überspringe"
        fi
    fi
fi

# ── 6. Berechtigungen ───────────────────────────────────────────────
if [[ "$DRY_RUN" != "true" ]]; then
    chown -R "$SERVICE_USER":"$SERVICE_USER" "$APP_DIR"
fi

# ── 7. Dienste neustarten ───────────────────────────────────────────
log "» Dienste neustarten..."
if [[ "$DRY_RUN" == "true" ]]; then
    log "  [DRY-RUN] systemctl restart tasks-api tasks-worker"
else
    systemctl restart tasks-api.service
    systemctl restart tasks-worker.service
    sleep 3
    ok "Dienste neugestartet"
fi

# ── 8. Post-Update Smoke-Test ───────────────────────────────────────
if [[ "$DRY_RUN" != "true" ]]; then
    log "» Post-Update-Test..."
    if curl -sf http://localhost:5000/api/v1/health >/dev/null 2>&1; then
        HEALTH=$(curl -s http://localhost:5000/api/v1/health)
        ok "API antwortet"
        echo "$HEALTH" | python3 -m json.tool | sed 's/^/    /'
    else
        fail "API antwortet NICHT — Logs: journalctl -u tasks-api -n 30"
    fi
    # Die Web-UI antwortet auf / mit einer Weiterleitung zur Anmeldung
    UI_CODE=$(curl -s -o /dev/null -w '%{http_code}' http://localhost:5001/ 2>/dev/null || true)
    if [[ "$UI_CODE" =~ ^(200|30[0-9])$ ]]; then
        ok "Web-UI antwortet auf :5001 (HTTP $UI_CODE)"
    else
        fail "Web-UI antwortet NICHT auf :5001 (HTTP ${UI_CODE:-keine Antwort}) — Logs: journalctl -u tasks-api -n 30"
    fi
    log "Pangolin-Ressource muss auf Port 5001 zeigen (WebSocket an); :5000 ist nur noch lokal."
fi

log "=== Update abgeschlossen ==="
