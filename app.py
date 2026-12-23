"""網站：/ 是聊天室（前端在 web/,build 後由這裡服務）、/library 是書籤庫。跑法：flask --app app run"""

import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import markdown
import nh3
from flask import (Flask, Response, abort, g, jsonify, redirect, render_template, request,
                   send_from_directory, url_for)
from markdown.extensions import Extension

import rag
from ingest import DEFAULT_DOC_MODEL, DEFAULT_TAG_MODEL, MODELS, connect, parse_bookmarks, seed

DB_FILE = "kb.db"
CHAT_DB_FILE = "chat.db"   # 對話是私人的，跟會被部署出去的 kb.db 分開
WEB_DIST = Path(__file__).parent / "web" / "dist"
# 雲端（Cloud Run）沒有 Ollama，檔案系統也是暫時的 → 關掉寫入路徑
READONLY = os.environ.get("READONLY") == "1"
app = Flask(__name__)

# doc 是模型讀外部網頁後寫的：網頁裡的提示詞注入可以讓模型吐出 <script>，
# 而 Python-Markdown 會讓原始 HTML 原樣通過 → 只放行 Markdown 會產生的標籤。
# 在顯示時才消毒：DB 存原文，白名單之後要調整也不用重跑或遷移資料。
SANITIZE = dict(
    tags={"h1", "h2", "h3", "h4", "h5", "h6", "p", "br", "hr", "ul", "ol", "li",
          "pre", "code", "blockquote", "strong", "em", "b", "i", "del", "a",
          "table", "thead", "tbody", "tr", "th", "td"},
    attributes={"a": {"href", "title"}, "code": {"class"}, "th": {"style"}, "td": {"style"}},
    url_schemes={"http", "https", "mailto"},
    filter_style_properties={"text-align"},   # tables 擴充用 style 表示欄位對齊
)


class EscapeHtml(Extension):
    """原始 HTML 當文字顯示：文檔裡寫「<form> 元素」要看到字，不是變成真的表單或被消毒吃掉。
    nh3 仍然要留著，擋 [x](javascript:…) 這種 Markdown 自己產生的危險連結"""
    def extendMarkdown(self, md):
        md.preprocessors.deregister("html_block")
        md.inlinePatterns.deregister("html")


def render_doc(doc):
    html = markdown.markdown(doc or "", extensions=["fenced_code", "tables", "sane_lists", EscapeHtml()])
    return nh3.clean(html, **SANITIZE)


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_FILE)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_):
    for key in ("db", "chat"):
        if (conn := g.pop(key, None)):
            conn.close()


def describe(a):
    """描述 = 知識文檔的第一段（模型寫的摘要），去掉 Markdown 符號；還沒有文檔就用正文開頭。
    Jinja 會轉義輸出，文檔裡被注入的 HTML 只會變成文字"""
    for line in (a["doc"] or a["body"] or "").splitlines():
        if line.lstrip().startswith("#"):      # 小標題不算描述
            continue
        # 只拿掉粗體與程式碼記號、開頭的引言/清單符號；底線要留著（mod_reqtimeout 這種名稱）
        if (line := re.sub(r"\*\*|`", "", line).lstrip("> -*").strip()):
            return line[:200]
    return ""


def created(a):
    """建立時間：書籤檔的 ADD_DATE(秒);沒有的（舊資料）退回最後更新時間"""
    if a["add_date"]:
        return datetime.fromtimestamp(a["add_date"]).strftime("%Y-%m-%d")
    return (a["updated_at"] or "")[:10]


app.jinja_env.filters.update(describe=describe, created=created)


@app.route("/library")
def index():
    """書籤紀錄。?q= 搜尋，?category= 分類，?status=fail 看沒抓成功的"""
    q = request.args.get("q", "").strip()
    category = request.args.get("category", "")
    # 雲端版公開：未成功清單含被略過的工作/私人網址，不能露出
    show_fail = not READONLY and request.args.get("status") == "fail"

    where, params = ["status != 'ok'" if show_fail else "status = 'ok'"], []
    if q:
        # ponytail: LIKE 全表掃描。破千筆再改 FTS5 tokenize='trigram'
        where.append("(title LIKE ? OR url LIKE ? OR doc LIKE ? OR body LIKE ?)")
        params += [f"%{q}%"] * 4
    # 分類的筆數跟著搜尋走、但不受目前選的分類影響，才看得出切過去有幾筆
    counts = db().execute(f"SELECT category, COUNT(*) FROM articles WHERE {' AND '.join(where)} "
                          f"GROUP BY 1 ORDER BY 2 DESC, 1", params).fetchall()
    if category:
        where.append("category = ?")
        params.append(category)
    rows = db().execute(f"SELECT rowid, * FROM articles WHERE {' AND '.join(where)} "
                        f"ORDER BY add_date DESC, updated_at DESC", params).fetchall()

    one = lambda sql: db().execute(sql).fetchone()[0]
    pending = one("SELECT COUNT(*) FROM articles WHERE status='pending'")
    processed = one("SELECT COUNT(*) FROM articles WHERE status!='pending'")
    return render_template(
        "list.html", rows=rows, q=q, show_fail=show_fail, pending=pending, processed=processed,
        readonly=READONLY, msg=request.args.get("msg", ""), category=category,
        categories=[(c, n) for c, n in counts if c], total=sum(n for _, n in counts),
        fails=0 if READONLY else one("SELECT COUNT(*) FROM articles WHERE status NOT IN ('ok', 'pending')"),
    )


@app.route("/library/<int:rowid>")
def article(rowid):
    """閱讀頁。只給整理完成的：失敗或被略過的可能是工作、私人網址，雲端版公開，不能露出"""
    a = db().execute("SELECT rowid, * FROM articles WHERE rowid = ? AND status = 'ok'", (rowid,)).fetchone()
    if not a:
        abort(404)
    items = lambda key: [str(x) for x in json.loads(a[key] or "[]")]
    # urlize 靠空白斷詞，「官網：https://…」會認不出網址 → 先把網址前後隔開
    explore = [re.sub(r"(https?://[!-~]+)", r" \1 ", x) for x in items("explore")]
    return render_template("article.html", a=a, doc=render_doc(a["doc"]), points=items("key_points"),
                           explore=explore, tags=items("tags"))


@app.route("/about")
def about():
    """介紹頁：內容全寫在樣板裡，不讀資料庫，雲端唯讀版也能看"""
    return render_template("about.html", readonly=READONLY)


def spawn_ingest(*args):
    """背景跑 ingest.py。stdin 接 /dev/null:flask 從終端機啟動時，子行程才不會繼承 tty
    而停在 ask_gov 的 input() 等一個看不到的回答"""
    subprocess.Popen(
        [sys.executable, "ingest.py", "--db", str(Path(DB_FILE).resolve()), *args],
        cwd=Path(__file__).parent, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


@app.post("/add")
def add():
    """收 URL 或我的最愛檔案 → 登記成 pending → 背景跑 ingest.py。
    ponytail: 直接 Popen 一個子行程，不做 worker daemon。首頁本來就每 15 秒自動刷新，
              進度自然會出現；單人本機用途，這樣就夠"""
    if READONLY:
        return redirect(url_for("index", msg="雲端版唯讀，請在本機新增後重新部署"))

    doc_model = request.form.get("doc_model") or DEFAULT_DOC_MODEL
    if doc_model not in MODELS:
        return redirect(url_for("index", msg="未知的模型"))

    url = (request.form.get("url") or "").strip()
    upload = request.files.get("file")
    conn = connect(DB_FILE)

    if url:
        if urlparse(url).scheme not in ("http", "https"):
            return redirect(url_for("index", msg="網址必須是 http/https"))
        added = seed(conn, [{"title": url, "url": url, "add_date": int(time.time())}])
    elif upload and upload.filename:
        # 存到暫存檔再解析，不信任上傳內容的副檔名
        tmp = Path(tempfile.mkdtemp()) / "bookmarks.html"
        upload.save(tmp)
        try:
            parsed = parse_bookmarks(tmp)
        except Exception as e:
            return redirect(url_for("index", msg=f"書籤檔解析失敗：{e.__class__.__name__}"))
        if not parsed:
            return redirect(url_for("index", msg="這個檔案裡找不到任何書籤連結"))
        added = seed(conn, parsed)
    else:
        return redirect(url_for("index", msg="請貼上網址或選擇書籤檔"))

    if added:
        spawn_ingest("--doc-model", doc_model, "--tag-model", DEFAULT_TAG_MODEL)
        return redirect(url_for("index", msg=f"已加入 {added} 筆，開始處理"))
    return redirect(url_for("index", msg="這些網址已經在庫裡了"))


@app.post("/delete/<int:rowid>")
def delete(rowid):
    """只刪未成功的。pending 不能刪：背景 ingest 可能正在處理，save() 會把它寫回來。
    ponytail: 硬刪除。重新匯入同一份書籤檔時這筆會再被登記；要永久排除再加黑名單"""
    if READONLY:
        return redirect(url_for("index", msg="雲端版唯讀，不能刪除"))
    conn = connect(DB_FILE)
    try:
        n = conn.execute("DELETE FROM articles WHERE rowid = ? AND status NOT IN ('ok', 'pending')",
                         (rowid,)).rowcount
        conn.commit()
    finally:
        conn.close()
    if not n:
        abort(404)
    return redirect(url_for("index", status="fail", msg="已刪除 1 筆"))


def requeue(rowid, cond, *flags):
    """把一筆未成功的改回 pending，背景用 --url 重跑。
    冪等：只有「這次真的從失敗改成 pending」的那個請求會開行程；連按時後面幾次看到已是
    pending 就直接回去，不會多開。就算多開了，ingest 的 flock 也會讓它們排隊，而且 --url
    只挑 status != 'ok' 的，前一個做成功後面的就沒事做 —— 但前一個又失敗的話會再打一次模型，
    所以入口這層還是要擋"""
    if READONLY:
        return redirect(url_for("index", msg="雲端版唯讀，不能重新處理"))
    conn = connect(DB_FILE)
    try:
        # 狀態條件放在 UPDATE 的 WHERE:同時進來的請求只有一個改得到，不會兩個都開行程
        n = conn.execute(f"UPDATE articles SET status = 'pending', reason = '' "
                         f"WHERE rowid = ? AND {cond}", (rowid,)).rowcount
        conn.commit()
        row = conn.execute("SELECT url, status FROM articles WHERE rowid = ?", (rowid,)).fetchone()
    finally:
        conn.close()
    if not row:
        abort(404)
    if n:
        spawn_ingest("--url", row["url"], *flags)
        return redirect(url_for("index", status="fail", msg="已重新排入處理"))
    if row["status"] == "pending":      # 連按：前一次已經排進去了
        return redirect(url_for("index", status="fail", msg="這筆已經在處理中"))
    abort(409)                          # ok 的不重試；非 ask_gov 不能走 allow-gov


@app.post("/retry/<int:rowid>")
def retry(rowid):
    return requeue(rowid, "status NOT IN ('ok', 'pending')")


@app.post("/allow-gov/<int:rowid>")
def allow_gov(rowid):
    """只收 ask_gov:這個旗標會略過政府網站的確認，不能拿來對任意一筆開後門"""
    return requeue(rowid, "status = 'ask_gov'", "--allow-gov")


# ---------- 聊天室 ----------

@app.before_request
def guard_api():
    # 雲端版沒有 Ollama，而且對話是私人資料 → /api 整個關掉
    if READONLY and request.path.startswith("/api/"):
        abort(403)


@app.route("/")
def chat_app():
    if READONLY:
        return redirect(url_for("index"))
    if not (WEB_DIST / "index.html").exists():
        return ("聊天室前端還沒建置，請先執行 <code>cd web &amp;&amp; pnpm install &amp;&amp; pnpm build</code>。"
                '<br>書籤庫在 <a href="/library">/library</a>。', 503)
    return send_from_directory(WEB_DIST, "index.html")


@app.route("/assets/<path:name>")
def web_assets(name):
    return send_from_directory(WEB_DIST / "assets", name)


def chat_db():
    if "chat" not in g:
        g.chat = rag.connect(DB_FILE, CHAT_DB_FILE)
    return g.chat


def json_body():
    """只收 application/json:跨站表單送不出這種 Content-Type(要 CORS 預檢)，等於順手擋掉 CSRF"""
    body = request.get_json()
    if not isinstance(body, dict):
        abort(400)
    return body


def thread_or_404(tid):
    row = chat_db().execute("SELECT id, title, status, updated_at FROM chat.threads WHERE id = ?", (tid,)).fetchone()
    if not row:
        abort(404)
    return dict(row)


@app.get("/api/threads")
def list_threads():
    rows = chat_db().execute("SELECT id, title, status, updated_at FROM chat.threads ORDER BY updated_at DESC")
    return jsonify([dict(r) for r in rows])


@app.post("/api/threads")
def create_thread():
    json_body()
    tid, now = uuid.uuid4().hex, rag.now()
    chat_db().execute("INSERT INTO chat.threads (id, created_at, updated_at) VALUES (?, ?, ?)", (tid, now, now))
    chat_db().commit()
    return {"id": tid}, 201


@app.get("/api/threads/<tid>")
def get_thread(tid):
    return thread_or_404(tid)


@app.patch("/api/threads/<tid>")
def update_thread(tid):
    thread_or_404(tid)
    body = json_body()
    title, status = body.get("title"), body.get("status")
    if status not in (None, "regular", "archived") or not isinstance(title, (str, type(None))):
        abort(400)
    chat_db().execute("UPDATE chat.threads SET title = COALESCE(?, title), status = COALESCE(?, status) "
                      "WHERE id = ?", (title and title[:100], status, tid))
    chat_db().commit()
    return "", 204


@app.delete("/api/threads/<tid>")
def delete_thread(tid):
    """抓過的網頁（chat.sources/chunks）留著當快取，別的對話可能也在用"""
    conn = chat_db()
    conn.execute("DELETE FROM chat.messages WHERE thread_id = ?", (tid,))
    conn.execute("DELETE FROM chat.thread_sources WHERE thread_id = ?", (tid,))
    conn.execute("DELETE FROM chat.threads WHERE id = ?", (tid,))
    conn.commit()
    return "", 204


@app.get("/api/threads/<tid>/messages")
def list_messages(tid):
    rows = chat_db().execute("SELECT parent_id, message FROM chat.messages WHERE thread_id = ? ORDER BY rowid",
                             (tid,))
    return jsonify([{"parentId": r["parent_id"], "message": json.loads(r["message"])} for r in rows])


@app.post("/api/threads/<tid>/messages")
def save_message(tid):
    """assistant-ui 的 history adapter 每則訊息完成時呼叫一次；同一個 id 再送一次就是更新"""
    thread_or_404(tid)
    body = json_body()
    msg = body.get("message")
    if not isinstance(msg, dict) or not isinstance(msg.get("id"), str):
        abort(400)
    conn = chat_db()
    conn.execute("INSERT INTO chat.messages (id, thread_id, parent_id, message) VALUES (?, ?, ?, ?) "
                 "ON CONFLICT(id) DO UPDATE SET parent_id = excluded.parent_id, message = excluded.message "
                 "WHERE messages.thread_id = excluded.thread_id",
                 (msg["id"], tid, body.get("parentId"), json.dumps(msg, ensure_ascii=False)))
    conn.execute("UPDATE chat.threads SET updated_at = ? WHERE id = ?", (rag.now(), tid))
    conn.commit()
    return "", 204


@app.get("/api/threads/<tid>/sources")
def list_sources(tid):
    thread_or_404(tid)
    return jsonify(rag.thread_sources(chat_db(), tid))


@app.post("/api/threads/<tid>/sources")
def add_source(tid):
    """同步抓正文（幾秒），前端轉圈等。一次可以貼好幾個網址，切法跟對話裡貼的一樣。
    索引留到第一次提問才建：會失敗的地方只有一個，錯誤訊息也在那裡講清楚"""
    thread_or_404(tid)
    urls = rag.find_urls(str(json_body().get("url") or ""))
    if not urls:
        return {"error": "找不到 http/https 網址"}, 400
    for url in urls:
        rag.add_source(chat_db(), tid, url)
    return jsonify(rag.thread_sources(chat_db(), tid))


@app.delete("/api/threads/<tid>/sources")
def remove_source(tid):
    chat_db().execute("DELETE FROM chat.thread_sources WHERE thread_id = ? AND url = ?",
                      (tid, request.args.get("url", "")))
    chat_db().commit()
    return jsonify(rag.thread_sources(chat_db(), tid))


@app.get("/api/library")
def library():
    """書籤庫裡有正文的文章，給「從書籤加入」用"""
    q = request.args.get("q", "").strip()
    sql, params = "SELECT url, title, domain, category FROM articles WHERE body != ''", []
    if q:
        sql += " AND (title LIKE ? OR url LIKE ? OR tags LIKE ? OR category LIKE ?)"
        params += [f"%{q}%"] * 4
    rows = chat_db().execute(sql + " ORDER BY add_date DESC LIMIT 50", params)
    return jsonify([dict(r) for r in rows])


@app.get("/api/memories")
def list_memories():
    return jsonify(rag.memories(chat_db()))


@app.post("/api/memories")
def add_memory():
    text = json_body().get("text")
    if not isinstance(text, str) or not text.strip():
        return {"error": "記憶內容不能是空的"}, 400
    chat_db().execute("INSERT INTO chat.memories (text, created_at) VALUES (?, ?)", (text.strip()[:500], rag.now()))
    chat_db().commit()
    return jsonify(rag.memories(chat_db()))


@app.delete("/api/memories/<int:mid>")
def delete_memory(mid):
    chat_db().execute("DELETE FROM chat.memories WHERE id = ?", (mid,))
    chat_db().commit()
    return jsonify(rag.memories(chat_db()))


@app.get("/api/models")
def chat_models():
    try:
        models = rag.chat_models()
        thinking = [m for m in models if "thinking" in rag.capabilities(m)]   # 前端據此停用「深入思考」
    except Exception:          # Ollama 沒開：前端照樣能用預設值，送出時才會看到錯誤
        models, thinking = [], []
    return {"models": models, "default": rag.CHAT_MODEL, "thinking": thinking}


@app.get("/api/commands")
def chat_commands():
    return [{"id": k, "description": v["description"], "icon": v["icon"]} for k, v in rag.COMMANDS.items()]


@app.post("/api/threads/<tid>/chat")
def chat(tid):
    """回 NDJSON 串流，一行一個事件（格式見 rag.answer）"""
    thread_or_404(tid)
    body = json_body()
    messages = [{"role": m.get("role"), "text": str(m.get("text") or "")}
                for m in body.get("messages") or [] if isinstance(m, dict)]
    if not messages or messages[-1]["role"] != "user":
        return {"error": "最後一則必須是使用者訊息"}, 400
    model = str(body.get("model") or rag.CHAT_MODEL)

    def events():
        # 串流在 view 回傳後才跑，不能用 g 上的連線（teardown 會先關掉）→ 自己開自己關
        conn = rag.connect(DB_FILE, CHAT_DB_FILE)
        try:
            for ev in rag.answer(conn, tid, messages, model, think=bool(body.get("think"))):
                yield json.dumps(ev, ensure_ascii=False) + "\n"
        except Exception as e:
            yield json.dumps({"type": "error", "message": rag.explain(e)}, ensure_ascii=False) + "\n"
        finally:
            conn.close()

    return Response(events(), mimetype="application/x-ndjson", headers={"Cache-Control": "no-cache"})
