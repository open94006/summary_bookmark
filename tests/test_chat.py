"""聊天室：網址偵測、切塊、檢索、API 與串流回答。網路與 Ollama 全部換成假的"""

import json
from types import SimpleNamespace

import pytest

import app as webapp
import ingest
import rag

KEYWORDS = ["Slowloris", "Docker", "Grid"]


def fake_embed(model, input, options=None):
    """每個關鍵字一維：問 Docker 就會最像講 Docker 的那塊"""
    return {"embeddings": [[t.count(k) + 0.01 for k in KEYWORDS] for t in input]}


def test_find_urls():
    text = "看這篇https://ex.com/a?b=1，還有(https://en.wikipedia.org/wiki/Foo_(bar))。再一次 https://ex.com/a?b=1."
    assert rag.find_urls(text) == ["https://ex.com/a?b=1", "https://en.wikipedia.org/wiki/Foo_(bar)"]


def test_chunk_text():
    paras = ["甲" * 300, "乙" * 300, "丙" * 300, "丁" * 2000]
    chunks = rag.chunk_text("\n\n".join(paras), size=800)
    assert chunks[0] == "甲" * 300 + "\n" + "乙" * 300          # 段落裝箱、不拆開
    assert all(len(c) <= 800 for c in chunks)
    assert "".join(chunks).replace("\n", "") == "".join(paras)  # 一個字都沒掉


def test_wikipedia_footnotes_dropped(monkeypatch):
    """維基百科的 [4] 註腳會被模型照抄成來源編號 → 抽正文前就拿掉;程式碼的 arr[0] 要留著"""
    sup = '<sup id="cite_ref-4" class="reference"><a href="#cite_note-4">[4]</a></sup>'
    paras = "".join(f"<p>Point {i}: Varnish has been recommended{sup} to mitigate it, see arr[0].</p>" for i in range(5))
    html = f"<html><body><article>{paras}</article></body></html>"
    monkeypatch.setattr(ingest.trafilatura, "fetch_url", lambda url: html)
    content, status, _ = ingest.fetch_content("https://en.wikipedia.org/wiki/Slowloris")
    assert status == "ok" and "[4]" not in content["body"]
    assert "recommended to mitigate it, see arr[0]." in content["body"]


@pytest.fixture
def client(tmp_path, monkeypatch):
    kb = tmp_path / "kb.db"
    conn = ingest.connect(kb)
    ingest.save(conn, {"title": "Slowloris 防禦", "url": "https://ex.com/slowloris", "add_date": 1},
                status="ok", category="資安", body="Slowloris 是慢速攻擊。\n" * 5)
    conn.close()

    fetched, prompts, chat_kwargs, chat_options = [], [], [], []

    def fake_fetch(url, allow_gov=False):
        fetched.append((url, allow_gov))
        if "dead" in url:
            return None, "fetch_fail", "下載失敗或逾時"
        return {"title": "Docker 入門", "body": "Docker 是容器。\n" * 5,
                "author": "", "published": "", "image": ""}, "ok", ""

    def fake_chat(model, messages, stream, options, **kw):
        prompts.append(messages)
        chat_kwargs.append(kw)
        chat_options.append(options)
        return iter([{"message": {"thinking": "先想想", "content": ""}},
                     {"message": {"content": "根據來源，"}}, {"message": {"content": "答案是软"}},
                     {"message": {"content": "件 [1]"}}])

    monkeypatch.setattr(webapp, "DB_FILE", str(kb))
    monkeypatch.setattr(webapp, "CHAT_DB_FILE", str(tmp_path / "chat.db"))
    monkeypatch.setattr(webapp, "READONLY", False)
    monkeypatch.setattr(ingest, "fetch_content", fake_fetch)
    monkeypatch.setattr(rag.ollama, "embed", fake_embed)
    monkeypatch.setattr(rag.ollama, "chat", fake_chat)
    monkeypatch.setattr(rag.ollama, "show", lambda m: SimpleNamespace(
        capabilities=["completion", "thinking"] if m == "thinker" else ["completion"]))
    rag.capabilities.cache_clear()
    c = webapp.app.test_client()
    c.fetched, c.prompts, c.chat_kwargs, c.chat_options = fetched, prompts, chat_kwargs, chat_options
    return c


def new_thread(c):
    return c.post("/api/threads", json={}).get_json()["id"]


def add(c, tid, url):
    return c.post(f"/api/threads/{tid}/sources", json={"url": url}).get_json()


def ask(c, tid, text, history=(), **extra):
    msgs = [{"role": r, "text": t} for r, t in history] + [{"role": "user", "text": text}]
    r = c.post(f"/api/threads/{tid}/chat", json={"messages": msgs, **extra})
    assert r.status_code == 200 and r.mimetype == "application/x-ndjson"
    return [json.loads(line) for line in r.get_data(as_text=True).splitlines()]


def of(events, kind):
    return [e for e in events if e["type"] == kind]


# ---------- 對話 ----------

def test_thread_crud(client):
    tid = new_thread(client)
    assert [t["id"] for t in client.get("/api/threads").get_json()] == [tid]
    assert client.patch(f"/api/threads/{tid}", json={"title": "資安筆記"}).status_code == 204
    assert client.get(f"/api/threads/{tid}").get_json()["title"] == "資安筆記"
    assert client.patch(f"/api/threads/{tid}", json={"status": "hacked"}).status_code == 400
    assert client.delete(f"/api/threads/{tid}").status_code == 204
    assert client.get(f"/api/threads/{tid}").status_code == 404


def test_messages_roundtrip_and_update(client):
    tid = new_thread(client)
    user = {"id": "m1", "role": "user", "content": [{"type": "text", "text": "嗨"}]}
    bot = {"id": "m2", "role": "assistant", "content": [{"type": "text", "text": "初稿"}]}
    for item in ({"parentId": None, "message": user}, {"parentId": "m1", "message": bot}):
        assert client.post(f"/api/threads/{tid}/messages", json=item).status_code == 204
    bot["content"][0]["text"] = "定稿"
    client.post(f"/api/threads/{tid}/messages", json={"parentId": "m1", "message": bot})
    rows = client.get(f"/api/threads/{tid}/messages").get_json()
    assert [(r["parentId"], r["message"]["id"]) for r in rows] == [(None, "m1"), ("m1", "m2")]
    assert rows[1]["message"]["content"][0]["text"] == "定稿"


def test_api_only_takes_json(client):
    # 跨站表單只能送 form/text 這幾種 Content-Type → 一律拒收
    assert client.post("/api/threads", data={"x": "1"}).status_code == 415


def test_readonly_closes_api_and_chat(client, monkeypatch):
    monkeypatch.setattr(webapp, "READONLY", True)
    assert client.get("/api/threads").status_code == 403
    r = client.get("/")
    assert r.status_code == 302 and r.headers["Location"].endswith("/library")


# ---------- 來源 ----------

def test_source_from_library_is_not_refetched(client):
    tid = new_thread(client)
    [s] = add(client, tid, "https://ex.com/slowloris")
    assert s["n"] == 1 and s["status"] == "ok" and s["title"] == "Slowloris 防禦"
    assert client.fetched == []


def test_source_fetch_ok_and_fail(client):
    tid = new_thread(client)
    add(client, tid, "https://ex.com/docker")
    srcs = add(client, tid, "https://ex.com/dead")
    assert [(s["n"], s["status"]) for s in srcs] == [(1, "ok"), (2, "fetch_fail")]
    assert srcs[0]["title"] == "Docker 入門" and srcs[1]["reason"] == "下載失敗或逾時"
    assert all(allow_gov for _, allow_gov in client.fetched)   # 親手丟的網址不再問政府網站
    assert add(client, tid, "ftp://ex.com/x") == {"error": "找不到 http/https 網址"}


def test_add_several_sources_at_once(client):
    tid = new_thread(client)
    srcs = add(client, tid, "https://ex.com/slowloris\nhttps://ex.com/docker。")
    assert [s["url"] for s in srcs] == ["https://ex.com/slowloris", "https://ex.com/docker"]


def test_remove_source(client):
    tid = new_thread(client)
    add(client, tid, "https://ex.com/docker")
    r = client.delete(f"/api/threads/{tid}/sources", query_string={"url": "https://ex.com/docker"})
    assert r.get_json() == []


def test_library_search(client):
    assert [a["url"] for a in client.get("/api/library", query_string={"q": "資安"}).get_json()] \
        == ["https://ex.com/slowloris"]
    assert client.get("/api/library", query_string={"q": "不存在"}).get_json() == []


# ---------- 回答 ----------

def test_retrieve_ranks_by_similarity(client):
    tid = new_thread(client)
    add(client, tid, "https://ex.com/slowloris")
    add(client, tid, "https://ex.com/docker")
    conn = rag.connect(webapp.DB_FILE, webapp.CHAT_DB_FILE)
    for u in ("https://ex.com/slowloris", "https://ex.com/docker"):
        rag.index(conn, u)
    assert rag.retrieve(conn, ["https://ex.com/slowloris", "https://ex.com/docker"], "Docker", k=1)[0]["url"] \
        == "https://ex.com/docker"


def test_chat_cites_numbered_sources(client):
    tid = new_thread(client)
    add(client, tid, "https://ex.com/slowloris")
    add(client, tid, "https://ex.com/docker")
    events = ask(client, tid, "Docker 是什麼？")
    assert [e["text"] for e in of(events, "status")] == ["建立索引中（2 個來源）…", "搜尋相關段落…", "閱讀來源、撰寫回答中…"]
    assert [s["n"] for s in of(events, "sources")[0]["sources"]] == [1, 2]
    prompt = client.prompts[0][-1]["content"]
    assert "[2] Docker 入門" in prompt and prompt.endswith("問題：Docker 是什麼？")
    # 「软」「件」分兩段來也轉成「軟體」，而且串流送出的字跟最後的全文一字不差（前端才不會整段重打）
    assert "".join(e["delta"] for e in of(events, "text")) == of(events, "done")[0]["text"] == "根據來源，答案是軟體 [1]"
    assert "建立索引中" not in json.dumps(ask(client, tid, "再說一次"), ensure_ascii=False)  # 索引建過就不重建


def test_chat_url_in_message_becomes_source_and_scope(client):
    tid = new_thread(client)
    add(client, tid, "https://ex.com/slowloris")
    events = ask(client, tid, "https://ex.com/docker 這篇在講什麼")
    assert of(events, "status")[0]["text"] == "正在讀取 ex.com…"
    assert [s["url"] for s in of(events, "sources")[0]["sources"]] == ["https://ex.com/docker"]   # 只看貼的那篇
    assert [s["n"] for s in client.get(f"/api/threads/{tid}/sources").get_json()] == [1, 2]


def test_chat_url_only_summarises(client):
    tid = new_thread(client)
    ask(client, tid, "https://ex.com/docker")
    assert client.prompts[0][-1]["content"].endswith("問題：請用條列整理這些來源的重點。")


def test_chat_url_only_dead_skips_model(client):
    tid = new_thread(client)
    events = ask(client, tid, "https://ex.com/dead")
    assert "無法讀取 https://ex.com/dead:下載失敗或逾時" in of(events, "done")[0]["text"]
    assert client.prompts == []


def test_chat_without_sources_uses_general_prompt(client):
    tid = new_thread(client)
    ask(client, tid, "你好")
    assert client.prompts[0][0]["content"] == rag.NO_SOURCE


def test_think_only_sent_to_thinking_models(client):
    tid = new_thread(client)
    events = ask(client, tid, "你好", model="thinker", think=True)
    assert of(events, "reasoning")[0]["delta"] == "先想想"
    ask(client, tid, "你好", model="plain", think=True)          # 不支援 thinking 的模型不能帶 think,Ollama 會報錯
    assert client.chat_kwargs == [{"think": True}, {}]


def test_models_that_cannot_stop_thinking_always_get_think(client, monkeypatch):
    monkeypatch.setattr(rag, "ALWAYS_THINK", {"thinker"})
    ask(client, new_thread(client), "你好", model="thinker", think=False)
    assert client.chat_kwargs == [{"think": True}]


def test_chat_reports_ollama_down(client, monkeypatch):
    def down(**kw):
        raise ConnectionError("Failed to connect to Ollama")
    monkeypatch.setattr(rag.ollama, "chat", down)
    tid = new_thread(client)
    assert of(ask(client, tid, "你好"), "error")[0]["message"] == "連不上 Ollama，請先啟動 Ollama 再試一次"


def test_chat_rejects_bad_payload(client):
    tid = new_thread(client)
    r = client.post(f"/api/threads/{tid}/chat", json={"messages": [{"role": "assistant", "text": "x"}]})
    assert r.status_code == 400
    assert client.post("/api/threads/nope/chat", json={"messages": []}).status_code == 404


def test_memories_go_into_every_answer(client):
    r = client.post("/api/memories", json={"text": "  我是後端工程師  "})
    assert [m["text"] for m in r.get_json()] == ["我是後端工程師"]
    assert client.post("/api/memories", json={"text": " "}).status_code == 400
    tid = new_thread(client)
    add(client, tid, "https://ex.com/docker")
    ask(client, tid, "Docker 是什麼？")                       # 有來源
    ask(client, new_thread(client), "你好")                        # 沒來源的對話也要帶
    assert all("我是後端工程師" in p[0]["content"] for p in client.prompts)
    assert client.delete(f"/api/memories/{r.get_json()[0]['id']}").get_json() == []
    ask(client, tid, "Docker 是什麼？")                       # 刪掉後下一題就不帶
    assert "我是後端工程師" not in client.prompts[-1][0]["content"]


def test_model_menu_lists_every_installed_chat_model(client, monkeypatch):
    installed = ["brand-new:7b", "gpt-oss:120b-cloud", "kimi-k2:cloud", "qwen3:4b", "taide-2602:latest",
                 "qwen3-embedding:0.6b", "gemma4:12b", "qwen3.5:9b"]
    caps = {"taide-2602:latest": ["completion"], "qwen3-embedding:0.6b": ["embedding"]}
    monkeypatch.setattr(rag.ollama, "list", lambda: SimpleNamespace(
        models=[SimpleNamespace(model=m) for m in installed]))
    monkeypatch.setattr(rag.ollama, "show", lambda m: SimpleNamespace(
        capabilities=caps.get(m, ["completion", "thinking"])))
    rag.capabilities.cache_clear()
    r = client.get("/api/models").get_json()
    # 實測過的照 CHAT_MODELS 排前面，其他接在後面；embedding、雲端模型與沒裝的（granite）不出現
    assert r["models"] == ["qwen3.5:9b", "gemma4:12b", "taide-2602:latest", "brand-new:7b", "qwen3:4b"]
    assert r["thinking"] == ["qwen3.5:9b", "gemma4:12b", "brand-new:7b", "qwen3:4b"] and r["default"] == "qwen3.5:9b"


def test_each_model_gets_its_own_context(client, monkeypatch):
    monkeypatch.setitem(rag.CHAT_MODELS, "plain", 4096)
    ask(client, new_thread(client), "你好", model="plain")
    ask(client, new_thread(client), "你好", model="unknown")
    assert [o["num_ctx"] for o in client.chat_options] == [4096, rag.NUM_CTX]


def test_eli15_command_only_changes_this_answer(client):
    tid = new_thread(client)
    assert client.get("/api/commands").get_json()[0]["id"] == "eli15"
    ask(client, tid, "/eli15 什麼是 DNS？")
    system, question = client.prompts[0][0]["content"], client.prompts[0][-1]["content"]
    assert "15 歲" in system and question == "什麼是 DNS？"          # 指令拿掉才拿去問、去檢索
    ask(client, tid, "那 IP 呢？", history=[("user", "/eli15 什麼是 DNS？"), ("assistant", "DNS 像電話簿")])
    assert "15 歲" not in client.prompts[1][0]["content"]            # 下一題就恢復正常
    assert client.prompts[1][1]["content"] == "什麼是 DNS？"         # 歷史裡的指令也不帶給模型


def test_bare_command_redoes_last_answer_or_asks_for_question(client):
    events = ask(client, new_thread(client), "/eli15")
    assert "後面接你的問題" in of(events, "done")[0]["text"] and client.prompts == []
    ask(client, new_thread(client), "/eli15", history=[("user", "DNS 是什麼"), ("assistant", "DNS 是…")])
    assert "重新解釋" in client.prompts[0][-1]["content"]


def test_unknown_slash_is_plain_text():
    assert rag.split_command("/etc/hosts 是什麼") == (None, "/etc/hosts 是什麼")
    assert rag.split_command("/eli15") == ("eli15", "")


@pytest.mark.parametrize("cmd, marker", [("steps", "前置條件"), ("code", "可以直接執行"), ("quiz", "## 解答")])
def test_each_command_adds_its_own_rules(client, cmd, marker):
    assert cmd in [c["id"] for c in client.get("/api/commands").get_json()]
    ask(client, new_thread(client), f"/{cmd} 怎麼用 Docker？")
    assert marker in client.prompts[0][0]["content"] and client.prompts[0][-1]["content"] == "怎麼用 Docker？"


def test_bare_quiz_works_with_sources_only(client):
    tid = new_thread(client)
    client.post(f"/api/threads/{tid}/sources", json={"url": "https://ex.com/docker"})
    ask(client, tid, "/quiz")
    assert "出題" in client.prompts[0][-1]["content"]


# ---------- 關鍵字索引（FTS5 trigram） ----------

def _fts_count(conn, url=None):
    sql, args = "SELECT count(*) FROM chat.chunks_fts", ()
    if url:
        sql, args = sql + " WHERE url = ?", (url,)
    return conn.execute(sql, args).fetchone()[0]


def _add_indexed(conn, url, body):
    conn.execute("INSERT INTO chat.sources (url, title, body, status) VALUES (?, '測試', ?, 'ok')", (url, body))
    rag.index(conn, url)


def test_fts_follows_chunks_and_reindex_does_not_duplicate(client):
    conn = rag.connect(webapp.DB_FILE, webapp.CHAT_DB_FILE)
    assert _fts_count(conn) == 0
    url = "https://ex.com/oom"
    _add_indexed(conn, url, "Docker 容器被砍掉時 exit code 是 137。\n" * 200)
    n = conn.execute("SELECT count(*) FROM chat.chunks WHERE url = ?", (url,)).fetchone()[0]
    assert n > 1 and _fts_count(conn, url) == n
    rag.index(conn, url)
    assert _fts_count(conn, url) == n


def test_fts_backfills_old_chat_db(client):
    """加上索引前就存在的 chat.db:有段落、沒有 FTS 列 → connect() 補齊"""
    conn = rag.connect(webapp.DB_FILE, webapp.CHAT_DB_FILE)
    _add_indexed(conn, "https://ex.com/a", "第一篇。\n" * 300)
    _add_indexed(conn, "https://ex.com/b", "第二篇。\n" * 300)
    conn.execute("DELETE FROM chat.chunks_fts")
    conn.commit()
    conn.close()
    conn = rag.connect(webapp.DB_FILE, webapp.CHAT_DB_FILE)
    assert _fts_count(conn) == conn.execute("SELECT count(*) FROM chat.chunks").fetchone()[0] > 2
    conn.close()
    conn = rag.connect(webapp.DB_FILE, webapp.CHAT_DB_FILE)   # 再連一次不會補第二份
    assert _fts_count(conn) == conn.execute("SELECT count(*) FROM chat.chunks").fetchone()[0]


def test_fts_matches_error_codes_and_chinese_words(client):
    conn = rag.connect(webapp.DB_FILE, webapp.CHAT_DB_FILE)
    _add_indexed(conn, "https://ex.com/pg", "連線數爆掉時會看到 SQLSTATE 53300。\n要用 PgBouncer 當連線池。")
    _add_indexed(conn, "https://ex.com/k8s", "Pod 狀態顯示 OOMKilled。\n容器編排工具會重啟它。")

    def match(q):
        return {r["url"] for r in conn.execute("SELECT url FROM chat.chunks_fts WHERE chunks_fts MATCH ?", (q,))}

    assert match('"53300"') == {"https://ex.com/pg"}
    assert match('"oomkilled"') == {"https://ex.com/k8s"}          # 不分大小寫
    assert match('"容器編排"') == {"https://ex.com/k8s"}            # 句子中間的中文詞
    assert match('"連線池"') == {"https://ex.com/pg"}


# ---------- 混合檢索（向量 + 關鍵字，RRF） ----------

def test_rrf_keeps_top_of_each_ranking():
    a, b, c, d, e, f = ({"url": u, "idx": 0} for u in "abcdef")
    top = rag.rrf([[a, b, c], [d, e, f]], k=2)
    assert {r["url"] for r in top} == {"a", "d"}                  # 兩邊各自的第一名都進前 K
    assert rag.rrf([[a, b], [b, a], [b]], k=1)[0]["url"] == "b"    # 多份排名都有的勝出


def test_hybrid_finds_error_code_vector_misses(client):
    """假 embedding 看不懂 53300(兩篇向量一樣)→ 靠關鍵字把正確的那篇排到第一"""
    conn = rag.connect(webapp.DB_FILE, webapp.CHAT_DB_FILE)
    _add_indexed(conn, "https://ex.com/other", "連線池的設定方式。")
    _add_indexed(conn, "https://ex.com/pg", "連線數爆掉時會看到 SQLSTATE 53300。")
    urls = ["https://ex.com/other", "https://ex.com/pg"]
    assert rag._vector_ranked(conn, urls, "53300 是什麼")[0]["url"] == "https://ex.com/other"
    assert rag.retrieve(conn, urls, "53300 是什麼", k=1)[0]["url"] == "https://ex.com/pg"


@pytest.mark.parametrize("q", ['"53300', "NEAR(", "*", "a AND OR NOT", 'title:"x" -y', "(((", '""""'])
def test_fts_special_characters_do_not_break_query(client, q):
    conn = rag.connect(webapp.DB_FILE, webapp.CHAT_DB_FILE)
    _add_indexed(conn, "https://ex.com/pg", "SQLSTATE 53300 NEAR AND")
    assert rag.retrieve(conn, ["https://ex.com/pg"], q)               # 不報錯，而且有結果


def test_short_chinese_falls_back_to_vector(client):
    conn = rag.connect(webapp.DB_FILE, webapp.CHAT_DB_FILE)
    _add_indexed(conn, "https://ex.com/cache", "快取要設定 Cache-Control。")
    assert rag.fts_terms("快取？") == ""
    assert [r["url"] for r in rag.retrieve(conn, ["https://ex.com/cache"], "快取？")] == ["https://ex.com/cache"]


def test_fts_terms():
    assert rag.fts_terms("exit code 137 代表什麼") == '"exit" OR "code" OR "137" OR "代表什麼"'
    assert rag.fts_terms("max_prepared_statements 和 v1.21") == '"max_prepared_statements" OR "v1.21"'
