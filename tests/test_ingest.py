"""ingest.py 的測試。不連網、不打模型:trafilatura 與 ollama 一律 monkeypatch 掉"""

import json
import sqlite3
from argparse import Namespace
from pathlib import Path

import pytest

import ingest

FIXTURE = Path(__file__).parent / "fixtures" / "bookmarks.html"


# ---------- 解析 ----------

def test_parse_bookmarks():
    bms = ingest.parse_bookmarks(FIXTURE)
    # javascript: 與 place: 不是網頁,要被濾掉
    assert [b["url"] for b in bms] == [
        "https://securityheaders.com/",
        "https://github.com/Deltik/mod_antiloris",
        "https://letsencrypt.org/zh-tw/",
    ]
    # 標題跨行:內部換行與連續空白要收成單一空白
    assert bms[0]["title"] == "Security Headers Scanner"
    # 巢狀資料夾:子資料夾結束後的連結要回到父層
    assert [b["folder"] for b in bms] == ["Security", "Tools", "Security"]
    # add_date 非數字時給 None,不要炸掉
    assert [b["add_date"] for b in bms] == [1700000001, None, None]


def test_to_tw():
    assert ingest.to_tw("这个软件的网络数据库") == "這個軟體的網路資料庫"


# ---------- 略過政策 ----------

@pytest.mark.parametrize("url, reason", [
    ("https://www.instagram.com/p/abc", "社群網站"),
    ("https://www.threads.com/@someone", "社群網站"),
    ("https://chatgpt.com/c/123", "AI 問答網站"),
    ("https://claude.ai/chat/123", "AI 問答網站"),
    ("https://liondesign.example.com/admin", "工作環境"),
    ("https://shopnex.example.com/orders", "工作環境"),
    ("https://shopee.tw/product/1", "購物網站"),
    ("https://www.ecpay.com.tw/checkout", "金流相關"),
    ("https://example.com/login", "登入牆"),
])
def test_policy_skip_hits(url, reason):
    hit = ingest.policy_skip(url)
    assert hit and hit[1] == reason


@pytest.mark.parametrize("url", [
    "https://blog.miniasp.com/post/2009/01/16/Web-developer-should-know-about-HTTP-Status-Code",
    "https://github.com/Deltik/mod_antiloris",
    "https://securityheaders.com/",
    "https://letsencrypt.org/zh-tw/",
    "http://trilliums.blog.fc2.com/blog-entry-11.html",
])
def test_policy_skip_keeps_articles(url):
    assert ingest.policy_skip(url) is None


def test_policy_skip_status():
    assert ingest.policy_skip("https://app.zerossl.com/dashboard") == ("skip_login", "登入牆")
    assert ingest.policy_skip("https://shopee.tw/x") == ("skip_policy", "購物網站")


def test_is_gov():
    assert ingest.is_gov("https://www.moda.gov.tw/press/1")
    assert not ingest.is_gov("https://github.com/x")


# ---------- 清理 ----------

@pytest.mark.parametrize("raw, want", [
    ("```markdown\n# 標題\n內文\n```", "# 標題\n內文"),
    ("- 重點\n\n```markdown\n## 背景\n內文", "- 重點\n\n## 背景\n內文"),
    ("## 範例\n```python\nprint(1)\n```\n結尾", "## 範例\n```python\nprint(1)\n```\n結尾"),
    ("```markdown\n## 範例\n```python\nprint(1)\n```\n```", "## 範例\n```python\nprint(1)\n```"),
])
def test_clean_doc(raw, want):
    assert ingest.clean_doc(raw) == want


@pytest.mark.parametrize("raw, want", [
    ("javascript:alert(1)", ""),
    ("data:image/png;base64,xx", ""),
    ("/img/a.png", "https://ex.com/img/a.png"),
    ("//cdn.ex.com/a.png", "https://cdn.ex.com/a.png"),
    (None, ""),
])
def test_clean_image(raw, want):
    assert ingest.clean_image("https://ex.com/p", raw) == want


# ---------- DB ----------

def test_connect_migrates_old_table(tmp_path):
    old = tmp_path / "old.db"
    with sqlite3.connect(old) as c:
        c.execute("CREATE TABLE articles (url TEXT PRIMARY KEY, title TEXT)")
        c.execute("INSERT INTO articles VALUES ('https://ex.com', '舊資料')")
    c = ingest.connect(old)
    assert "image" in {r["name"] for r in c.execute("PRAGMA table_info(articles)")}
    assert c.execute("SELECT title FROM articles").fetchone()[0] == "舊資料"
    c.close()


def test_seed_does_not_overwrite(tmp_path):
    conn = ingest.connect(tmp_path / "kb.db")
    bm = {"title": "t", "url": "https://ex.com/a"}
    ingest.save(conn, bm, status="ok", doc="已完成")
    assert ingest.seed(conn, [bm, {"title": "n", "url": "https://ex.com/b"}]) == 1
    assert conn.execute("SELECT doc FROM articles WHERE url=?", (bm["url"],)).fetchone()[0] == "已完成"


# ---------- run():mock 掉網路與模型 ----------

URL = "https://example.com/post"
BODY = "這是一篇講 HTTP 狀態碼的文章。" * 20


def fake_chat(model, messages, format, options, **kw):
    if format is ingest.DOC_SCHEMA:
        # 故意混簡體,驗證 opencc 有轉
        data = {"doc": "这个软件" + "內" * 300, "key_points": ["一", "二", "三"],
                "explore": ["甲", "乙", "丙"]}
    else:
        data = {"category": "後端", "tags": ["HTTP", "狀態碼", "网络"]}
    return {"message": {"content": json.dumps(data, ensure_ascii=False)}}


@pytest.fixture
def web(monkeypatch):
    """預設:下載成功、擷取到正文、模型正常回應。個別測試再覆寫"""
    monkeypatch.setattr(ingest.trafilatura, "fetch_url", lambda url: "<html></html>")
    monkeypatch.setattr(ingest.trafilatura, "extract", lambda *a, **k: json.dumps(
        {"text": BODY, "author": "作者", "date": "2024-01-01", "image": "/cover.png"}))
    monkeypatch.setattr(ingest.ollama, "chat", fake_chat)
    return monkeypatch


def run(tmp_path, url=URL):
    db = tmp_path / "kb.db"
    ingest.run(Namespace(file=None, db=db, url=url, limit=None, retry=False, allow_gov=False,
                         doc_model=ingest.DEFAULT_DOC_MODEL, tag_model=ingest.DEFAULT_TAG_MODEL))
    conn = ingest.connect(db)
    return dict(conn.execute("SELECT * FROM articles WHERE url=?", (url,)).fetchone())


def test_run_ok(web, tmp_path):
    row = run(tmp_path)
    assert row["status"] == "ok"
    assert row["doc"].startswith("這個軟體")
    assert json.loads(row["tags"]) == ["HTTP", "狀態碼", "網路"]
    assert row["category"] == "後端"
    assert row["image"] == "https://example.com/cover.png"
    assert len(json.loads(row["explore"])) == 3


def page_titled(web, title):
    web.setattr(ingest.trafilatura, "extract", lambda *a, **k: json.dumps({"title": title, "text": BODY}))


@pytest.mark.parametrize("title, want", [
    ("Day 5 - Spring IoC 簡介", "Day 5 - Spring IoC 簡介"),
    ("MySQL PRIMARY KEY 主键", "MySQL PRIMARY KEY 主鍵"),
    ("Ollama 官方文件 – 入門 🦙", "Ollama 官方文件 – 入門 🦙"),   # 沒有簡體字就不動,不然會變「官方檔案」
    ("", URL),                                                    # 網頁沒標題 → 留著網址
])
def test_run_replaces_url_title(web, tmp_path, title, want):
    page_titled(web, title)
    assert run(tmp_path)["title"] == want


def test_run_keeps_bookmark_title(web, tmp_path):
    """書籤檔帶進來的標題是使用者自己存的,不能被網頁標題蓋掉"""
    page_titled(web, "網頁的標題")
    conn = ingest.connect(tmp_path / "kb.db")
    ingest.seed(conn, [{"title": "我自己取的", "url": URL}])
    conn.close()
    assert run(tmp_path)["title"] == "我自己取的"


def test_run_fetch_fail(web, tmp_path):
    web.setattr(ingest.trafilatura, "fetch_url", lambda url: None)
    row = run(tmp_path)
    assert (row["status"], row["reason"]) == ("fetch_fail", "下載失敗或逾時")


def test_run_ai_fail_keeps_body(web, tmp_path):
    def boom(**kw):
        raise ConnectionError("ollama down")
    web.setattr(ingest.ollama, "chat", boom)
    row = run(tmp_path)
    assert row["status"] == "ai_fail"
    assert row["body"] == BODY   # 正文已抓到,下次重試不用重新下載也看得到內容


def test_run_skip_policy_never_fetches(web, tmp_path):
    def no_fetch(url):
        raise AssertionError("命中略過規則就不該下載")
    web.setattr(ingest.trafilatura, "fetch_url", no_fetch)
    row = run(tmp_path, "https://shopee.tw/product/1")
    assert (row["status"], row["reason"]) == ("skip_policy", "購物網站")


def test_run_gov_without_tty_asks_later(web, tmp_path):
    # pytest 底下 stdin 不是 tty → 問不到人,標成 ask_gov
    row = run(tmp_path, "https://www.moda.gov.tw/press/1")
    assert row["status"] == "ask_gov"


# ---------- --url 只處理那一筆(BM-17) ----------

OTHER = "https://example.com/other"


def run_url(tmp_path, retry=False, **existing):
    """existing:{url: status} 先寫進 DB,再跑 --url URL。回傳跑完後各筆的 status"""
    db = tmp_path / "kb.db"
    conn = ingest.connect(db)
    for u, st in existing.items():
        ingest.save(conn, {"title": u, "url": u}, status=st)
    conn.close()
    ingest.run(Namespace(file=None, db=db, url=URL, limit=None, retry=retry, allow_gov=False,
                         doc_model=ingest.DEFAULT_DOC_MODEL, tag_model=ingest.DEFAULT_TAG_MODEL))
    conn = ingest.connect(db)
    return dict(conn.execute("SELECT url, status FROM articles").fetchall())


def test_url_ignores_other_pending(web, tmp_path):
    assert run_url(tmp_path, **{OTHER: "pending"}) == {OTHER: "pending", URL: "ok"}


def test_url_redoes_failed(web, tmp_path):
    assert run_url(tmp_path, **{URL: "fetch_fail"}) == {URL: "ok"}


def test_url_ok_needs_retry(web, tmp_path):
    calls = []
    web.setattr(ingest.ollama, "chat", lambda **kw: calls.append(1) or fake_chat(**kw))
    run_url(tmp_path, **{URL: "ok"})
    assert calls == []                  # 已完成的不重跑
    run_url(tmp_path, retry=True)
    assert len(calls) == 2              # --retry 才重跑:文檔 + 標籤各一次
