"""Regression test for multi-knowledge-base retrieval isolation using temporary SQLite."""

import json
import os
from urllib.parse import quote

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.llm import OpenAICompatibleProvider
from backend.app.main import create_app
from backend.app.settings_store import SettingsStore
from test_api import HEADERS


@pytest.fixture(autouse=True)
def _clean_ai_env(monkeypatch):
    for key in list(os.environ):
        if key.startswith("AI_"):
            monkeypatch.delenv(key)


def _sse_stream(chunks: list[dict]) -> httpx.Response:
    lines = [f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n" for chunk in chunks]
    lines.append("data: [DONE]\n\n")
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content="".join(lines).encode("utf-8"))


class _ToolLoopGateway:
    """External OpenAI SSE transport stub; triggers search_personal_knowledge once per turn."""

    def __init__(self):
        self.requests: list[dict] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        messages = body.get("messages", [])
        tool_names = [item["function"]["name"] for item in body.get("tools", []) if item.get("type") == "function"]
        has_tool_output = any(message.get("role") == "tool" for message in messages)
        if "search_personal_knowledge" in tool_names and not has_tool_output:
            arguments = json.dumps({"query": "设备校准协议", "top_k": 5}, ensure_ascii=False)
            return _sse_stream([
                {
                    "id": "chatcmpl-tool",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "model": body["model"],
                    "choices": [{
                        "index": 0,
                        "delta": {
                            "role": "assistant",
                            "tool_calls": [{
                                "index": 0,
                                "id": "call_kb_1",
                                "type": "function",
                                "function": {"name": "search_personal_knowledge", "arguments": arguments},
                            }],
                        },
                        "finish_reason": None,
                    }],
                },
                {
                    "id": "chatcmpl-tool",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "model": body["model"],
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
                },
            ])
        return _sse_stream([
            {
                "id": "chatcmpl-reply",
                "object": "chat.completion.chunk",
                "created": 2,
                "model": body["model"],
                "choices": [{"index": 0, "delta": {"role": "assistant", "content": "已核对知识库。"}, "finish_reason": None}],
            },
            {
                "id": "chatcmpl-reply",
                "object": "chat.completion.chunk",
                "created": 2,
                "model": body["model"],
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 30, "completion_tokens": 6, "total_tokens": 36},
            },
        ])

    def factory(self, settings: Settings) -> OpenAICompatibleProvider:
        return OpenAICompatibleProvider(settings, httpx.AsyncClient(transport=httpx.MockTransport(self.handle)))


def _upload_doc(client: TestClient, library_id: str, filename: str, content: str) -> dict:
    response = client.post(
        "/api/knowledge/personal/upload",
        content=content.encode("utf-8"),
        headers={
            **HEADERS,
            "content-type": "application/octet-stream",
            "x-doc-filename": quote(filename),
            "x-doc-title": quote(filename),
            "x-doc-library": quote(library_id),
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _last_tool_payload(requests: list[dict]) -> dict:
    for message in reversed(requests[-1]["messages"]):
        if message.get("role") == "tool":
            return json.loads(message["content"])
    raise AssertionError("Expected tool output payload in final model request")


def test_multi_kb_retrieval_isolation(tmp_path):
    gateway = _ToolLoopGateway()
    config = Settings(
        _env_file=None,
        voice_mode="pipeline",
        api_key="test-secret",
        model="test-model",
        m5stack_enabled=False,
        personal_kb_enabled=True,
        embedding_enabled=False,
        usage_log_path=None,
        history_db_path=tmp_path / "conversations.sqlite3",
        personal_kb_db_path=tmp_path / "personal_kb.sqlite3",
    )
    app = create_app(config, settings_store=SettingsStore(tmp_path / ".env"), provider_factory=gateway.factory)

    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        lib_a = client.post("/api/knowledge/libraries", json={"name": "实验室星尘库"}, headers=HEADERS).json()["id"]
        lib_b = client.post("/api/knowledge/libraries", json={"name": "海岸海风库"}, headers=HEADERS).json()["id"]

        doc_a = _upload_doc(
            client,
            lib_a,
            "alpha_protocol.md",
            "# 北翼校准\n\n设备校准协议：ALPHA-NORTH-991，仅用于实验室光学平台。",
        )
        doc_b = _upload_doc(
            client,
            lib_b,
            "beta_protocol.md",
            "# 南站校准\n\n设备校准协议：BETA-SOUTH-774，仅用于海岸潮汐传感。",
        )

        # 1. Management search API respects assistant selection and explicit library_id without cross-library leakage.
        select_a = client.put("/api/assistant/selection", json={"selected_kb_ids": [lib_a]}, headers=HEADERS)
        assert select_a.status_code == 200

        search_a = client.post(
            "/api/knowledge/personal/search",
            json={"query": "设备校准协议", "top_k": 8},
            headers=HEADERS,
        )
        assert search_a.status_code == 200
        matches_a = search_a.json()["matches"]
        assert [item["document_id"] for item in matches_a] == [doc_a["id"]]
        assert "ALPHA-NORTH-991" in matches_a[0]["excerpt"]
        assert "BETA-SOUTH-774" not in search_a.text

        explicit_b = client.post(
            "/api/knowledge/personal/search",
            json={"query": "设备校准协议", "top_k": 8, "library_id": lib_b},
            headers=HEADERS,
        )
        assert explicit_b.status_code == 200
        matches_explicit_b = explicit_b.json()["matches"]
        assert [item["document_id"] for item in matches_explicit_b] == [doc_b["id"]]
        assert "BETA-SOUTH-774" in matches_explicit_b[0]["excerpt"]
        assert "ALPHA-NORTH-991" not in explicit_b.text

        # 2. Chat tool-calling path isolates retrieval strictly to selected_kb_ids.
        chat_a = client.post("/chat", json={"message": "查一下设备校准协议"})
        assert chat_a.status_code == 200
        tool_out_a = _last_tool_payload(gateway.requests)
        assert [item["document_id"] for item in tool_out_a["matches"]] == [doc_a["id"]]
        assert "ALPHA-NORTH-991" in tool_out_a["matches"][0]["excerpt"]
        assert "BETA-SOUTH-774" not in json.dumps(tool_out_a, ensure_ascii=False)
        assert {item["document_id"] for item in chat_a.json()["sources"]} == {doc_a["id"]}

        # Switch assistant selection to library B and run the same chat query again.
        assert client.put("/api/assistant/selection", json={"selected_kb_ids": [lib_b]}, headers=HEADERS).status_code == 200
        chat_b = client.post("/chat", json={"message": "查一下设备校准协议"})
        assert chat_b.status_code == 200
        tool_out_b = _last_tool_payload(gateway.requests)
        assert [item["document_id"] for item in tool_out_b["matches"]] == [doc_b["id"]]
        assert "BETA-SOUTH-774" in tool_out_b["matches"][0]["excerpt"]
        assert "ALPHA-NORTH-991" not in json.dumps(tool_out_b, ensure_ascii=False)
        assert {item["document_id"] for item in chat_b.json()["sources"]} == {doc_b["id"]}

        # Selecting both libraries allows hits from both; clearing selection removes KB retrieval completely.
        assert client.put("/api/assistant/selection", json={"selected_kb_ids": [lib_a, lib_b]}, headers=HEADERS).status_code == 200
        chat_both = client.post("/chat", json={"message": "查一下设备校准协议"})
        assert chat_both.status_code == 200
        tool_out_both = _last_tool_payload(gateway.requests)
        assert {item["document_id"] for item in tool_out_both["matches"]} == {doc_a["id"], doc_b["id"]}

        assert client.put("/api/assistant/selection", json={"selected_kb_ids": []}, headers=HEADERS).status_code == 200
        empty_search = client.post("/api/knowledge/personal/search", json={"query": "设备校准协议"}, headers=HEADERS)
        assert empty_search.status_code == 200 and empty_search.json()["matches"] == []
        request_count_before_empty = len(gateway.requests)
        chat_empty = client.post("/chat", json={"message": "查一下设备校准协议"})
        assert chat_empty.status_code == 200
        assert len(gateway.requests) == request_count_before_empty + 1
        offered_tools = [
            item["function"]["name"]
            for item in gateway.requests[-1].get("tools", [])
            if item.get("type") == "function"
        ]
        assert "search_personal_knowledge" not in offered_tools


def test_vector_cache_hit_and_invalidation(tmp_path, monkeypatch):
    import sqlite3
    from datetime import datetime, timezone
    from backend.app import embeddings
    from backend.app.personal_kb import PersonalKnowledgeBase

    kb = PersonalKnowledgeBase(tmp_path / "personal_kb.sqlite3")
    kb.initialize_if_missing()
    lib_a = kb.create_library("向量缓存A")["id"]
    lib_b = kb.create_library("向量缓存B")["id"]
    model = "test-embed-v1"

    def publish_with_vectors(library_id, filename, text, vec, group_name="", doc_id=None):
        prepared = kb.prepare_document(filename, text.encode("utf-8"), title=filename,
                                       group_name=group_name, document_id=doc_id, library_id=library_id)
        blobs = [embeddings.to_blob(vec) for _ in prepared["chunks"]]
        return kb.publish_document(prepared, vector_blobs=blobs, model=model, dimensions=len(vec))

    # Intentionally use non-unit vectors to verify pre-normalization on load.
    doc_a1 = publish_with_vectors(lib_a, "a1.md", "光学平台校准步骤说明", [3.0, 0.0, 0.0], group_name="optics")
    doc_a2 = publish_with_vectors(lib_a, "a2.md", "温控模块参数说明", [0.0, 4.0, 0.0], group_name="thermal")
    doc_b1 = publish_with_vectors(lib_b, "b1.md", "海岸潮汐传感说明", [5.0, 0.0, 0.0], group_name="tide")

    # Warm cache via vector_coverage & hybrid search; neither should invoke _coverage when ready.
    monkeypatch.setattr(kb, "_coverage", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("_coverage should not run")))
    cov = kb.vector_coverage(model, 3, kb_ids=[lib_a, lib_b])
    assert cov == {"total_chunks": 3, "indexed_chunks": 3, "ready": True, "model": model, "dimensions": 3}

    res1 = kb.search("校准", top_k=5, query_vector=[2.0, 0.0, 0.0], query_model=model, kb_ids=[lib_a])
    assert "instruction" not in res1
    assert res1["hit"] is True
    assert res1["matches"][0]["document_id"] == doc_a1["id"]
    assert res1["matches"][0]["cosine_score"] == pytest.approx(1.0)
    assert lib_a in kb._vector_cache and kb._vector_cache[lib_a][2] is True

    # Group filtering happens in memory over cached entries.
    res_group = kb.search("说明", top_k=5, group_name="thermal", query_vector=[1.0, 1.0, 0.0],
                          query_model=model, kb_ids=[lib_a])
    assert [m["document_id"] for m in res_group["matches"]] == [doc_a2["id"]]

    # Second search must hit in-memory cache without unpacking blobs or running LEFT JOINs.
    orig_from_blob = embeddings.from_blob
    monkeypatch.setattr(embeddings, "from_blob",
                        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("from_blob should not run on cache hit")))
    sql_queries = []
    orig_connect = sqlite3.connect

    class RecordingConnection(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            sql_queries.append(sql)
            return super().execute(sql, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", lambda *args, **kwargs: orig_connect(*args, **kwargs, factory=RecordingConnection))
    res_cached = kb.search("校准", top_k=5, query_vector=[1.0, 0.0, 0.0], query_model=model, kb_ids=[lib_a])
    assert res_cached["matches"][0]["document_id"] == doc_a1["id"]
    assert not any("LEFT JOIN kb_vectors" in q for q in sql_queries)
    assert any("WHERE c.id IN" in q for q in sql_queries)

    # Restore from_blob & sqlite3.connect for mutation invalidation tests.
    monkeypatch.setattr(embeddings, "from_blob", orig_from_blob)
    monkeypatch.setattr(sqlite3, "connect", orig_connect)

    # 1. Upload in lib_a invalidates lib_a only, keeping lib_b cached.
    assert lib_b in kb._vector_cache
    doc_a3 = publish_with_vectors(lib_a, "a3.md", "新增激光器文档", [0.0, 0.0, 6.0], group_name="optics")
    assert lib_a not in kb._vector_cache
    assert lib_b in kb._vector_cache
    res_z = kb.search("激光器", top_k=5, query_vector=[0.0, 0.0, 1.0], query_model=model, kb_ids=[lib_a])
    assert res_z["matches"][0]["document_id"] == doc_a3["id"]
    assert lib_a in kb._vector_cache

    # 2. Replace document invalidates cache and reflects updated vector.
    publish_with_vectors(lib_a, "a3.md", "替换为红外模块", [0.0, 2.0, 0.0], group_name="optics", doc_id=doc_a3["id"])
    assert lib_a not in kb._vector_cache
    res_replaced = kb.search("红外", top_k=5, query_vector=[0.0, 1.0, 0.0], query_model=model, kb_ids=[lib_a])
    assert any(m["document_id"] == doc_a3["id"] for m in res_replaced["matches"])

    # 3. Rename document updates group_name via cache invalidation.
    kb.rename_document(doc_a3["id"], "a3-renamed", "laser")
    assert lib_a not in kb._vector_cache
    res_renamed = kb.search("红外", top_k=5, group_name="laser", query_vector=[0.0, 1.0, 0.0],
                            query_model=model, kb_ids=[lib_a])
    assert [m["document_id"] for m in res_renamed["matches"]] == [doc_a3["id"]]

    # 4. Delete document invalidates cache and excludes deleted chunks.
    kb.delete_document(doc_a3["id"])
    assert lib_a not in kb._vector_cache
    res_after_del = kb.search("红外", top_k=5, group_name="laser", query_vector=[0.0, 1.0, 0.0],
                              query_model=model, kb_ids=[lib_a])
    assert res_after_del["matches"] == []
    assert doc_b1["id"]  # silence unused warning
    assert datetime.now(timezone.utc)


def test_history_store_indexed_migration_and_summaries(tmp_path):
    import sqlite3
    from datetime import datetime, timedelta, timezone
    from uuid import uuid4
    from backend.app.history_store import HistoryStore
    from backend.app.schemas import SessionDetail, SessionSummary, TranscriptMessage

    db_path = tmp_path / "conversations.sqlite3"
    t0 = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
    legacy_1 = SessionDetail(
        session_id=uuid4(),
        title="旧会话 Alpha",
        created_at=t0,
        updated_at=t0 + timedelta(minutes=1),
        message_count=2,
        messages=[
            TranscriptMessage(role="user", content="hi", created_at=t0),
            TranscriptMessage(role="assistant", content="hello", created_at=t0 + timedelta(seconds=5)),
        ],
    )
    legacy_2 = SessionDetail(
        session_id=uuid4(),
        title="旧会话 Beta",
        created_at=t0,
        updated_at=t0 + timedelta(minutes=2),
        message_count=1,
        messages=[TranscriptMessage(role="user", content="ping", created_at=t0 + timedelta(minutes=2))],
    )

    # Create pre-migration table without indexed summary columns.
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE conversations (session_id TEXT PRIMARY KEY, snapshot TEXT NOT NULL)")
        conn.execute("INSERT INTO conversations VALUES (?, ?)", (str(legacy_1.session_id), legacy_1.model_dump_json()))
        conn.execute("INSERT INTO conversations VALUES (?, ?)", (str(legacy_2.session_id), legacy_2.model_dump_json()))
        conn.commit()

    store = HistoryStore(db_path)
    with sqlite3.connect(db_path) as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(conversations)")}
        assert {"title", "created_at", "updated_at", "message_count"} <= cols
        indexes = {row[1] for row in conn.execute("PRAGMA index_list(conversations)")}
        assert "idx_conversations_updated" in indexes
        row1 = conn.execute(
            "SELECT title, message_count, updated_at FROM conversations WHERE session_id=?",
            (str(legacy_1.session_id),),
        ).fetchone()
        assert row1[0] == "旧会话 Alpha" and row1[1] == 2 and row1[2] is not None
        plan = " ".join(str(r) for r in conn.execute(
            "EXPLAIN QUERY PLAN SELECT session_id,title,created_at,updated_at,message_count,1 "
            "FROM conversations ORDER BY updated_at DESC, session_id DESC LIMIT 10 OFFSET 0"
        ).fetchall())
        assert "idx_conversations_updated" in plan

    # Save a new session and update legacy_1; verify indexed columns & summaries().
    new_session = SessionDetail(
        session_id=uuid4(),
        title="新会话 Gamma",
        created_at=t0 + timedelta(minutes=5),
        updated_at=t0 + timedelta(minutes=6),
        message_count=1,
        messages=[TranscriptMessage(role="user", content="new", created_at=t0 + timedelta(minutes=6))],
    )
    store.save(new_session)
    legacy_1_updated = legacy_1.model_copy(update={
        "title": "旧会话 Alpha 已更新",
        "updated_at": t0 + timedelta(minutes=10),
        "messages": [*legacy_1.messages, TranscriptMessage(role="user", content="more", created_at=t0 + timedelta(minutes=10))],
    })
    store.save(legacy_1_updated)

    all_items = store.summaries()
    assert [(item.session_id, item.title, item.message_count, item.history_persisted) for item in all_items] == [
        (legacy_1.session_id, "旧会话 Alpha 已更新", 3, True),
        (new_session.session_id, "新会话 Gamma", 1, True),
        (legacy_2.session_id, "旧会话 Beta", 1, True),
    ]

    # Pagination & query filter.
    assert [i.session_id for i in store.summaries(limit=1, offset=1)] == [new_session.session_id]
    assert [i.session_id for i in store.summaries(q="gamma")] == [new_session.session_id]

    # Overrides replace persisted row and include unpersisted session accurately.
    unpersisted_id = uuid4()
    overrides = [
        SessionSummary(
            session_id=legacy_2.session_id,
            title="内存覆盖 Beta",
            created_at=legacy_2.created_at,
            updated_at=t0 + timedelta(minutes=20),
            message_count=4,
            history_persisted=True,
        ),
        SessionSummary(
            session_id=unpersisted_id,
            title="未落盘会话",
            created_at=t0 + timedelta(minutes=15),
            updated_at=t0 + timedelta(minutes=15),
            message_count=1,
            history_persisted=False,
        ),
    ]
    overridden = store.summaries(limit=3, offset=0, overrides=overrides)
    assert [(i.session_id, i.title, i.message_count, i.history_persisted) for i in overridden] == [
        (legacy_2.session_id, "内存覆盖 Beta", 4, True),
        (unpersisted_id, "未落盘会话", 1, False),
        (legacy_1.session_id, "旧会话 Alpha 已更新", 3, True),
    ]
    assert [i.session_id for i in store.summaries(q="未落盘", overrides=overrides)] == [unpersisted_id]
