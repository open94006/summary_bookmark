"""
書籤知識庫 v2
流程:bookmarks.html → trafilatura 擷取正文 → 兩次 Ollama 呼叫(JSON schema 強制結構) → SQLite

用法:
    python ingest.py --self-check              # 只驗解析器,不連網不打模型
    python ingest.py --limit 3                 # 小批試跑
    python ingest.py                           # 全跑(已完成的自動跳過)
    python ingest.py --doc-model qwen3:4b --tag-model qwen3:4b    # win11 低配用法

硬性需求:
1. 輸出台灣繁體中文與英數字,嚴禁簡體(prompt + opencc 雙保險)
2. 需要帳號密碼的網站略過
3. 每筆產出 300 字以上知識文檔
4. 每筆附三個可延伸的學習路線
"""

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

import ollama
import trafilatura
from bs4 import BeautifulSoup
from opencc import OpenCC

BOOKMARKS_FILE = "bookmarks.html"
DB_FILE = "kb.db"

# 四顆模型全保留,用 --doc-model / --tag-model 切換。
# max_chars 是餵給模型的正文上限,依該模型實際跑的硬體 context 調整。
MODELS = {
    "taide-2602":                 {"max_chars": 12000, "num_ctx": 16384, "think": None},
    "Llama-3.1-TAIDE-LX-8B-Chat": {"max_chars":  6000, "num_ctx":  8192, "think": None},
    "qwen3:4b":                   {"max_chars":  6000, "num_ctx":  8192, "think": False},
    "qwen2.5-coder:7b":           {"max_chars":  6000, "num_ctx":  8192, "think": None},
}
DEFAULT_DOC_MODEL = "taide-2602"   # 長文:繁中品質優先
DEFAULT_TAG_MODEL = "qwen3:4b"     # 短輸出:速度優先
# ponytail: 只限 CPU 執行緒數(一半核心)。RAM 由模型大小決定,client 端壓不住,
# 要壓 RAM 就在 Ollama 伺服器設 OLLAMA_MAX_LOADED_MODELS=1 或換小模型。
NUM_THREAD = max(1, (os.cpu_count() or 2) // 2)

CATEGORIES = ["資安", "前端", "後端", "網路與基礎建設",
              "DevOps", "AI與資料", "工具與服務", "其他"]

HEADERS = {"User-Agent": "Mozilla/5.0 (bookmark-organizer)"}
TAG_INPUT_CHARS = 2000       # 分類用不到全文,餵開頭就夠,省一半時間

# 略過政策。key = 顯示用的理由,value = URL 內含即命中的片段。
# 由上而下比對,先命中先贏 →「登入牆」那組路徑片段最泛用,故放最後
# ponytail: 硬編子字串比對,不夠再往清單加;不做正規表示式與設定檔
SKIP_RULES = {
    "社群網站": (
        "facebook.com", "fb.com", "instagram.com", "threads.net", "threads.com",
        "twitter.com", "//x.com", "linkedin.com", "tiktok.com", "plurk.com",
        "weibo.com", "reddit.com", "pinterest.com",
    ),
    "AI 問答網站": (
        "openai.com", "chatgpt.com", "gemini.google.com", "bard.google.com",
        "claude.ai", "aistudio.google.com", "perplexity.ai", "copilot.microsoft.com",
        "poe.com", "character.ai", "grok.com", "//x.ai",
    ),
    "工作環境": (
        "liondesign", "shopnex",
    ),
    "購物網站": (
        "shopee.tw", "shopee.com", "momoshop.com.tw", "pchome.com.tw",
        "ruten.com.tw", "books.com.tw", "amazon.", "ebay.", "taobao.com",
        "tmall.com", "coupang.com", "etmall.com.tw", "rakuten.com.tw",
        "carousell", "buy123.com.tw", "shop.line.me",
    ),
    "金流相關": (
        "paypal.com", "stripe.com", "ecpay.com.tw", "newebpay.com", "payuni",
        "linepay", "pay.line.me", "jkopay", "esunbank", "ctbcbank", "cathaybk",
        "fubon.com", "megabank", "taishinbank", "richart", "cardu.com.tw",
        "checkout", "/payment", "/billing",
    ),
    "登入牆": (
        "mail.google.com", "gmail.com", "netflix.com", "notion.so",
        "web.whatsapp.com", "discord.com/channels", "/login", "/signin",
        "/signup", "/account", "/dashboard", "/admin",
    ),
}

# 台灣政府網站不自動略過,改成問你(需求 3)
GOV_PATTERNS = (".gov.tw", ".gov.taipei", ".edu.tw/gov", "gov.tw/")

_cc = OpenCC("s2twp")        # 簡體 → 台灣正體(含慣用詞轉換)
to_tw = _cc.convert

DOC_MIN_CHARS = 300          # 需求 3:每筆知識文檔 300 字以上

DOC_SCHEMA = {
    "type": "object",
    "required": ["doc", "key_points", "explore"],
    "properties": {
        "doc": {"type": "string", "minLength": DOC_MIN_CHARS},
        "key_points": {"type": "array", "minItems": 3, "maxItems": 5,
                       "items": {"type": "string"}},
        "explore": {"type": "array", "minItems": 3, "maxItems": 3,
                    "items": {"type": "string"}},
    },
}

TAG_SCHEMA = {
    "type": "object",
    "required": ["category", "tags"],
    "properties": {
        "category": {"type": "string", "enum": CATEGORIES},
        "tags": {"type": "array", "minItems": 3, "maxItems": 5,
                 "items": {"type": "string"}},
    },
}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS articles (
  url         TEXT PRIMARY KEY,
  title       TEXT,
  folder      TEXT,
  add_date    INTEGER,
  domain      TEXT,
  author      TEXT,
  published   TEXT,
  body        TEXT,
  doc         TEXT,
  key_points  TEXT,
  explore     TEXT,
  category    TEXT,
  tags        TEXT,
  doc_model   TEXT,
  tag_model   TEXT,
  status      TEXT,
  reason      TEXT,
  image       TEXT,
  updated_at  TEXT
);
"""


# ---------- 解析 ----------

def parse_bookmarks(filepath):
    """解析瀏覽器匯出的 Netscape 書籤檔,回傳 [{title, url, folder, add_date}, ...]"""
    with open(filepath, "r", encoding="utf-8") as f:
        soup = BeautifulSoup(f, "html.parser")

    out = []
    for a in soup.find_all("a"):
        href = a.get("href")
        if not href or not href.startswith("http"):
            continue
        # 匯出檔的標題橫跨多行,get_text(strip=True) 只去頭尾 → 內部換行縮排會留著
        title = " ".join(a.get_text().split())
        # 資料夾 = 包住這個連結的 <DL> 前面那個 <H3>。先找 parent DL 才能正確
        # 處理巢狀(子資料夾結束後又回到父層的連結)
        dl = a.find_parent("dl")
        h3 = dl.find_previous("h3") if dl else a.find_previous("h3")
        folder = " ".join(h3.get_text().split()) if h3 else ""
        add_date = a.get("add_date")
        out.append({
            "title": title,
            "url": href,
            "folder": folder,
            "add_date": int(add_date) if add_date and add_date.isdigit() else None,
        })
    return out


# ---------- 擷取 ----------

def policy_skip(url):
    """命中略過政策就回 (status, reason),否則 None"""
    low = url.lower()
    for reason, patterns in SKIP_RULES.items():
        if any(p in low for p in patterns):
            status = "skip_login" if reason == "登入牆" else "skip_policy"
            return status, reason
    return None


def is_gov(url):
    low = url.lower()
    return any(p in low for p in GOV_PATTERNS)


def ask_gov(url, allow_gov):
    """政府網站要問過你才處理(需求 3)。回傳 (status, reason) 代表略過,None 代表繼續"""
    if allow_gov:
        return None
    if not sys.stdin.isatty():          # 背景執行問不到 → 標記起來,下次跑再問
        return "ask_gov", "台灣政府網站,待你確認"
    ans = input(f"    ⚠ 這是台灣政府網站,要處理嗎?\n      {url}\n      [y/N] ").strip().lower()
    return None if ans == "y" else ("ask_gov", "你選擇略過")


def clean_image(page_url, raw):
    """og:image 來自外部網站,不可信:補成絕對網址,只收 http/https"""
    if not raw:
        return ""
    full = urljoin(page_url, raw.strip())
    return full if urlparse(full).scheme in ("http", "https") else ""


def fetch_content(url, allow_gov=False):
    """擷取正文。回傳 (dict|None, status, reason)"""
    if (hit := policy_skip(url)):
        return None, hit[0], hit[1]
    if is_gov(url) and (hit := ask_gov(url, allow_gov)):
        return None, hit[0], hit[1]

    downloaded = trafilatura.fetch_url(url)
    if not downloaded:
        return None, "fetch_fail", "下載失敗或逾時"

    raw = trafilatura.extract(
        downloaded, output_format="json", with_metadata=True,
        include_comments=False, include_tables=True, favor_recall=True,
    )
    data = json.loads(raw) if raw else {}
    text = (data.get("text") or "").strip()

    # 抓得到正文就是文章頁。password 欄位只在抓不到正文時才拿來判登入牆 ——
    # 直接看 password 欄位會誤殺有留言表單的部落格(fc2、WordPress 都有)
    if len(text) < 80:
        if BeautifulSoup(downloaded, "html.parser").find("input", {"type": "password"}):
            return None, "skip_login", "疑似登入頁(無正文且含密碼欄)"
        return None, "fetch_fail", f"取不到正文({len(text)} 字)"

    return {
        "body": text,
        "author": data.get("author") or "",
        "published": data.get("date") or "",
        "image": clean_image(url, data.get("image")),
    }, "ok", ""


# ---------- AI ----------

def _chat_json(model, prompt, schema):
    """打一次模型並回傳解析後的 dict。format=schema 讓 Ollama 用 grammar 強制結構"""
    cfg = MODELS.get(model, {"num_ctx": 8192, "think": None})
    kwargs = {}
    if cfg.get("think") is not None:
        kwargs["think"] = cfg["think"]
    r = ollama.chat(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        format=schema,
        options={"num_ctx": cfg["num_ctx"], "temperature": 0.3, "num_thread": NUM_THREAD},
        **kwargs,
    )
    return json.loads(r["message"]["content"])


def _complete(data, schema):
    """required 欄位都有值 —— 結構完整,可以存"""
    return all(data.get(k) not in (None, "", []) for k in schema["required"])


def _valid(data, schema):
    """再加上長度下限。grammar 對 minItems/minLength 的支援不保證,所以自己再驗一次"""
    if not _complete(data, schema):
        return False
    for k in schema["required"]:
        v, spec = data[k], schema["properties"][k]
        if spec["type"] == "array" and len(v) < spec.get("minItems", 0):
            return False
        if spec["type"] == "string" and len(v) < spec.get("minLength", 0):
            return False
    return True


def _call_with_retry(model, prompt, schema, label, tries=3):
    """schema 已擋掉大部分格式問題,不合格就重跑(v1 漏掉『延伸學習路線』的防線)。
    重試用盡但結構完整時退而求其次存下來,不要為了長度差幾個字就整篇丟掉。"""
    fallback = None
    for attempt in range(1, tries + 1):
        try:
            data = _chat_json(model, prompt, schema)
        except Exception as e:
            print(f"    {label} 第 {attempt} 次失敗({e.__class__.__name__})")
            continue
        if _valid(data, schema):
            return data
        if _complete(data, schema):
            # 留最長的那次:通常不合格的原因是 doc 太短
            if fallback is None or len(str(data)) > len(str(fallback)):
                fallback = data
            print(f"    {label} 第 {attempt} 次不足標準(doc {len(data.get('doc', ''))} 字),重試")
        else:
            print(f"    {label} 第 {attempt} 次欄位不完整,重試")
    if fallback:
        print(f"    {label} 重試用盡,採用最佳的一次")
        return fallback
    raise ValueError(f"{label} {tries} 次都不合格")


def clean_doc(text):
    """拿掉模型把整份文件包起來的 ```markdown fence。```python 這類真正的程式碼區塊不動"""
    lines = text.split("\n")
    kept = [l for l in lines if l.strip().lower() not in ("```markdown", "```md")]
    if len(kept) == len(lines):
        return text
    # 包裹 fence 的結尾:拿掉開頭後 fence 變奇數,最後一個單獨的 ``` 就是它
    fences = [i for i, l in enumerate(kept) if l.strip().startswith("```")]
    if len(fences) % 2 and kept[fences[-1]].strip() == "```":
        del kept[fences[-1]]
    return "\n".join(kept).strip()


def gen_doc(model, bm, body):
    max_chars = MODELS.get(model, {}).get("max_chars", 6000)
    prompt = f"""你是台灣的知識庫整理助手。以下是一個網頁書籤與其實際內文。

標題:{bm['title']}
網址:{bm['url']}
內文:
{body[:max_chars]}

嚴格要求:
1. 全程使用台灣人習慣的繁體中文與英數字,嚴禁出現任何簡體字或中國用語。
2. doc:一份 **{DOC_MIN_CHARS} 字以上**的 Markdown 知識文檔,務必寫滿,分成三段:
   - 這個網頁在講什麼(背景與解決的問題)
   - 重點知識(原理、做法、參數或步驟,講具體不要泛泛而談)
   - 可帶走的觀念(什麼情況下該想起這篇)
   若涉及程式碼或設定檔,用 ```語言 區塊示範一段可讀範例。
   不要客套話,不要重複標題與網址,同一段話不要講兩次。
3. key_points:3 到 5 條重點語句,每條一句話,不要編號。
4. explore:剛好三個可延伸的學習路線或管道,要具體到書名、課程名稱、
   官方文件網址或可搜尋的關鍵字,不要寫「多加練習」這類空話。"""
    return _call_with_retry(model, prompt, DOC_SCHEMA, "知識文檔")


def gen_tags(model, bm, body):
    hint = f"\n這個書籤原本被放在瀏覽器的「{bm['folder']}」資料夾,可當分類參考。" if bm["folder"] else ""
    prompt = f"""為以下網頁分類並下標籤。

標題:{bm['title']}
網址:{bm['url']}
內文開頭:
{body[:TAG_INPUT_CHARS]}{hint}

要求:
1. category:只能從這個清單選一個最貼切的,不可自創:{"、".join(CATEGORIES)}
2. tags:3 到 5 個標籤,台灣繁體中文或英文技術名詞,不要簡體字。
   標籤要具體(例如「Slowloris」「Apache 模組」),不要用「技術」「知識」這種空泛詞。"""
    return _call_with_retry(model, prompt, TAG_SCHEMA, "分類標籤")


# ---------- DB ----------

def connect(db_file):
    conn = sqlite3.connect(db_file)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_SQL)
    # CREATE TABLE IF NOT EXISTS 不會替舊表加欄位 → 自己補
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(articles)")}
    if "image" not in cols:
        conn.execute("ALTER TABLE articles ADD COLUMN image TEXT DEFAULT ''")
    return conn


def _row(bm, **fields):
    row = {
        "url": bm["url"], "title": bm["title"], "folder": bm.get("folder") or "",
        "add_date": bm.get("add_date"), "domain": urlparse(bm["url"]).netloc,
        "author": "", "published": "", "body": "", "doc": "",
        "key_points": "[]", "explore": "[]", "category": "", "tags": "[]",
        "doc_model": "", "tag_model": "", "status": "pending", "reason": "", "image": "",
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    row.update(fields)
    return row


def seed(conn, bookmarks):
    """登記成待處理。已存在的一律不動 —— 不能把已完成的結果洗掉"""
    n = 0
    for bm in bookmarks:
        row = _row(bm)
        n += conn.execute(
            f"INSERT OR IGNORE INTO articles ({', '.join(row)}) "
            f"VALUES ({', '.join(':' + c for c in row)})", row).rowcount
    conn.commit()
    return n


def save(conn, bm, **fields):
    row = _row(bm, **fields)
    conn.execute(
        f"INSERT INTO articles ({', '.join(row)}) VALUES ({', '.join(':' + c for c in row)}) "
        f"ON CONFLICT(url) DO UPDATE SET {', '.join(f'{c}=excluded.{c}' for c in row if c != 'url')}",
        row,
    )
    conn.commit()          # 逐筆 commit:中斷不損失已完成的


# ---------- 主流程 ----------

def run(args):
    conn = connect(args.db)

    # 來源:單一網址(網站丟進來的)或書籤檔。兩者都只是「登記」,實際處理走同一條路
    if args.url:
        added = seed(conn, [{"title": args.url, "url": args.url}])
    else:
        added = seed(conn, parse_bookmarks(args.file))
    if added:
        print(f"新登記 {added} 筆待處理")

    # 預設只跑 pending。失敗過的不自動重試 —— 死連結每次重抓是浪費,要重試加 --retry
    cond = "status != 'ok'" if args.retry else "status = 'pending'"
    todo = [dict(r) for r in conn.execute(
        f"SELECT * FROM articles WHERE {cond} ORDER BY rowid")]
    if args.limit:
        todo = todo[:args.limit]

    done = conn.execute("SELECT COUNT(*) FROM articles WHERE status='ok'").fetchone()[0]
    print(f"已完成 {done} 筆,本次處理 {len(todo)} 筆")
    print(f"長文模型:{args.doc_model}  分類模型:{args.tag_model}\n")

    for i, bm in enumerate(todo, 1):
        print(f"[{i}/{len(todo)}] {bm['title'][:50]}")

        content, status, reason = fetch_content(bm["url"], args.allow_gov)
        if status != "ok":
            print(f"    略過:{reason}")
            save(conn, bm, status=status, reason=reason)
            continue

        try:
            doc = gen_doc(args.doc_model, bm, content["body"])
            tag = gen_tags(args.tag_model, bm, content["body"])
        except Exception as e:
            print(f"    AI 失敗:{e}")
            save(conn, bm, status="ai_fail", reason=str(e)[:200], **content)
            continue

        # opencc 是繁體的最終保證 —— prompt 給不了,只有這層轉換給得了
        tags = [to_tw(s) for s in tag["tags"]]
        save(
            conn, bm, status="ok", **content,
            doc=clean_doc(to_tw(doc["doc"].strip())),
            key_points=json.dumps([to_tw(s) for s in doc["key_points"]], ensure_ascii=False),
            explore=json.dumps([to_tw(s) for s in doc["explore"]], ensure_ascii=False),
            category=tag["category"],
            tags=json.dumps(tags, ensure_ascii=False),
            doc_model=args.doc_model, tag_model=args.tag_model,
        )
        # 印轉換後的值,不然畫面上會看到還沒過 opencc 的簡體字,誤以為外洩
        print(f"    完成 {len(doc['doc'])} 字 [{tag['category']}] {'、'.join(tags)}")

    counts = dict(conn.execute("SELECT status, COUNT(*) FROM articles GROUP BY status"))
    print(f"\n寫入 {args.db}:{counts}")

    pending = conn.execute(
        "SELECT url FROM articles WHERE status='ask_gov'").fetchall()
    if pending:
        print(f"\n以下 {len(pending)} 個台灣政府網站待你確認"
              f"(在終端機重跑即會逐筆詢問,或加 --allow-gov 全部處理):")
        for r in pending:
            print(f"  {r['url']}")


def backfill_images(db_file):
    """替既有 ok 文章補封面圖:只抓 metadata,不呼叫模型。
    不走 save():它會用 _row() 預設值把 doc、tags 等欄位洗掉"""
    conn = connect(db_file)
    todo = conn.execute(
        "SELECT url FROM articles WHERE status='ok' AND (image IS NULL OR image='')").fetchall()
    filled = 0
    for i, r in enumerate(todo, 1):
        url = r["url"]
        downloaded = trafilatura.fetch_url(url)
        meta = trafilatura.extract_metadata(downloaded) if downloaded else None
        image = clean_image(url, meta.image if meta else None)
        print(f"[{i}/{len(todo)}] {'有圖' if image else '無圖'}  {url[:70]}")
        if image:   # 抓失敗或沒圖就跳過,不改 status
            conn.execute("UPDATE articles SET image=? WHERE url=?", (image, url))
            conn.commit()
            filled += 1
    print(f"補上 {filled}/{len(todo)} 篇封面圖")


def fix_docs(db_file):
    """只改 doc 欄。不走 save():它會用 _row() 預設值把其他欄位洗掉"""
    conn = connect(db_file)
    n = 0
    for r in conn.execute("SELECT url, doc FROM articles WHERE status='ok'").fetchall():
        if (new := clean_doc(r["doc"] or "")) != (r["doc"] or ""):
            conn.execute("UPDATE articles SET doc=? WHERE url=?", (new, r["url"]))
            n += 1
    conn.commit()
    print(f"修正 {n} 篇知識文檔")


def self_check(path):
    """無網路、無模型的解析器自檢"""
    bms = parse_bookmarks(path)
    assert len(bms) == 10, f"應解析出 10 筆,實得 {len(bms)}"
    for b in bms:
        assert b["url"].startswith("http"), b
        assert b["folder"] == "Security", f"資料夾應為 Security,實得 {b['folder']!r}"
        # v1 的既有 bug:標題內部殘留換行與連續空白
        assert "\n" not in b["title"], f"標題含換行:{b['title']!r}"
        assert "  " not in b["title"], f"標題含連續空白:{b['title']!r}"
        assert b["title"], "標題不可為空"
    assert any(b["add_date"] for b in bms), "應至少有一筆抓到 add_date"
    assert to_tw("这个软件的网络数据库") == "這個軟體的網路資料庫", "opencc s2twp 轉換異常"

    # 略過政策:該擋的要擋,技術文章不能被誤殺
    must_skip = {
        "https://www.instagram.com/p/abc": "社群網站",
        "https://www.threads.com/@someone": "社群網站",
        "https://chatgpt.com/c/123": "AI 問答網站",
        "https://claude.ai/chat/123": "AI 問答網站",
        "https://liondesign.example.com/admin": "工作環境",
        "https://shopnex.example.com/orders": "工作環境",
        "https://shopee.tw/product/1": "購物網站",
        "https://www.ecpay.com.tw/checkout": "金流相關",
        "https://example.com/login": "登入牆",
    }
    for url, want in must_skip.items():
        hit = policy_skip(url)
        assert hit and hit[1] == want, f"{url} 應擋下({want}),實得 {hit}"
    must_pass = [
        "https://blog.miniasp.com/post/2009/01/16/Web-developer-should-know-about-HTTP-Status-Code",
        "https://github.com/Deltik/mod_antiloris",
        "https://securityheaders.com/",
        "https://letsencrypt.org/zh-tw/",
        "http://trilliums.blog.fc2.com/blog-entry-11.html",
    ]
    for url in must_pass:
        assert policy_skip(url) is None, f"技術文章被誤殺:{url}"
    # zerossl 的 /dashboard 本來就該擋(真的需要登入)
    assert policy_skip("https://app.zerossl.com/dashboard") == ("skip_login", "登入牆")
    assert is_gov("https://www.moda.gov.tw/press/1") and not is_gov("https://github.com/x")

    # 知識文檔:包裹式 / 只有開頭的 ```markdown 拿掉,真正的程式碼區塊保留
    assert clean_doc("```markdown\n# 標題\n內文\n```") == "# 標題\n內文"
    assert clean_doc("- 重點\n\n```markdown\n## 背景\n內文") == "- 重點\n\n## 背景\n內文"
    code = "## 範例\n```python\nprint(1)\n```\n結尾"
    assert clean_doc(code) == code
    assert clean_doc("```markdown\n## 範例\n```python\nprint(1)\n```\n```") == "## 範例\n```python\nprint(1)\n```"

    # 封面圖:相對路徑補全、危險 scheme 擋掉
    assert clean_image("https://ex.com/p", "javascript:alert(1)") == ""
    assert clean_image("https://ex.com/p", "data:image/png;base64,xx") == ""
    assert clean_image("https://ex.com/p", "/img/a.png") == "https://ex.com/img/a.png"
    assert clean_image("https://ex.com/p", "//cdn.ex.com/a.png") == "https://cdn.ex.com/a.png"
    assert clean_image("https://ex.com/p", None) == ""

    # 遷移:沒有 image 欄的舊表經 connect() 後補上欄位,原資料不動
    import tempfile
    old = os.path.join(tempfile.mkdtemp(), "old.db")
    with sqlite3.connect(old) as c:
        c.execute("CREATE TABLE articles (url TEXT PRIMARY KEY, title TEXT)")
        c.execute("INSERT INTO articles VALUES ('https://ex.com', '舊資料')")
    c = connect(old)
    assert "image" in {r["name"] for r in c.execute("PRAGMA table_info(articles)")}, "遷移沒有補上 image 欄"
    assert c.execute("SELECT title FROM articles").fetchone()[0] == "舊資料", "遷移弄丟舊資料"
    c.close()

    print(f"self-check OK — {len(bms)} 筆,資料夾/標題/繁體轉換/略過政策皆正常")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--file", default=BOOKMARKS_FILE)
    p.add_argument("--db", default=DB_FILE)
    p.add_argument("--doc-model", default=DEFAULT_DOC_MODEL, choices=list(MODELS))
    p.add_argument("--tag-model", default=DEFAULT_TAG_MODEL, choices=list(MODELS))
    p.add_argument("--url", help="只處理這一個網址(網站的『加入』功能走這條)")
    p.add_argument("--limit", type=int, help="只處理前 N 筆")
    p.add_argument("--retry", action="store_true", help="連先前失敗/略過的也重跑")
    p.add_argument("--allow-gov", action="store_true", help="政府網站不逐筆詢問,一律處理")
    p.add_argument("--self-check", action="store_true")
    p.add_argument("--backfill-images", action="store_true", help="替既有文章補封面圖(不呼叫模型)")
    p.add_argument("--fix-docs", action="store_true", help="清掉既有知識文檔裡包住整份的 ```markdown")
    args = p.parse_args()

    if args.self_check:
        self_check(args.file)
        return
    if args.backfill_images:
        backfill_images(args.db)
        return
    if args.fix_docs:
        fix_docs(args.db)
        return
    run(args)


if __name__ == "__main__":
    sys.exit(main())
