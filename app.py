"""唯讀瀏覽網站:列表 / 分類標籤篩選 / 全文搜尋 / 詳情。跑法:flask --app app run"""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse

import markdown
import nh3
from markdown.extensions import Extension
from flask import Flask, abort, g, redirect, render_template, request, url_for

from ingest import DEFAULT_DOC_MODEL, DEFAULT_TAG_MODEL, MODELS, connect, parse_bookmarks, seed

DB_FILE = "kb.db"
# 雲端(Cloud Run)沒有 Ollama,檔案系統也是暫時的 → 關掉寫入路徑
READONLY = os.environ.get("READONLY") == "1"
app = Flask(__name__)

# doc 是模型讀外部網頁後寫的:網頁裡的提示詞注入可以讓模型吐出 <script>,
# 而 Python-Markdown 會讓原始 HTML 原樣通過 → 只放行 Markdown 會產生的標籤。
# 在顯示時才消毒:DB 存原文,白名單之後要調整也不用重跑或遷移資料。
SANITIZE = dict(
    tags={"h1", "h2", "h3", "h4", "h5", "h6", "p", "br", "hr", "ul", "ol", "li",
          "pre", "code", "blockquote", "strong", "em", "b", "i", "del", "a",
          "table", "thead", "tbody", "tr", "th", "td"},
    attributes={"a": {"href", "title"}, "code": {"class"}, "th": {"style"}, "td": {"style"}},
    url_schemes={"http", "https", "mailto"},
    filter_style_properties={"text-align"},   # tables 擴充用 style 表示欄位對齊
)


class EscapeHtml(Extension):
    """原始 HTML 當文字顯示:文檔裡寫「<form> 元素」要看到字,不是變成真的表單或被消毒吃掉。
    nh3 仍然要留著,擋 [x](javascript:…) 這種 Markdown 自己產生的危險連結"""
    def extendMarkdown(self, md):
        md.preprocessors.deregister("html_block")
        md.inlinePatterns.deregister("html")


def render_doc(doc):
    html = markdown.markdown(doc or "", extensions=["fenced_code", "tables", EscapeHtml()])
    return nh3.clean(html, **SANITIZE)


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_FILE)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_):
    if (conn := g.pop("db", None)):
        conn.close()


@app.template_filter("fromjson")
def fromjson(s):
    return json.loads(s or "[]")


@app.route("/")
def index():
    q = request.args.get("q", "").strip()
    category = request.args.get("category", "")
    tag = request.args.get("tag", "")
    model = request.args.get("model", "")
    # 雲端版公開:未成功清單含被略過的工作/私人網址,不能露出
    show_fail = not READONLY and request.args.get("status") == "fail"

    where, params = [], []
    where.append("status != 'ok'" if show_fail else "status = 'ok'")
    if q:
        # ponytail: LIKE 全表掃描。FTS5 預設 tokenizer 不切中文,此規模下反而更差;
        #           破千筆或要相關度排序時再改 FTS5 tokenize='trigram'
        where.append("(title LIKE ? OR body LIKE ? OR doc LIKE ? OR tags LIKE ?)")
        params += [f"%{q}%"] * 4
    if category:
        where.append("category = ?")
        params.append(category)
    if tag:
        where.append("tags LIKE ?")
        params.append(f'%"{tag}"%')
    if model:
        where.append("doc_model = ?")
        params.append(model)

    rows = db().execute(
        f"SELECT rowid, * FROM articles WHERE {' AND '.join(where)} "
        f"ORDER BY add_date DESC", params).fetchall()

    facet = lambda sql: [r[0] for r in db().execute(sql) if r[0]]
    one = lambda sql: db().execute(sql).fetchone()[0]

    pending = one("SELECT COUNT(*) FROM articles WHERE status='pending'")
    processed = one("SELECT COUNT(*) FROM articles WHERE status!='pending'")

    return render_template(
        "list.html", rows=rows, q=q, category=category, tag=tag, model=model,
        show_fail=show_fail, pending=pending, processed=processed, readonly=READONLY,
        all_models=list(MODELS), doc_model=DEFAULT_DOC_MODEL, msg=request.args.get("msg", ""),
        categories=facet("SELECT DISTINCT category FROM articles WHERE status='ok' ORDER BY 1"),
        models=facet("SELECT DISTINCT doc_model FROM articles WHERE status='ok' ORDER BY 1"),
        total=one("SELECT COUNT(*) FROM articles WHERE status='ok'"),
        fails=0 if READONLY else one("SELECT COUNT(*) FROM articles WHERE status!='ok'"),
        gov=0 if READONLY else one("SELECT COUNT(*) FROM articles WHERE status='ask_gov'"),
    )


def spawn_ingest(*args):
    """背景跑 ingest.py。stdin 接 /dev/null:flask 從終端機啟動時,子行程才不會繼承 tty
    而停在 ask_gov 的 input() 等一個看不到的回答"""
    subprocess.Popen(
        [sys.executable, "ingest.py", "--db", str(Path(DB_FILE).resolve()), *args],
        cwd=Path(__file__).parent, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


@app.post("/add")
def add():
    """收 URL 或我的最愛檔案 → 登記成 pending → 背景跑 ingest.py。
    ponytail: 直接 Popen 一個子行程,不做 worker daemon。首頁本來就每 15 秒自動刷新,
              進度自然會出現;單人本機用途,這樣就夠"""
    if READONLY:
        return redirect(url_for("index", msg="雲端版唯讀,請在本機新增後重新部署"))

    doc_model = request.form.get("doc_model") or DEFAULT_DOC_MODEL
    if doc_model not in MODELS:
        return redirect(url_for("index", msg="未知的模型"))

    url = (request.form.get("url") or "").strip()
    upload = request.files.get("file")
    conn = connect(DB_FILE)

    if url:
        if urlparse(url).scheme not in ("http", "https"):
            return redirect(url_for("index", msg="網址必須是 http/https"))
        added = seed(conn, [{"title": url, "url": url}])
    elif upload and upload.filename:
        # 存到暫存檔再解析,不信任上傳內容的副檔名
        tmp = Path(tempfile.mkdtemp()) / "bookmarks.html"
        upload.save(tmp)
        try:
            parsed = parse_bookmarks(tmp)
        except Exception as e:
            return redirect(url_for("index", msg=f"書籤檔解析失敗:{e.__class__.__name__}"))
        if not parsed:
            return redirect(url_for("index", msg="這個檔案裡找不到任何書籤連結"))
        added = seed(conn, parsed)
    else:
        return redirect(url_for("index", msg="請貼上網址或選擇書籤檔"))

    if added:
        spawn_ingest("--doc-model", doc_model, "--tag-model", DEFAULT_TAG_MODEL)
        return redirect(url_for("index", msg=f"已加入 {added} 筆,開始處理"))
    return redirect(url_for("index", msg="這些網址已經在庫裡了"))


@app.post("/delete/<int:rowid>")
def delete(rowid):
    """只刪未成功的。pending 不能刪:背景 ingest 可能正在處理,save() 會把它寫回來。
    ponytail: 硬刪除。重新匯入同一份書籤檔時這筆會再被登記;要永久排除再加黑名單"""
    if READONLY:
        return redirect(url_for("index", msg="雲端版唯讀,不能刪除"))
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
    """把一筆未成功的改回 pending,背景用 --url 重跑。
    冪等:只有「這次真的從失敗改成 pending」的那個請求會開行程;連按時後面幾次看到已是
    pending 就直接回去,不會多開。就算多開了,ingest 的 flock 也會讓它們排隊,而且 --url
    只挑 status != 'ok' 的,前一個做成功後面的就沒事做 —— 但前一個又失敗的話會再打一次模型,
    所以入口這層還是要擋"""
    if READONLY:
        return redirect(url_for("index", msg="雲端版唯讀,不能重新處理"))
    conn = connect(DB_FILE)
    try:
        # 狀態條件放在 UPDATE 的 WHERE:同時進來的請求只有一個改得到,不會兩個都開行程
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
    if row["status"] == "pending":      # 連按:前一次已經排進去了
        return redirect(url_for("index", status="fail", msg="這筆已經在處理中"))
    abort(409)                          # ok 的不重試;非 ask_gov 不能走 allow-gov


@app.post("/retry/<int:rowid>")
def retry(rowid):
    return requeue(rowid, "status NOT IN ('ok', 'pending')")


@app.post("/allow-gov/<int:rowid>")
def allow_gov(rowid):
    """只收 ask_gov:這個旗標會略過政府網站的確認,不能拿來對任意一筆開後門"""
    return requeue(rowid, "status = 'ask_gov'", "--allow-gov")


@app.route("/a/<int:rowid>")
def detail(rowid):
    row = db().execute("SELECT rowid, * FROM articles WHERE rowid = ?", (rowid,)).fetchone()
    if not row or (READONLY and row["status"] != "ok"):
        abort(404)
    body = render_doc(row["doc"])
    cats = [r[0] for r in db().execute(
        "SELECT DISTINCT category FROM articles WHERE status='ok' AND category != '' ORDER BY 1")]
    return render_template("detail.html", a=row, doc_html=body, categories=cats)
