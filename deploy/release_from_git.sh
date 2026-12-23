#!/usr/bin/env bash
# Deploy or roll back Xiaodan voice assistant on the Linux cloud host from a clean Git mirror.
# Keeps /opt/xiaodan/shared/{.env,data,logs} decoupled from release code directories.
set -euo pipefail

BASE_DIR="${BASE_DIR:-/opt/xiaodan}"
REPO_DIR="${REPO_DIR:-${BASE_DIR}/repo}"
REPO_URL="${REPO_URL:-https://gitee.com/ryan406/xiaoyuan.git}"
SERVICE_NAME="${SERVICE_NAME:-xiaodan}"
APP_USER="${APP_USER:-voice-assistant}"
APP_GROUP="${APP_GROUP:-voice-assistant}"
REF="${REF:-main}"
KEEP_RELEASES="${KEEP_RELEASES:-2}"
KEEP_BACKUPS="${KEEP_BACKUPS:-10}"
ACCESS_ENV_FILE="${ACCESS_ENV_FILE:-/etc/xiaodan/access.env}"
PIP_SYNC="auto"
ROLLBACK_TARGET=""
NO_FETCH=0
DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: release_from_git.sh [options]
  --ref <branch|tag|sha>     Git ref to deploy (default: main)
  --repo-dir <path>          Git mirror directory (default: /opt/xiaodan/repo)
  --base-dir <path>          Install root containing releases/shared/current (default: /opt/xiaodan)
  --service <name>           systemd unit name to restart (default: xiaodan)
  --pip-sync                 Force running pip install -r requirements.txt
  --no-pip-sync              Skip pip install check
  --no-fetch                 Skip git fetch and deploy directly from local mirror ref
  --rollback <release-name>  Switch current symlink to an existing release dir and restart
  --keep <N>                 Keep latest N releases during pruning (default: 2)
  --dry-run                  Print actions without making changes
  -h, --help                 Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --ref) REF="$2"; shift 2 ;;
    --repo-dir) REPO_DIR="$2"; shift 2 ;;
    --base-dir) BASE_DIR="$2"; shift 2 ;;
    --service) SERVICE_NAME="$2"; shift 2 ;;
    --pip-sync) PIP_SYNC="always"; shift ;;
    --no-pip-sync) PIP_SYNC="never"; shift ;;
    --no-fetch) NO_FETCH=1; shift ;;
    --rollback) ROLLBACK_TARGET="$2"; shift 2 ;;
    --keep) KEEP_RELEASES="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage; exit 2 ;;
  esac
done

log() { printf '[deploy] %s\n' "$*"; }
run() {
  if [[ "$DRY_RUN" -eq 1 ]]; then
    printf '[dry-run] %s\n' "$*"
  else
    eval "$@"
  fi
}

RELEASES_DIR="${BASE_DIR}/releases"
SHARED_DIR="${BASE_DIR}/shared"
BACKUPS_DIR="${SHARED_DIR}/backups"
VENV_DIR="${BASE_DIR}/.venv"
CACHE_DIR="${BASE_DIR}/.cache"
CURRENT_LINK="${BASE_DIR}/current"

resolve_python() {
  if [[ -x "${VENV_DIR}/bin/python" ]]; then
    printf '%s' "${VENV_DIR}/bin/python"
  elif command -v python3 >/dev/null 2>&1; then
    command -v python3
  else
    return 1
  fi
}

read_release_commit() {
  local rel_dir="$1"
  local meta_file="${rel_dir}/release.json"
  [[ -r "$meta_file" ]] || return 1
  local pybin=""
  if pybin="$(resolve_python 2>/dev/null)"; then
    "$pybin" - "$meta_file" <<'PY' 2>/dev/null || return 1
import json, sys
with open(sys.argv[1], "r", encoding="utf-8") as fh:
    data = json.load(fh)
val = str(data.get("commit") or "").strip()
if val:
    print(val)
PY
    return 0
  fi
  sed -nE 's/.*"commit"[[:space:]]*:[[:space:]]*"([^"]+)".*/\1/p' "$meta_file" | head -n 1
}

backup_sqlite_dbs() {
  local label="$1"
  local data_dir="${SHARED_DIR}/data"
  if [[ "$DRY_RUN" -eq 1 ]]; then
    log "[dry-run] snapshot SQLite databases from ${data_dir} to ${BACKUPS_DIR}/${label}"
    return 0
  fi
  if [[ ! -d "$data_dir" ]]; then
    log "WARN: data directory ${data_dir} does not exist; skipping DB snapshot."
    return 0
  fi
  local backup_target="${BACKUPS_DIR}/${label}"
  mkdir -p "${BACKUPS_DIR}" "${backup_target}"
  chmod 700 "${BACKUPS_DIR}" "${backup_target}"
  local pybin=""
  pybin="$(resolve_python 2>/dev/null || true)"
  if [[ -n "$pybin" ]]; then
    "$pybin" - "$data_dir" "$backup_target" <<'PY'
import os
import shutil
import sqlite3
import sys
from pathlib import Path

src_root = Path(sys.argv[1])
dst_root = Path(sys.argv[2])
count = 0
for dirpath, _, filenames in os.walk(src_root):
    rel_dir = Path(dirpath).relative_to(src_root)
    if len(rel_dir.parts) > 2:
        continue
    for fname in sorted(filenames):
        if not (fname.endswith(".sqlite3") or fname.endswith(".db")):
            continue
        src = Path(dirpath) / fname
        dst = dst_root / rel_dir / fname
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            src_conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=5.0)
        except sqlite3.Error:
            src_conn = sqlite3.connect(str(src), timeout=5.0)
        try:
            dst_conn = sqlite3.connect(str(dst))
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
        finally:
            src_conn.close()
        count += 1
print(f"[deploy] Snapshotted {count} SQLite database(s) to {dst_root}")
PY
  else
    log "ERROR: Python sqlite3 online backup unavailable; refusing to raw-copy active WAL SQLite files."
    return 1
  fi
  if [[ "$(id -u)" -eq 0 ]]; then
    chown -R "${APP_USER}:${APP_GROUP}" "${backup_target}"
  fi
  if [[ "$KEEP_BACKUPS" =~ ^[0-9]+$ && "$KEEP_BACKUPS" -gt 0 ]]; then
    local old_backups
    old_backups="$(ls -1dt "${BACKUPS_DIR}"/*/ 2>/dev/null | xargs -r -n1 basename || true)"
    local bcount=0
    local bname
    for bname in $old_backups; do
      bcount=$((bcount + 1))
      if [[ "$bcount" -gt "$KEEP_BACKUPS" ]]; then
        log "Pruning old DB snapshot: ${bname}"
        rm -rf "${BACKUPS_DIR:?}/${bname}"
      fi
    done
  fi
}

read_env_value() {
  local file="$1"
  local key="$2"
  [[ -r "$file" ]] || return 1
  local line
  line="$(grep -E "^[[:space:]]*(export[[:space:]]+)?${key}=" "$file" 2>/dev/null | tail -n 1 || true)"
  [[ -n "$line" ]] || return 1
  local val="${line#*=}"
  val="${val%$'\r'}"
  # Strip optional matching surrounding single or double quotes
  if [[ "$val" == \"*\" && "$val" == *\" ]]; then
    val="${val#\"}"
    val="${val%\"}"
  elif [[ "$val" == \'*\' && "$val" == *\' ]]; then
    val="${val#\'}"
    val="${val%\'}"
  fi
  printf '%s' "$val"
}

verify_ready_payload() {
  local payload="$1"
  local expected_commit="${2:-}"
  local pybin=""
  pybin="$(resolve_python 2>/dev/null || true)"
  if [[ -z "$pybin" ]]; then
    echo "python unavailable to verify /internal/ready JSON payload" >&2
    return 1
  fi
  "$pybin" - "$payload" "$expected_commit" <<'PY'
import json
import sys

raw = sys.argv[1]
expected_commit = sys.argv[2].strip()
try:
    data = json.loads(raw)
except Exception as exc:
    print(f"invalid JSON: {exc}", file=sys.stderr)
    raise SystemExit(1)

if not isinstance(data, dict):
    print("payload is not a JSON object", file=sys.stderr)
    raise SystemExit(1)

if data.get("ready") is False:
    print(f"ready=false: {data}", file=sys.stderr)
    raise SystemExit(1)

if data.get("db_writable") is not True:
    print(f"db_writable is not true: {data.get('db_writable')!r}", file=sys.stderr)
    raise SystemExit(1)

if data.get("device_gateway_ok") is not True:
    print(f"device_gateway_ok is not true: {data.get('device_gateway_ok')!r}", file=sys.stderr)
    raise SystemExit(1)

if expected_commit:
    got_commit = str(data.get("git_commit") or "").strip()
    if len(got_commit) < 7 or not (
        got_commit == expected_commit
        or expected_commit.startswith(got_commit)
        or got_commit.startswith(expected_commit)
    ):
        print(
            f"git_commit mismatch: got={got_commit!r} expected={expected_commit!r}",
            file=sys.stderr,
        )
        raise SystemExit(1)
PY
}

wait_for_ready() {
  local expected_commit="${1:-}"
  local allow_legacy_health="${2:-0}"
  local attempts=20
  local i=1
  if ! command -v curl >/dev/null 2>&1; then
    log "ERROR: curl is required to verify /internal/ready."
    return 1
  fi
  local port="${AI_ADMIN_PORT:-}"
  local token="${AI_ADMIN_PROXY_TOKEN:-}"
  local env_file
  # Load .env first, then /etc/xiaodan/access.env (systemd EnvironmentFile takes precedence over .env).
  for env_file in "${SHARED_DIR}/.env" "${ACCESS_ENV_FILE}"; do
    if [[ -r "$env_file" ]]; then
      local v
      v="$(read_env_value "$env_file" "AI_ADMIN_PORT" || true)"
      [[ -n "$v" ]] && port="$v"
      v="$(read_env_value "$env_file" "AI_ADMIN_PROXY_TOKEN" || true)"
      [[ -n "$v" ]] && token="$v"
    fi
  done
  # Caller-exported env vars still win if explicitly provided
  [[ -n "${AI_ADMIN_PORT:-}" ]] && port="${AI_ADMIN_PORT}"
  [[ -n "${AI_ADMIN_PROXY_TOKEN:-}" ]] && token="${AI_ADMIN_PROXY_TOKEN}"
  port="${port:-8000}"

  local last_err="service not active"
  while [[ $i -le $attempts ]]; do
    if systemctl is-active --quiet "${SERVICE_NAME}.service"; then
      local resp=""
      local http_code=""
      local body=""
      if [[ -n "$token" ]]; then
        resp="$(printf 'header = "X-Assistant-Admin: %s"\n' "$token" \
          | curl -sS --max-time 2 -w '\n%{http_code}' -K - "http://127.0.0.1:${port}/internal/ready" 2>/dev/null || true)"
      else
        resp="$(curl -sS --max-time 2 -w '\n%{http_code}' "http://127.0.0.1:${port}/internal/ready" 2>/dev/null || true)"
      fi
      http_code="${resp##*$'\n'}"
      body="${resp%$'\n'*}"
      if [[ "$http_code" == "200" ]]; then
        if last_err="$(verify_ready_payload "$body" "$expected_commit" 2>&1)"; then
          return 0
        fi
      elif [[ "$allow_legacy_health" -eq 1 && ( "$http_code" == "404" || "$http_code" == "401" ) ]]; then
        # Rollback target may be a pre-v0.2.0 release without /internal/ready (404, or 401 behind passcode gate);
        # verify /health instead.
        if [[ -n "$token" ]]; then
          if printf 'header = "X-Assistant-Admin: %s"\n' "$token" \
            | curl -fsS --max-time 2 -K - "http://127.0.0.1:${port}/health" >/dev/null 2>&1; then
            log "Rollback target has no /internal/ready (${http_code}); legacy /health OK."
            return 0
          fi
        elif curl -fsS --max-time 2 "http://127.0.0.1:${port}/health" >/dev/null 2>&1; then
          log "Rollback target has no /internal/ready (${http_code}); legacy /health OK."
          return 0
        fi
        last_err="legacy /health check failed after /internal/ready returned ${http_code}"
      else
        last_err="GET http://127.0.0.1:${port}/internal/ready returned HTTP ${http_code:-<connection error>}"
      fi
    else
      last_err="${SERVICE_NAME}.service is not active"
    fi
    sleep 1
    i=$((i + 1))
  done
  log "ERROR: /internal/ready check did not pass after ${attempts}s: ${last_err}"
  return 1
}

switch_and_restart() {
  local target_dir="$1"
  local allow_rollback="${2:-1}"
  local expected_commit="${3:-}"
  local allow_legacy_health="${4:-0}"
  if [[ "$allow_rollback" -eq 0 ]]; then
    allow_legacy_health=1
  fi
  local prev_dir=""
  if [[ -L "$CURRENT_LINK" ]]; then
    prev_dir="$(readlink -f "$CURRENT_LINK" || true)"
  fi
  local tmp_link="${BASE_DIR}/.current.next.$$"
  if [[ "$DRY_RUN" -eq 1 ]]; then
    log "[dry-run] switch ${CURRENT_LINK} -> ${target_dir} and restart ${SERVICE_NAME} (expected_commit=${expected_commit:-<none>})"
    return 0
  fi
  ln -sfn "$target_dir" "$tmp_link"
  mv -Tf "$tmp_link" "$CURRENT_LINK"
  log "current -> $(readlink -f "$CURRENT_LINK")"
  if command -v systemctl >/dev/null 2>&1 && systemctl list-unit-files "${SERVICE_NAME}.service" --no-legend 2>/dev/null | grep -q "${SERVICE_NAME}"; then
    local restart_ok=0
    if systemctl restart "${SERVICE_NAME}.service"; then
      restart_ok=1
    else
      log "ERROR: systemctl restart ${SERVICE_NAME}.service returned non-zero!"
    fi
    if [[ "$restart_ok" -eq 1 ]] && wait_for_ready "$expected_commit" "$allow_legacy_health"; then
      log "Restarted ${SERVICE_NAME}.service cleanly (/internal/ready OK)."
    else
      log "ERROR: ${SERVICE_NAME}.service failed restart or /internal/ready verification!"
      if [[ "$allow_rollback" -eq 1 && -n "$prev_dir" && -d "$prev_dir" && "$prev_dir" != "$target_dir" ]]; then
        log "Auto-rolling back to previous release: ${prev_dir}"
        local prev_commit=""
        prev_commit="$(read_release_commit "$prev_dir" || true)"
        switch_and_restart "$prev_dir" 0 "$prev_commit" || true
      fi
      exit 1
    fi
  else
    log "WARN: ${SERVICE_NAME}.service not found under systemd; restart service manually."
  fi
}

if [[ -n "$ROLLBACK_TARGET" ]]; then
  target="${RELEASES_DIR}/${ROLLBACK_TARGET}"
  [[ -d "$target" ]] || { echo "Rollback release not found: $target" >&2; exit 1; }
  log "Rolling back to ${ROLLBACK_TARGET}..."
  backup_sqlite_dbs "pre-rollback-${ROLLBACK_TARGET}-$(date +%Y%m%d-%H%M%S)"
  target_commit="$(read_release_commit "$target" || true)"
  switch_and_restart "$target" 1 "$target_commit" 1
  exit 0
fi

for req in git tar; do
  command -v "$req" >/dev/null 2>&1 || { echo "Missing required command: $req" >&2; exit 1; }
done

if [[ ! -f "${SHARED_DIR}/.env" ]]; then
  if [[ "$DRY_RUN" -eq 1 ]]; then
    log "[dry-run] WARN: ${SHARED_DIR}/.env not present locally"
  else
    echo "Missing ${SHARED_DIR}/.env; initialize shared runtime first." >&2
    exit 1
  fi
fi
if [[ "$DRY_RUN" -eq 0 ]]; then
  mkdir -p "${RELEASES_DIR}" "${SHARED_DIR}/data" "${SHARED_DIR}/logs" "${SHARED_DIR}/models" "${CACHE_DIR}"
fi

if [[ ! -d "${REPO_DIR}/.git" && ! -f "${REPO_DIR}/HEAD" ]]; then
  log "Cloning bare mirror repository into ${REPO_DIR}..."
  run "git clone --bare '${REPO_URL}' '${REPO_DIR}'"
fi

fetch_with_retry() {
  local attempt=1
  local max_attempts=3
  while [[ $attempt -le $max_attempts ]]; do
    if "$@"; then
      return 0
    fi
    if [[ $attempt -lt $max_attempts ]]; then
      log "WARN: fetch attempt ${attempt}/${max_attempts} failed, retrying in 2s..."
      sleep 2
    fi
    attempt=$((attempt + 1))
  done
  return 1
}

if [[ "$NO_FETCH" -eq 1 ]]; then
  log "Skipping fetch (--no-fetch) in ${REPO_DIR} (ref=${REF})..."
else
  log "Fetching updates in ${REPO_DIR} (ref=${REF})..."
fi
if [[ "$DRY_RUN" -eq 0 ]]; then
  IS_BARE="$(git -C "${REPO_DIR}" rev-parse --is-bare-repository)"
  if [[ "$IS_BARE" == "true" ]]; then
    if [[ "$NO_FETCH" -eq 0 ]]; then
      fetch_with_retry git -C "${REPO_DIR}" fetch --prune origin '+refs/heads/*:refs/heads/*' '+refs/tags/*:refs/tags/*'
    fi
    TARGET_COMMIT="$(git -C "${REPO_DIR}" rev-parse "${REF}")"
  else
    if [[ -n "$(git -C "${REPO_DIR}" status --porcelain)" ]]; then
      echo "Refusing deploy: ${REPO_DIR} has dirty working tree changes." >&2
      exit 1
    fi
    if [[ "$NO_FETCH" -eq 0 ]]; then
      fetch_with_retry git -C "${REPO_DIR}" fetch --prune origin
    fi
    if git -C "${REPO_DIR}" show-ref --verify --quiet "refs/remotes/origin/${REF}"; then
      TARGET_COMMIT="$(git -C "${REPO_DIR}" rev-parse "refs/remotes/origin/${REF}")"
    else
      TARGET_COMMIT="$(git -C "${REPO_DIR}" rev-parse "${REF}")"
    fi
  fi
  SHORT_SHA="$(git -C "${REPO_DIR}" rev-parse --short=7 "${TARGET_COMMIT}")"
  RELEASE_NAME="${SHORT_SHA}-$(date +%Y%m%d-%H%M%S)"
  RELEASE_DIR="${RELEASES_DIR}/${RELEASE_NAME}"
else
  TARGET_COMMIT="HEAD"
  SHORT_SHA="dryrun"
  RELEASE_NAME="dryrun-$(date +%Y%m%d-%H%M%S)"
  RELEASE_DIR="${RELEASES_DIR}/${RELEASE_NAME}"
fi

log "Exporting ${SHORT_SHA} (${TARGET_COMMIT}) to ${RELEASE_DIR}..."
if [[ "$DRY_RUN" -eq 0 ]]; then
  mkdir -p "${RELEASE_DIR}"
  git -C "${REPO_DIR}" archive --format=tar "${TARGET_COMMIT}" -- \
    backend deploy requirements.txt .env.example third_party scripts/speech_worker.py \
    | tar -xf - -C "${RELEASE_DIR}"

  ln -sfn "${SHARED_DIR}/.env" "${RELEASE_DIR}/.env"
  ln -sfn "${SHARED_DIR}/data" "${RELEASE_DIR}/data"
  ln -sfn "${SHARED_DIR}/logs" "${RELEASE_DIR}/logs"
  ln -sfn "${SHARED_DIR}/models" "${RELEASE_DIR}/models"
  ln -sfn "${CACHE_DIR}" "${RELEASE_DIR}/.cache"

  cat >"${RELEASE_DIR}/release.json" <<EOF
{
  "commit": "${TARGET_COMMIT}",
  "short_sha": "${SHORT_SHA}",
  "ref": "${REF}",
  "release": "${RELEASE_NAME}",
  "deployed_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
}
EOF

  chown -R "${APP_USER}:${APP_GROUP}" "${RELEASE_DIR}"
  chown -h "${APP_USER}:${APP_GROUP}" \
    "${RELEASE_DIR}/.env" "${RELEASE_DIR}/data" "${RELEASE_DIR}/logs" "${RELEASE_DIR}/models" "${RELEASE_DIR}/.cache"
fi

need_pip=0
if [[ "$PIP_SYNC" == "always" ]]; then
  need_pip=1
elif [[ "$PIP_SYNC" == "auto" && "$DRY_RUN" -eq 0 ]]; then
  if [[ ! -x "${VENV_DIR}/bin/python" ]]; then
    need_pip=1
  elif [[ ! -f "${CURRENT_LINK}/requirements.txt" ]] || ! cmp -s "${CURRENT_LINK}/requirements.txt" "${RELEASE_DIR}/requirements.txt"; then
    need_pip=1
  fi
fi

if [[ "$need_pip" -eq 1 && -x "${VENV_DIR}/bin/pip" ]]; then
  log "Syncing Python dependencies into ${VENV_DIR}..."
  if [[ "$DRY_RUN" -eq 0 ]]; then
    PIP_CACHE_DIR="${CACHE_DIR}/pip" "${VENV_DIR}/bin/pip" install -r "${RELEASE_DIR}/requirements.txt"
  fi
fi

backup_sqlite_dbs "pre-${RELEASE_NAME}"
switch_and_restart "${RELEASE_DIR}" 1 "${TARGET_COMMIT}"

if [[ "$DRY_RUN" -eq 0 && "$KEEP_RELEASES" =~ ^[0-9]+$ && "$KEEP_RELEASES" -gt 0 ]]; then
  active_name="$(basename "$(readlink -f "$CURRENT_LINK")")"
  old_releases="$(ls -1dt "${RELEASES_DIR}"/*/ 2>/dev/null | xargs -r -n1 basename || true)"
  count=0
  for name in $old_releases; do
    [[ "$name" == "$active_name" ]] && continue
    # Keep existing pre-git bd639a9 backups untouched unless manually removed; prune git-timestamped ones beyond KEEP_RELEASES.
    if [[ "$name" =~ ^[0-9a-f]{7}-[0-9]{8}-[0-9]{6}$ ]]; then
      count=$((count + 1))
      if [[ "$count" -ge "$KEEP_RELEASES" ]]; then
        log "Pruning old release: ${name}"
        rm -rf "${RELEASES_DIR:?}/${name}"
      fi
    fi
  done
fi

log "Deployment complete: ${RELEASE_NAME}"
