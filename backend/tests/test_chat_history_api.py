import json
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from chat_store import DEFAULT_TITLE, Exchange, SCHEMA

QUERY = "/api/chat/query"
ANSWER = {
    "answer": "Read the notes [1].",
    "sources": [{"title_or_url": "Notes", "source_type": "shard", "score": 0.9}],
    "chunks_used": 1,
    "gas2_trace": {"mode": "MOUNTED_SHARDS"},
    "pase_meta": {"trace": [{"stage_id": "synthesis", "outcome": "committed"}]},
}


class MemoryHistory:
    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}
        self.clock = 0

    def tick(self) -> int:
        self.clock += 1
        return self.clock

    def create(self, title: str, shard_ids: list[str], rack_ids: list[str]) -> dict:
        key = str(uuid4())
        timestamp = self.tick()
        self.rows[key] = dict(id=key, title=title, shard_ids=shard_ids, rack_ids=rack_ids,
                              created_at=timestamp, updated_at=timestamp, messages=[])
        return self.rows[key]

    def recent(self) -> list[dict]:
        rows = []
        for item in self.rows.values():
            row = item.copy()
            messages = row.pop("messages")
            row["message_count"] = len(messages)
            row["last_message_preview"] = messages[-1]["content"][:120] if messages else None
            rows.append(row)
        return sorted(rows, key=lambda row: row["updated_at"], reverse=True)

    def get(self, key: str, *, messages: bool = False) -> dict | None:
        return self.rows.get(key)

    def update(self, key: str, title: str | None, shard_ids: list[str] | None,
               rack_ids: list[str] | None) -> dict | None:
        row = self.rows.get(key)
        if row:
            for field, value in (("title", title), ("shard_ids", shard_ids), ("rack_ids", rack_ids)):
                if value is not None:
                    row[field] = value
            row["updated_at"] = self.tick()
        return row

    def delete(self, key: str) -> dict | None:
        if self.rows.pop(key, None):
            return {"id": key}
        return None

    def append(self, key: str | None, turn: Exchange) -> dict:
        row = self.rows[key] if key else self.create(DEFAULT_TITLE, [], [])
        title = turn.title if not row["messages"] and row["title"] == DEFAULT_TITLE else row["title"]
        self.update(row["id"], title, turn.shard_ids, turn.rack_ids)
        row["messages"].extend([
            dict(role="user", content=turn.query),
            dict(role="assistant", content=turn.answer, sources=turn.sources, pase_meta=turn.pase_meta,
                 gas2_trace=turn.gas2_trace, model=turn.model, provider=turn.provider, online=turn.online),
        ])
        return row


@pytest.fixture
def history(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("dotenv.load_dotenv", Mock())
    for name in ("analyzer", "crawler", "retrieval"):
        monkeypatch.setitem(sys.modules, name, Mock())
    spec = spec_from_file_location("history_api", BACKEND / "main.py")
    main = module_from_spec(spec)
    spec.loader.exec_module(main)
    main.chats = MemoryHistory()
    main.run_chat = AsyncMock(return_value=ANSWER)
    with TestClient(main.app) as client:
        yield client, main


def test_history_crud(history) -> None:
    client, _ = history
    first = client.post("/api/chats", json={"shard_ids": ["a"]}).json()
    assert first["title"] == DEFAULT_TITLE
    path = "/api/chats/" + first["id"]
    second = client.post("/api/chats", json={"title": "Second"}).json()
    assert [row["id"] for row in client.get("/api/chats").json()] == [second["id"], first["id"]]
    assert client.patch(path, json={"title": "   "}).status_code == 422
    client.patch(path, json={"title": "  Project   A ", "rack_ids": ["r"]}).raise_for_status()
    assert client.get("/api/chats").json()[0]["title"] == "Project A"
    session = client.get(path).json()
    assert session["rack_ids"] == ["r"] and session["shard_ids"] == ["a"]
    client.patch(path, json={"rack_ids": []}).raise_for_status()
    assert client.get(path).json()["rack_ids"] == []
    client.delete(path).raise_for_status()
    assert client.get(path).status_code == 404
    assert len(client.get("/api/chats").json()) == 1


def test_append_and_reopen(history) -> None:
    client, main = history
    chat_id = client.post("/api/chats", json={"shard_ids": ["a"]}).json()["id"]
    request = {"chat_id": chat_id, "query": "  First\n  question ", "include_pase_meta": True,
               "online": True, "llm_provider": "groq", "model": "model-a"}
    response = client.post(QUERY, json=request, headers={"X-LLM-API-Key": "private-value"}).json()
    assert response == {**ANSWER, "chat_id": chat_id, "chat_title": "First question"}
    assert main.run_chat.await_args.args[0].shard_ids == ["a"]
    path = "/api/chats/" + chat_id
    messages = client.get(path).json()["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[0]["content"] == request["query"].strip()
    for field in ("pase_meta", "gas2_trace", "sources"):
        assert messages[1][field] == ANSWER[field]
    assert (messages[1]["online"], messages[1]["provider"], messages[1]["model"]) == (True, "groq", "model-a")
    client.patch(path, json={"title": "Kept"}).raise_for_status()
    client.post("/api/chats", json={"title": "Other"}).raise_for_status()
    followup = client.post(QUERY, json={"query": "Follow up", "chat_id": chat_id, "rack_ids": ["b"]})
    assert followup.json()["chat_title"] == "Kept"
    recent = client.get("/api/chats").json()[0]
    assert recent["id"] == chat_id and recent["message_count"] == 4
    assert recent["rack_ids"] == ["b"] and recent["last_message_preview"] == ANSWER["answer"]
    assert "private-value" not in json.dumps(main.chats.rows)


def test_opt_in_first_send_and_secret_redaction(history, monkeypatch: pytest.MonkeyPatch) -> None:
    client, main = history
    monkeypatch.setenv("OPENAI_API_KEY", "server-secret")
    main.run_chat.return_value = {
        **ANSWER, "answer": "server-secret client-secret",
        "pase_meta": {"trace": [{"api_key": "hidden", "X-LLM-API-Key": "hidden"}]},
    }
    response = client.post(QUERY, headers={"X-LLM-API-Key": "client-secret"}, json={
        "query": "client-secret " + "test " * 30, "llm_base_url": "https://private.example",
        "persist": True, "api_key": "hidden",
    }).json()
    assert len(response["chat_title"]) <= 60
    assert response["chat_id"] in main.chats.rows
    headers = {"X-LLM-API-Key": "client-secret"}
    path = "/api/chats/" + response["chat_id"]
    assert client.patch(path, headers=headers, json={"title": "client-secret"}).status_code == 400
    assert client.post("/api/chats", json={"rack_ids": ["server-secret"]}).status_code == 400
    stored = json.dumps(main.chats.rows)
    for value in ("client-secret", "server-secret", "private.example", "hidden", "X-LLM-API-Key"):
        assert value not in stored


def test_no_implicit_history_or_failed_empty_rows(history) -> None:
    client, main = history
    assert client.post(QUERY, json={"query": "Legacy"}).json() == ANSWER
    assert client.post(QUERY, json={"query": " ", "persist": True}).status_code == 400
    assert client.get("/api/chats").json() == []
    key = client.post("/api/chats", json={}).json()["id"]
    assert client.post(QUERY, json={"query": "Skip", "chat_id": key, "persist": False}).json() == ANSWER
    assert main.chats.rows[key]["messages"] == []


@pytest.mark.parametrize("key", ["invalid", str(uuid4())])
def test_missing_session(history, key: str) -> None:
    client, main = history
    path = "/api/chats/" + key
    assert client.get(path).status_code == 404
    assert client.patch(path, json={"title": "Missing"}).status_code == 404
    assert client.delete(path).status_code == 404
    assert client.post(QUERY, json={"chat_id": key, "query": "Unknown"}).status_code == 404
    main.run_chat.assert_not_awaited()


def test_fresh_and_existing_schema_match() -> None:
    sql = SCHEMA.read_text()
    assert sql in (BACKEND / "init_local_db.sql").read_text()
    assert "REFERENCES chat_sessions(id) ON DELETE CASCADE" in sql
    assert "api_key" not in sql.lower()
