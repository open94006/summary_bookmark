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
from flask import Flask, abort, g, redirect, render_template, request, url_for

from ingest import DEFAULT_DOC_MODEL, DEFAULT_TAG_MODEL, MODELS, connect, parse_bookmarks, seed

DB_FILE = "kb.db"
# 雲端(Cloud Run)沒有 Ollama,檔案系統也是暫時的 → 關掉寫入路徑
READONLY = os.environ.get("READONLY") == "1"
app = Flask(__name__)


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
    show_fail = request.args.get("status") == "fail"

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
        fails=one("SELECT COUNT(*) FROM articles WHERE status!='ok'"),
        gov=one("SELECT COUNT(*) FROM articles WHERE status='ask_gov'"),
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
        subprocess.Popen(
            [sys.executable, "ingest.py", "--doc-model", doc_model,
             "--tag-model", DEFAULT_TAG_MODEL],
            cwd=Path(__file__).parent, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        return redirect(url_for("index", msg=f"已加入 {added} 筆,開始處理"))
    return redirect(url_for("index", msg="這些網址已經在庫裡了"))


@app.route("/a/<int:rowid>")
def detail(rowid):
    row = db().execute("SELECT rowid, * FROM articles WHERE rowid = ?", (rowid,)).fetchone()
    if not row:
        abort(404)
    body = markdown.markdown(row["doc"] or "", extensions=["fenced_code", "tables"])
    cats = [r[0] for r in db().execute(
        "SELECT DISTINCT category FROM articles WHERE status='ok' AND category != '' ORDER BY 1")]
    return render_template("detail.html", a=row, doc_html=body, categories=cats)
