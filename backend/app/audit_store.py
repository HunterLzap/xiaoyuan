import json
import re
import sqlite3
from contextlib import closing, suppress
from datetime import datetime, timezone
from pathlib import Path

KB_SURFACES = ("kb_search",)
TOOL_SURFACES = ("tool_call",)


class FilterRequired(Exception):
    pass


class CountMismatch(Exception):
    def __init__(self, count):
        self.count = count
        super().__init__("matched record count changed")
SENSITIVE_KEY = re.compile(r"authorization|cookie|password|passwd|token|secret|api[-_]?key|credential", re.I)
_PATTERNS = (
    re.compile(r"(?i)sk-[a-z0-9_-]{8,}"),
    re.compile(r"(?i)(?:bearer|basic)\s+[A-Za-z0-9._~+/=-]+"),
    re.compile(r"(?i)((?:api[_-]?key|access[_-]?key|secret|token|password|passwd)\s*[:=]\s*)([^\s,;\"'&]+)"),
    re.compile(r'''(?i)((?:["'])(?:api[_-]?key|access[_-]?key|secret|token|password|passwd)(?:["'])\s*:\s*)(["'])(.*?)(\2)'''),
)


def _normalize_time(value, end=False):
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        text = text + ("T23:59:59.999999+00:00" if end else "T00:00:00+00:00")
    return text


def _redact_text(text, secrets=()):
    for secret in sorted(set(value for value in secrets if value), key=len, reverse=True):
        text = text.replace(secret, "[已隐藏]")
        encoded = json.dumps(secret)[1:-1]
        if encoded != secret:
            text = text.replace(encoded, "[已隐藏]")
    for pattern in _PATTERNS:
        if pattern.groups >= 1:
            text = pattern.sub(lambda match: match.group(1) + '"[已隐藏]"', text)
        else:
            text = pattern.sub("[已隐藏]", text)
    return text


def redact_value(value, secrets=()):
    if isinstance(value, dict):
        if isinstance(value.get("key"), str) and (value.get("secret") or SENSITIVE_KEY.search(value["key"])):
            return {key: "[已隐藏]" if key == "value" else redact_value(val, secrets) for key, val in value.items()}
        if isinstance(value.get("name"), str) and SENSITIVE_KEY.search(value["name"]):
            return {key: "[已隐藏]" if key == "value" else redact_value(val, secrets) for key, val in value.items()}
        return {key: "[已隐藏]" if SENSITIVE_KEY.search(str(key)) and val is not None
                else redact_value(val, secrets) for key, val in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_value(item, secrets) for item in value]
    if isinstance(value, str):
        if value[:1] in ("{", "["):
            try:
                parsed = json.loads(value)
                return json.dumps(redact_value(parsed, secrets), ensure_ascii=False)
            except (ValueError, TypeError, RecursionError):
                pass
        return _redact_text(value, secrets)
    return value


def redact_summary(text):
    return redact_value((text or "").strip())


class AuditStore:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self._initialized_path: Path | None = None

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        needs_schema = self._initialized_path != self.db_path or not self.db_path.exists()
        connection = sqlite3.connect(self.db_path, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA busy_timeout=10000;")
            if needs_schema:
                self._init_schema(connection)
                self._initialized_path = self.db_path
        except Exception:
            connection.close()
            raise
        return connection

    def _init_schema(self, connection: sqlite3.Connection) -> None:
        connection.executescript("""
                CREATE TABLE IF NOT EXISTS kb_audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, surface TEXT NOT NULL,
                    session_id TEXT, query_summary TEXT NOT NULL DEFAULT '', tool_name TEXT,
                    permission TEXT, hit INTEGER NOT NULL DEFAULT 0, top_k INTEGER NOT NULL DEFAULT 0,
                    sources TEXT NOT NULL DEFAULT '[]', elapsed_ms INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'ok', error_code TEXT
                );
                CREATE INDEX IF NOT EXISTS kb_audit_surface ON kb_audit(surface,id DESC);
                CREATE TABLE IF NOT EXISTS kb_audit_details (
                    audit_id INTEGER PRIMARY KEY, question TEXT, answer TEXT, correct_answer TEXT,
                    answer_type TEXT NOT NULL, snapshots TEXT NOT NULL, calls TEXT NOT NULL,
                    parse_errors TEXT NOT NULL, turn_id TEXT, call_id TEXT, source TEXT
                );
                CREATE TABLE IF NOT EXISTS turn_traces (
                    trace_id TEXT PRIMARY KEY, ts TEXT NOT NULL, session_id TEXT,
                    source TEXT NOT NULL, voice_mode TEXT NOT NULL, provider TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '', asr_provider TEXT, tts_provider TEXT,
                    user_text TEXT, reply_text TEXT, status TEXT NOT NULL,
                    audio_status TEXT, error_code TEXT, elapsed_ms INTEGER NOT NULL DEFAULT 0,
                    first_audio_ms INTEGER, prompt_tokens INTEGER, completion_tokens INTEGER,
                    total_tokens INTEGER, estimated_cost TEXT, currency TEXT,
                    tool_calls TEXT NOT NULL DEFAULT '[]'
                );
                CREATE INDEX IF NOT EXISTS idx_turn_traces_ts ON turn_traces(ts DESC);
                CREATE INDEX IF NOT EXISTS idx_audit_details_turn ON kb_audit_details(turn_id);
            """)
        with suppress(sqlite3.OperationalError):
            connection.execute("PRAGMA journal_mode=WAL;")

    def record(self, surface, *, session_id=None, query_summary="", tool_name=None,
               permission=None, hit=False, top_k=0, sources=None, elapsed_ms=0,
               status="ok", error_code=None, question=None, answer=None,
               snapshots=None, calls=None, parse_errors=None, turn_id=None, call_id=None,
               source="manual", secrets=(), answer_type=None):
        safe = redact_value({"summary": query_summary, "question": question, "answer": answer,
                             "sources": sources or [], "snapshots": snapshots or [],
                             "calls": calls or [], "parse_errors": parse_errors or []}, secrets)
        with closing(self._connect()) as connection, connection:
            cursor = connection.execute("""INSERT INTO kb_audit
                (ts,surface,session_id,query_summary,tool_name,permission,hit,top_k,sources,elapsed_ms,status,error_code)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (datetime.now(timezone.utc).isoformat(), surface, str(session_id) if session_id else None,
                 safe["summary"][:200], tool_name, permission, int(bool(hit)), top_k,
                 json.dumps(safe["sources"], ensure_ascii=False), int(elapsed_ms), status, error_code))
            audit_id = cursor.lastrowid
            answer_type = answer_type or ("retrieval_only" if surface == "kb_search" else "tool_only" if surface == "tool_call" else "parse_diagnostic")
            connection.execute("INSERT INTO kb_audit_details VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (audit_id, safe["question"][:4000] if safe["question"] is not None else None,
                 safe["answer"][:32000] if safe["answer"] is not None else None, None, answer_type,
                 json.dumps(safe["snapshots"], ensure_ascii=False), json.dumps(safe["calls"], ensure_ascii=False),
                 json.dumps(safe["parse_errors"], ensure_ascii=False), str(turn_id) if turn_id else None, call_id, source))
        return audit_id

    @staticmethod
    def _public(row):
        item = dict(row)
        item["hit"] = bool(item["hit"])
        item["sources"] = json.loads(item.get("sources") or "[]")
        item["evaluation_score"] = None
        return item

    @staticmethod
    def _filter_parts(surfaces, q="", answer_type=None, status=None,
                      tool_name=None, since=None, until=None, kb_only=False):
        clauses = ["a.surface IN (" + ",".join("?" for _ in surfaces) + ")"]
        params = list(surfaces)
        needle = (q or "").strip()
        if needle:
            escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like = "%" + escaped + "%"
            clauses.append("(a.query_summary LIKE ? ESCAPE '\\' OR a.tool_name LIKE ? ESCAPE '\\'"
                           " OR d.question LIKE ? ESCAPE '\\' OR d.answer LIKE ? ESCAPE '\\')")
            params += [like, like, like, like]
        if answer_type:
            clauses.append("d.answer_type = ?")
            params.append(answer_type)
        elif kb_only:
            clauses.append("(d.answer_type IN ('rag', 'retrieval_only')"
                           " OR (d.snapshots IS NOT NULL AND d.snapshots != '[]' AND d.snapshots != ''))")
        if status:
            clauses.append("a.status = ?")
            params.append(status)
        if tool_name:
            clauses.append("a.tool_name = ?")
            params.append(tool_name)
        since_value = _normalize_time(since, end=False)
        until_value = _normalize_time(until, end=True)
        if since_value:
            clauses.append("a.ts >= ?")
            params.append(since_value)
        if until_value:
            clauses.append("a.ts <= ?")
            params.append(until_value)
        base = ("FROM kb_audit a LEFT JOIN kb_audit_details d ON d.audit_id=a.id WHERE "
                + " AND ".join(clauses))
        return base, params

    @staticmethod
    def _has_filter(q="", answer_type=None, status=None, tool_name=None, since=None, until=None):
        return bool((q or "").strip() or answer_type or status or tool_name or since or until)

    def _list(self, surfaces, limit, offset, q="", answer_type=None, status=None,
              tool_name=None, since=None, until=None, kb_only=False):
        base, params = self._filter_parts(surfaces, q=q, answer_type=answer_type, status=status,
                                          tool_name=tool_name, since=since, until=until, kb_only=kb_only)
        with closing(self._connect()) as connection:
            rows = connection.execute("""SELECT a.*,substr(d.question,1,200) AS question,
                    substr(d.answer,1,500) AS answer,d.answer_type,d.source,d.turn_id,d.call_id """
                + base + " ORDER BY a.id DESC LIMIT ? OFFSET ?",
                (*params, max(1, min(int(limit), 200)), max(0, int(offset)))).fetchall()
            total = connection.execute("SELECT count(*) " + base, params).fetchone()[0]
        return {"items": [self._public(row) for row in rows], "total": total}

    def list_kb(self, limit=50, offset=0, **filters):
        return self._list(KB_SURFACES, limit, offset, **filters)

    def list_tools(self, limit=50, offset=0, **filters):
        return self._list(TOOL_SURFACES, limit, offset, **filters)

    def list_parsing(self, limit=50, offset=0, **filters):
        return self._list(("kb_ingest",), limit, offset, **filters)

    def delete_one(self, audit_id, surface):
        with closing(self._connect()) as connection, connection:
            row = connection.execute("SELECT id FROM kb_audit WHERE id=? AND surface=?",
                                     (audit_id, surface)).fetchone()
            if row is None:
                return False
            connection.execute("DELETE FROM kb_audit_details WHERE audit_id=?", (audit_id,))
            connection.execute("DELETE FROM kb_audit WHERE id=? AND surface=?", (audit_id, surface))
        return True

    def delete_filtered(self, surfaces, expected_total=None, q="", answer_type=None, status=None,
                        tool_name=None, since=None, until=None, kb_only=False):
        if not self._has_filter(q=q, answer_type=answer_type, status=status,
                                tool_name=tool_name, since=since, until=until):
            raise FilterRequired()
        base, params = self._filter_parts(surfaces, q=q, answer_type=answer_type, status=status,
                                          tool_name=tool_name, since=since, until=until, kb_only=kb_only)
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            ids = [row[0] for row in connection.execute("SELECT a.id " + base, params)]
            if expected_total is not None and len(ids) != int(expected_total):
                raise CountMismatch(len(ids))
            if ids:
                placeholders = ",".join("?" for _ in ids)
                connection.execute(f"DELETE FROM kb_audit_details WHERE audit_id IN ({placeholders})", ids)
                connection.execute(f"DELETE FROM kb_audit WHERE id IN ({placeholders})", ids)
        return len(ids)

    def detail(self, audit_id, surface):
        with closing(self._connect()) as connection:
            row = connection.execute("SELECT * FROM kb_audit WHERE id=? AND surface=?", (audit_id, surface)).fetchone()
            if row is None:
                return None
            detail = connection.execute("SELECT * FROM kb_audit_details WHERE audit_id=?", (audit_id,)).fetchone()
        result = self._public(row)
        result.update({"question": None, "answer": None, "correct_answer": None, "answer_type": None,
                       "snapshots": [], "calls": [], "parse_errors": [], "turn_id": None,
                       "call_id": None, "source": None, "snapshot_recorded": detail is not None and detail["source"] is not None})
        if detail is not None:
            result.update({key: detail[key] for key in detail.keys() if key != "audit_id"})
            for name in ("snapshots", "calls", "parse_errors"):
                result[name] = json.loads(result[name])
        return result

    def save_correct_answer(self, audit_id, answer, secrets=()):
        safe = redact_value(answer, secrets) if answer is not None else None
        with closing(self._connect()) as connection, connection:
            row = connection.execute("SELECT id FROM kb_audit WHERE id=? AND surface='kb_search'", (audit_id,)).fetchone()
            if row is None:
                return None
            connection.execute("""INSERT INTO kb_audit_details
                (audit_id,correct_answer,answer_type,snapshots,calls,parse_errors)
                VALUES(?,?,'retrieval_only','[]','[]','[]')
                ON CONFLICT(audit_id) DO UPDATE SET correct_answer=excluded.correct_answer""", (audit_id, safe))
        return self.detail(audit_id, "kb_search")

    def record_trace(
        self,
        *,
        trace_id: str,
        session_id: str | None = None,
        source: str = "text",
        voice_mode: str = "pipeline",
        provider: str = "",
        model: str = "",
        asr_provider: str | None = None,
        tts_provider: str | None = None,
        user_text: str | None = None,
        reply_text: str | None = None,
        status: str = "complete",
        audio_status: str | None = None,
        error_code: str | None = None,
        elapsed_ms: int = 0,
        first_audio_ms: int | None = None,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        total_tokens: int | None = None,
        estimated_cost: str | None = None,
        currency: str | None = None,
        tool_calls: list[dict] | None = None,
        secrets=(),
    ) -> str:
        safe_user_val = redact_value(user_text, secrets) if isinstance(user_text, str) else None
        safe_reply_val = redact_value(reply_text, secrets) if isinstance(reply_text, str) else None
        safe_calls_val = redact_value(tool_calls or [], secrets)
        safe_user = safe_user_val[:4000] if isinstance(safe_user_val, str) else None
        safe_reply = safe_reply_val[:32000] if isinstance(safe_reply_val, str) else None
        safe_calls = safe_calls_val if isinstance(safe_calls_val, list) else []
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO turn_traces (
                    trace_id, ts, session_id, source, voice_mode, provider, model,
                    asr_provider, tts_provider, user_text, reply_text, status, audio_status,
                    error_code, elapsed_ms, first_audio_ms, prompt_tokens, completion_tokens,
                    total_tokens, estimated_cost, currency, tool_calls
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(trace_id) DO UPDATE SET
                    ts = excluded.ts,
                    provider = excluded.provider,
                    model = excluded.model,
                    asr_provider = excluded.asr_provider,
                    tts_provider = excluded.tts_provider,
                    user_text = COALESCE(excluded.user_text, turn_traces.user_text),
                    reply_text = COALESCE(excluded.reply_text, turn_traces.reply_text),
                    status = excluded.status,
                    audio_status = COALESCE(excluded.audio_status, turn_traces.audio_status),
                    error_code = excluded.error_code,
                    elapsed_ms = excluded.elapsed_ms,
                    first_audio_ms = COALESCE(excluded.first_audio_ms, turn_traces.first_audio_ms),
                    prompt_tokens = COALESCE(excluded.prompt_tokens, turn_traces.prompt_tokens),
                    completion_tokens = COALESCE(excluded.completion_tokens, turn_traces.completion_tokens),
                    total_tokens = COALESCE(excluded.total_tokens, turn_traces.total_tokens),
                    estimated_cost = COALESCE(excluded.estimated_cost, turn_traces.estimated_cost),
                    currency = COALESCE(excluded.currency, turn_traces.currency),
                    tool_calls = excluded.tool_calls
                """,
                (
                    trace_id,
                    datetime.now(timezone.utc).isoformat(),
                    session_id,
                    source,
                    voice_mode,
                    provider,
                    model,
                    asr_provider,
                    tts_provider,
                    safe_user,
                    safe_reply,
                    status,
                    audio_status,
                    error_code,
                    int(elapsed_ms),
                    first_audio_ms,
                    prompt_tokens,
                    completion_tokens,
                    total_tokens,
                    estimated_cost,
                    currency,
                    json.dumps(safe_calls, ensure_ascii=False),
                ),
            )
        return trace_id

    @staticmethod
    def _public_trace(row) -> dict:
        item = dict(row)
        item["tool_calls"] = json.loads(item.get("tool_calls") or "[]")
        return item

    def list_traces(
        self,
        limit: int = 50,
        offset: int = 0,
        *,
        q: str = "",
        source: str | None = None,
        status: str | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> dict:
        clauses = ["1=1"]
        params: list = []
        needle = (q or "").strip()
        if needle:
            escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like = "%" + escaped + "%"
            clauses.append("(user_text LIKE ? ESCAPE '\\' OR reply_text LIKE ? ESCAPE '\\' OR model LIKE ? ESCAPE '\\')")
            params.extend([like, like, like])
        if source:
            clauses.append("source = ?")
            params.append(source)
        if status:
            clauses.append("status = ?")
            params.append(status)
        since_value = _normalize_time(since, end=False)
        until_value = _normalize_time(until, end=True)
        if since_value:
            clauses.append("ts >= ?")
            params.append(since_value)
        if until_value:
            clauses.append("ts <= ?")
            params.append(until_value)
        where = " FROM turn_traces WHERE " + " AND ".join(clauses)
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT *" + where + " ORDER BY ts DESC LIMIT ? OFFSET ?",
                (*params, max(1, min(int(limit), 200)), max(0, int(offset))),
            ).fetchall()
            total = connection.execute("SELECT count(*)" + where, params).fetchone()[0]
        return {"items": [self._public_trace(row) for row in rows], "total": total}

    def trace_detail(self, trace_id: str) -> dict | None:
        with closing(self._connect()) as connection:
            row = connection.execute("SELECT * FROM turn_traces WHERE trace_id = ?", (trace_id,)).fetchone()
            if row is None:
                return None
            audits = connection.execute(
                """
                SELECT a.id, a.ts, a.surface, a.tool_name, a.status, a.error_code, a.elapsed_ms,
                       d.answer_type, d.calls, d.snapshots, d.parse_errors
                FROM kb_audit a
                JOIN kb_audit_details d ON d.audit_id = a.id
                WHERE d.turn_id = ?
                ORDER BY a.id ASC
                """,
                (trace_id,),
            ).fetchall()
        item = self._public_trace(row)
        linked = []
        for audit in audits:
            entry = dict(audit)
            for col in ("calls", "snapshots", "parse_errors"):
                entry[col] = json.loads(entry.get(col) or "[]")
            linked.append(entry)
        item["audits"] = linked
        return item

    def delete_trace(self, trace_id: str) -> bool:
        with closing(self._connect()) as connection, connection:
            cursor = connection.execute("DELETE FROM turn_traces WHERE trace_id = ?", (trace_id,))
            return cursor.rowcount > 0

    def list_trace_sessions(
        self,
        limit: int = 50,
        offset: int = 0,
        *,
        q: str = "",
        source: str | None = None,
        status: str | None = None,
        since: str | None = None,
        until: str | None = None,
        session_titles: dict[str, str] | None = None,
    ) -> dict:
        since_value = _normalize_time(since, end=False)
        until_value = _normalize_time(until, end=True)
        needle = (q or "").strip().lower()
        titles = session_titles or {}
        sql_params: list = []
        # Push tool_calls length counting and optional keyword matching into SQL so Python
        # never loads full 32KB reply_text or json.loads(tool_calls) for every historical turn.
        needle_expr = "0 AS q_match"
        if needle:
            escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like = f"%{escaped}%"
            needle_expr = (
                "(CASE WHEN LOWER(COALESCE(user_text, '')) LIKE ? ESCAPE '\\' "
                "OR LOWER(COALESCE(reply_text, '')) LIKE ? ESCAPE '\\' "
                "OR LOWER(COALESCE(model, '')) LIKE ? ESCAPE '\\' THEN 1 ELSE 0 END) AS q_match"
            )
            sql_params.extend([like, like, like])
        with closing(self._connect()) as connection:
            rows = connection.execute(
                f"""
                SELECT trace_id, ts, session_id, source, model,
                       substr(COALESCE(user_text, ''), 1, 80) AS user_preview,
                       status, elapsed_ms, total_tokens,
                       CASE WHEN tool_calls IS NOT NULL AND json_valid(tool_calls) AND json_type(tool_calls) = 'array'
                            THEN json_array_length(tool_calls) ELSE 0 END AS tool_call_count,
                       {needle_expr}
                FROM turn_traces
                ORDER BY ts ASC, rowid ASC
                """,
                sql_params,
            ).fetchall()
        grouped: dict[str, dict] = {}
        for row in rows:
            sid = (row["session_id"] or "").strip()
            group_id = sid or f"trace:{row['trace_id']}"
            entry = grouped.get(group_id)
            if entry is None:
                entry = {
                    "session_id": group_id,
                    "title": titles.get(group_id, ""),
                    "turn_count": 0,
                    "tool_call_count": 0,
                    "total_tokens": None,
                    "total_elapsed_ms": 0,
                    "models": [],
                    "sources": [],
                    "latest_status": row["status"],
                    "started_at": row["ts"],
                    "ts": row["ts"],
                    "_q_matched": False,
                }
                grouped[group_id] = entry
            entry["turn_count"] += 1
            entry["tool_call_count"] += int(row["tool_call_count"] or 0)
            if row["total_tokens"] is not None:
                entry["total_tokens"] = (entry["total_tokens"] or 0) + int(row["total_tokens"])
            entry["total_elapsed_ms"] += int(row["elapsed_ms"] or 0)
            entry["latest_status"] = row["status"]
            entry["ts"] = row["ts"]
            model = (row["model"] or "").strip()
            if model and model not in entry["models"]:
                entry["models"].append(model)
            src = (row["source"] or "").strip()
            if src and src not in entry["sources"]:
                entry["sources"].append(src)
            user_preview = (row["user_preview"] or "").strip()
            if not entry["title"] and user_preview:
                entry["title"] = user_preview[:40]
            if row["q_match"]:
                entry["_q_matched"] = True

        items = []
        for entry in grouped.values():
            if not entry["title"]:
                entry["title"] = "未命名对话"
            if source and source not in entry["sources"]:
                continue
            if status and entry["latest_status"] != status:
                continue
            if since_value and entry["ts"] < since_value:
                continue
            if until_value and entry["ts"] > until_value:
                continue
            if needle and not entry["_q_matched"] and needle not in entry["title"].lower():
                continue
            entry.pop("_q_matched", None)
            items.append(entry)
        items.sort(key=lambda item: item["ts"], reverse=True)
        total = len(items)
        start = max(0, int(offset))
        end = start + max(1, min(int(limit), 200))
        return {"items": items[start:end], "total": total}

    def session_trace_detail(self, session_id: str, title: str | None = None) -> dict | None:
        key = (session_id or "").strip()
        if not key:
            return None
        with closing(self._connect()) as connection:
            if key.startswith("trace:"):
                rows = connection.execute(
                    "SELECT * FROM turn_traces WHERE trace_id = ? ORDER BY ts ASC, rowid ASC",
                    (key[6:],),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM turn_traces WHERE session_id = ? ORDER BY ts ASC, rowid ASC",
                    (key,),
                ).fetchall()
            if not rows:
                return None
            trace_ids = [row["trace_id"] for row in rows]
            placeholders = ",".join("?" for _ in trace_ids)
            audits = connection.execute(
                f"""
                SELECT a.id, a.ts, a.surface, a.tool_name, a.status, a.error_code, a.elapsed_ms,
                       d.answer_type, d.calls, d.snapshots, d.parse_errors, d.turn_id
                FROM kb_audit a
                JOIN kb_audit_details d ON d.audit_id = a.id
                WHERE d.turn_id IN ({placeholders})
                ORDER BY a.id ASC
                """,
                trace_ids,
            ).fetchall()
        by_turn: dict[str, list[dict]] = {}
        for audit in audits:
            entry = dict(audit)
            turn_key = str(entry.pop("turn_id", "") or "")
            for col in ("calls", "snapshots", "parse_errors"):
                entry[col] = json.loads(entry.get(col) or "[]")
            by_turn.setdefault(turn_key, []).append(entry)

        turns = []
        models: list[str] = []
        sources: list[str] = []
        resolved_title = (title or "").strip()
        total_tokens: int | None = None
        prompt_tokens: int | None = None
        completion_tokens: int | None = None
        total_elapsed_ms = 0
        tool_call_count = 0
        for row in rows:
            turn = self._public_trace(row)
            turn["audits"] = by_turn.get(str(turn["trace_id"]), [])
            turns.append(turn)
            tool_call_count += len(turn["tool_calls"])
            total_elapsed_ms += int(turn.get("elapsed_ms") or 0)
            if turn.get("total_tokens") is not None:
                total_tokens = (total_tokens or 0) + int(turn["total_tokens"])
            if turn.get("prompt_tokens") is not None:
                prompt_tokens = (prompt_tokens or 0) + int(turn["prompt_tokens"])
            if turn.get("completion_tokens") is not None:
                completion_tokens = (completion_tokens or 0) + int(turn["completion_tokens"])
            model = (turn.get("model") or "").strip()
            if model and model not in models:
                models.append(model)
            src = (turn.get("source") or "").strip()
            if src and src not in sources:
                sources.append(src)
            if not resolved_title and (turn.get("user_text") or "").strip():
                resolved_title = str(turn["user_text"]).strip()[:40]
        return {
            "session_id": key,
            "title": resolved_title or "未命名对话",
            "turn_count": len(turns),
            "tool_call_count": tool_call_count,
            "total_tokens": total_tokens,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_elapsed_ms": total_elapsed_ms,
            "models": models,
            "sources": sources,
            "latest_status": turns[-1]["status"],
            "started_at": turns[0]["ts"],
            "ts": turns[-1]["ts"],
            "turns": turns,
        }

    def delete_trace_session(self, session_id: str) -> int:
        key = (session_id or "").strip()
        if not key:
            return 0
        with closing(self._connect()) as connection, connection:
            if key.startswith("trace:"):
                cursor = connection.execute("DELETE FROM turn_traces WHERE trace_id = ?", (key[6:],))
            else:
                cursor = connection.execute("DELETE FROM turn_traces WHERE session_id = ?", (key,))
            return cursor.rowcount
