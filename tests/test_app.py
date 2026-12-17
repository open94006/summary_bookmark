"""app.py 路由測試:暫存 DB + Flask test client,背景子行程 mock 掉"""

import json

import pytest
from bs4 import BeautifulSoup

import app as webapp
import ingest


@pytest.fixture
def client(tmp_path, monkeypatch):
    db = tmp_path / "kb.db"
    conn = ingest.connect(db)
    ingest.save(conn, {"title": "Slowloris 防禦", "url": "https://ex.com/slowloris", "add_date": 2},
                status="ok", category="資安", doc="## 背景\n講 Slowloris", doc_model="qwen3:4b",
                tags=json.dumps(["Slowloris", "C#"], ensure_ascii=False))
    ingest.save(conn, {"title": "CSS Grid 入門", "url": "https://ex.com/grid", "add_date": 1},
                status="ok", category="前端", doc="Grid 版面", doc_model="taide-2602",
                tags=json.dumps(["CSS"]))
    ingest.save(conn, {"title": "壞掉的連結", "url": "https://ex.com/dead"},
                status="fetch_fail", reason="下載失敗或逾時")
    conn.close()

    calls = []
    monkeypatch.setattr(webapp, "DB_FILE", str(db))
    monkeypatch.setattr(webapp, "READONLY", False)
    monkeypatch.setattr(webapp.subprocess, "Popen", lambda *a, **k: calls.append(a[0]))
    c = webapp.app.test_client()
    c.popen_calls = calls
    c.db = db
    return c


def page(c, path="/", **query):
    r = c.get(path, query_string=query)
    return r.status_code, r.get_data(as_text=True)


def rowid(c, url):
    conn = ingest.connect(c.db)
    try:
        return conn.execute("SELECT rowid FROM articles WHERE url=?", (url,)).fetchone()[0]
    finally:
        conn.close()


def count(c):
    conn = ingest.connect(c.db)
    try:
        return conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
    finally:
        conn.close()


# ---------- GET / ----------

def test_index_lists_only_ok(client):
    code, html = page(client)
    assert code == 200
    assert "Slowloris 防禦" in html and "CSS Grid 入門" in html
    assert "壞掉的連結" not in html


@pytest.mark.parametrize("query, shown, hidden", [
    ({"q": "Slowloris"}, "Slowloris 防禦", "CSS Grid 入門"),
    ({"category": "前端"}, "CSS Grid 入門", "Slowloris 防禦"),
    ({"tag": "C#"}, "Slowloris 防禦", "CSS Grid 入門"),
    ({"model": "taide-2602"}, "CSS Grid 入門", "Slowloris 防禦"),
])
def test_index_filters(client, query, shown, hidden):
    _, html = page(client, **query)
    assert shown in html and hidden not in html


def test_fail_list(client):
    _, html = page(client, status="fail")
    assert "壞掉的連結" in html and "Slowloris 防禦" not in html


def test_readonly_hides_fail_list(client, monkeypatch):
    monkeypatch.setattr(webapp, "READONLY", True)
    _, html = page(client, status="fail")
    assert "壞掉的連結" not in html and "https://ex.com/dead" not in html
    assert "未成功" not in html


# ---------- GET /a/<id> ----------

def test_detail(client):
    code, html = page(client, f"/a/{rowid(client, 'https://ex.com/slowloris')}")
    assert code == 200
    assert "<h2>背景</h2>" in html   # Markdown 有轉成 HTML


def test_detail_404(client):
    assert page(client, "/a/9999")[0] == 404


def test_readonly_detail_hides_failed(client, monkeypatch):
    monkeypatch.setattr(webapp, "READONLY", True)
    assert page(client, f"/a/{rowid(client, 'https://ex.com/dead')}")[0] == 404
    assert page(client, f"/a/{rowid(client, 'https://ex.com/slowloris')}")[0] == 200


# ---------- POST /add ----------

def test_add_url_seeds_and_spawns(client):
    r = client.post("/add", data={"url": "https://ex.com/new"})
    assert r.status_code == 302
    assert count(client) == 4
    assert len(client.popen_calls) == 1 and "ingest.py" in client.popen_calls[0]


def test_add_existing_url_does_not_spawn(client):
    client.post("/add", data={"url": "https://ex.com/grid"})
    assert count(client) == 3 and client.popen_calls == []


@pytest.mark.parametrize("url", ["ftp://ex.com/a", "javascript:alert(1)", "file:///etc/passwd"])
def test_add_rejects_non_http(client, url):
    client.post("/add", data={"url": url})
    assert count(client) == 3 and client.popen_calls == []


def test_add_rejects_unknown_model(client):
    client.post("/add", data={"url": "https://ex.com/new", "doc_model": "evil; rm -rf"})
    assert count(client) == 3 and client.popen_calls == []


def test_add_readonly(client, monkeypatch):
    monkeypatch.setattr(webapp, "READONLY", True)
    r = client.post("/add", data={"url": "https://ex.com/new"})
    assert r.status_code == 302
    assert count(client) == 3 and client.popen_calls == []


# ---------- 詳情頁 HTML 消毒(BM-12) ----------

def doc_section(c, doc):
    conn = ingest.connect(c.db)
    ingest.save(conn, {"title": "注入測試", "url": "https://ex.com/inject"}, status="ok", doc=doc)
    conn.close()
    _, html = page(c, f"/a/{rowid(c, 'https://ex.com/inject')}")
    return html.split('<section class="doc">', 1)[1].split("</section>", 1)[0]


@pytest.mark.parametrize("payload", [
    "<script>alert(1)</script>",
    '<img src=x onerror="alert(1)">',
    '<a href="javascript:alert(1)">點我</a>',
    "[點我](javascript:alert(1))",          # Markdown 自己產生的連結:靠 nh3 的 url_schemes 擋
    "[點我](JaVaScRiPt:alert(1))",
    '<iframe src="https://evil.example"></iframe>',
    '<p style="position:fixed">x</p>',
    '<svg onload="alert(1)"></svg>',
])
def test_detail_has_no_live_html(client, payload):
    soup = BeautifulSoup(doc_section(client, f"## 背景\n\n{payload}\n\n正常內文"), "html.parser")
    names = {t.name for t in soup.find_all(True)}
    assert not names & {"script", "img", "iframe", "svg"}
    for t in soup.find_all(True):
        assert not any(a.startswith("on") for a in t.attrs), t
        assert "style" not in t.attrs, t
        assert not t.get("href", "").lower().startswith("javascript"), t


def test_raw_html_shows_as_text(client):
    # 真實案例:MDN CORS 那篇的文檔寫了「<form> 元素」,以前會變成真的 <form> 標籤
    html = doc_section(client, "來自 HTML4.0 的 <form> 元素")
    assert "&lt;form&gt; 元素" in html


def test_detail_keeps_markdown(client):
    doc = ("## 範例\n\n```python\nprint('<b>')\n```\n\n"
           "| 參數 | 說明 |\n|:--|--:|\n| a | b |\n\n[文件](https://docs.python.org)")
    html = doc_section(client, doc)
    assert '<code class="language-python">' in html
    assert "print('&lt;b&gt;')" in html              # 程式碼裡的角括號是文字,不是標籤
    assert "<table>" in html and 'style="text-align:right"' in html   # nh3 會把 style 正規化
    assert 'href="https://docs.python.org"' in html


def test_tag_links_are_urlencoded(client):
    _, html = page(client)
    assert 'href="/?tag=C%23"' in html
    _, html = page(client, f"/a/{rowid(client, 'https://ex.com/slowloris')}")
    assert 'href="/?tag=C%23"' in html


# ---------- POST /delete/<id> ----------

def test_delete_failed(client):
    rid = rowid(client, "https://ex.com/dead")
    _, html = page(client, status="fail")
    assert f'action="/delete/{rid}"' in html
    r = client.post(f"/delete/{rid}")
    assert r.status_code == 302 and "status=fail" in r.headers["Location"]
    assert count(client) == 2


def test_delete_refuses_ok_and_pending(client):
    conn = ingest.connect(client.db)
    ingest.seed(conn, [{"title": "處理中", "url": "https://ex.com/pending"}])
    conn.close()
    for url in ["https://ex.com/slowloris", "https://ex.com/pending"]:
        assert client.post(f"/delete/{rowid(client, url)}").status_code == 404
    _, html = page(client, status="fail")
    assert f'action="/delete/{rowid(client, "https://ex.com/pending")}"' not in html
    assert count(client) == 4


def test_delete_missing_and_get(client):
    assert client.post("/delete/9999").status_code == 404
    assert client.get(f"/delete/{rowid(client, 'https://ex.com/dead')}").status_code == 405
    assert count(client) == 3


def test_delete_readonly(client, monkeypatch):
    monkeypatch.setattr(webapp, "READONLY", True)
    assert client.post(f"/delete/{rowid(client, 'https://ex.com/dead')}").status_code == 302
    assert count(client) == 3


# ---------- POST /retry/<id>、/allow-gov/<id>(BM-18) ----------

def add_gov(c):
    conn = ingest.connect(c.db)
    ingest.save(conn, {"title": "政府公告", "url": "https://www.example.gov.tw/a"},
                status="ask_gov", reason="台灣政府網站,待你確認")
    conn.close()
    return rowid(c, "https://www.example.gov.tw/a")


def status_of(c, url):
    conn = ingest.connect(c.db)
    try:
        return conn.execute("SELECT status FROM articles WHERE url=?", (url,)).fetchone()[0]
    finally:
        conn.close()


def test_fail_list_buttons(client):
    gid, did = add_gov(client), rowid(client, "https://ex.com/dead")
    _, html = page(client, status="fail")
    assert f'action="/retry/{did}"' in html and f'action="/retry/{gid}"' in html
    assert f'action="/allow-gov/{gid}"' in html and f'action="/allow-gov/{did}"' not in html


def test_retry_requeues_and_spawns_once(client):
    rid = rowid(client, "https://ex.com/dead")
    for _ in range(3):
        assert client.post(f"/retry/{rid}").status_code == 302
    assert status_of(client, "https://ex.com/dead") == "pending"
    assert len(client.popen_calls) == 1
    cmd = client.popen_calls[0]
    assert "ingest.py" in cmd and cmd[cmd.index("--url") + 1] == "https://ex.com/dead"
    assert "--allow-gov" not in cmd


def test_allow_gov_spawns_with_flag(client):
    gid = add_gov(client)
    assert client.post(f"/allow-gov/{gid}").status_code == 302
    assert status_of(client, "https://www.example.gov.tw/a") == "pending"
    assert len(client.popen_calls) == 1 and "--allow-gov" in client.popen_calls[0]


@pytest.mark.parametrize("path", ["/retry/9999", "/allow-gov/9999"])
def test_requeue_missing_404(client, path):
    assert client.post(path).status_code == 404


def test_allow_gov_rejects_non_gov(client):
    for url in ["https://ex.com/dead", "https://ex.com/slowloris"]:
        assert client.post(f"/allow-gov/{rowid(client, url)}").status_code == 409
    assert status_of(client, "https://ex.com/dead") == "fetch_fail"
    assert client.popen_calls == []


def test_retry_rejects_ok_and_get(client):
    rid = rowid(client, "https://ex.com/slowloris")
    assert client.post(f"/retry/{rid}").status_code == 409
    assert client.get(f"/retry/{rowid(client, 'https://ex.com/dead')}").status_code == 405
    assert client.popen_calls == []


def test_requeue_readonly(client, monkeypatch):
    gid = add_gov(client)
    monkeypatch.setattr(webapp, "READONLY", True)
    for path in [f"/retry/{gid}", f"/allow-gov/{gid}"]:
        assert client.post(path).status_code == 302
    assert status_of(client, "https://www.example.gov.tw/a") == "ask_gov"
    assert client.popen_calls == []
    _, html = page(client, status="fail")
    assert "/retry/" not in html and "/allow-gov/" not in html
