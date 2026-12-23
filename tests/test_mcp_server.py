"""唯讀 MCP server:直接呼叫工具函式，再用 in-memory client 確認工具真的有註冊"""

import json
import sqlite3

import pytest
from mcp import Client
from mcp.server.mcpserver.exceptions import ToolError

import ingest
import mcp_server


@pytest.fixture
def kb(tmp_path, monkeypatch):
    path = tmp_path / "kb.db"
    conn = ingest.connect(path)
    ingest.save(conn, {"title": "Docker 記憶體上限", "url": "https://ex.com/docker", "add_date": 2},
                status="ok", category="DevOps", tags=json.dumps(["Docker", "OOM"], ensure_ascii=False),
                doc="容器被 OOM killer 砍掉時 exit code 是 137。", body="原文",
                key_points=json.dumps(["看 memory.max"]), explore=json.dumps(["cgroup v2"]))
    ingest.save(conn, {"title": "Docker 網路", "url": "https://ex.com/net", "add_date": 1},
                status="ok", category="DevOps", doc="bridge 與 host 模式", body="100%_相容")
    ingest.save(conn, {"title": "Docker 抓不到", "url": "https://ex.com/dead", "add_date": 3},
                status="fetch_fail", doc="Docker 失敗的那篇", body="")
    conn.close()
    monkeypatch.setattr(mcp_server, "DB_FILE", path)
    return path


def urls(rows):
    return [r["url"] for r in rows]


def test_search_only_ok_articles_and_all_terms(kb):
    assert urls(mcp_server.search_bookmarks("docker")) == ["https://ex.com/docker", "https://ex.com/net"]
    hit = mcp_server.search_bookmarks("docker 137")             # 每個關鍵字都要出現
    assert urls(hit) == ["https://ex.com/docker"] and hit[0]["tags"] == ["Docker", "OOM"]
    assert urls(mcp_server.search_bookmarks("docker", limit=1)) == ["https://ex.com/docker"]
    assert urls(mcp_server.search_bookmarks("%_")) == ["https://ex.com/net"]   # 萬用字元當一般字
    with pytest.raises(ToolError):
        mcp_server.search_bookmarks("   ")


def test_get_article(kb):
    a = mcp_server.get_article("https://ex.com/docker")
    assert a["doc"].startswith("容器被") and a["key_points"] == ["看 memory.max"] and a["explore"] == ["cgroup v2"]
    for url in ("https://ex.com/dead", "https://ex.com/nope"):    # 沒整理完成的、不存在的都不給
        with pytest.raises(ToolError):
            mcp_server.get_article(url)


def test_db_is_read_only_and_main_only(kb):
    with mcp_server._db() as conn:
        assert [r["name"] for r in conn.execute("PRAGMA database_list")] == ["main"]
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute("DELETE FROM articles")


def test_missing_db_is_not_created(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_server, "DB_FILE", tmp_path / "nope.db")
    with pytest.raises(sqlite3.OperationalError):
        mcp_server.search_bookmarks("docker")
    assert not (tmp_path / "nope.db").exists()


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_tools_over_protocol(kb):
    async with Client(mcp_server.mcp) as c:
        assert {t.name for t in (await c.list_tools()).tools} == {"search_bookmarks", "get_article"}
        r = await c.call_tool("search_bookmarks", {"query": "137"})
        assert not r.is_error and "https://ex.com/docker" in r.content[0].text
