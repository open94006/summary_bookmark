"""聊天室的資料來源與回答（NotebookLM 式）:每個對話是一個主題，丟進來的網址就是它的資料來源。

網址 → ingest.fetch_content 擷取正文 → 依段落切塊 → Ollama embedding → chat.db
提問 → 問題 embedding → 只在「這個對話」的來源裡找最相關的段落 → 附上編號餵給聊天模型 → 串流回答

對話放 chat.db，不跟書籤庫 kb.db 混在一起：kb.db 會被烤進 Cloud Run 映像檔公開，對話是私人的。
"""

import math
import operator
import re
from array import array
from datetime import datetime, timezone
from functools import lru_cache
from urllib.parse import urlparse

import ollama

import ingest

# 實測過的聊天模型 → 各自的 context 長度。選單照這個順序排最前面，其他裝好的聊天模型會自動接在後面。
# 16GB M2 Pro 的 GPU 最多用約 10.7GB:模型權重 + KV cache + embedding 模型（1.4GB）要一起放得下，
# 超過就會有一部分跑在 CPU、慢好幾倍。數字是用 `ollama ps` 實測調的，見 README「模型」
CHAT_MODELS = {
    "qwen3.5:9b": 12288,         # 預設：繁中與引用最穩，權重 6.6GB
    "gemma4:12b": 12288,         # 推理能力最好，權重 7.7GB
    "granite4.1:8b": 12288,      # 最省記憶體、回得最快，權重 5.3GB；中文較生硬
    "taide-2602:latest": 12288,  # 台灣用語最道地（Gemma 3 TAIDE 12B），權重 8.2GB
}
CHAT_MODEL = "qwen3.5:9b"
# 關不掉推理的模型：範本固定以 <think> 開頭，送 think=False 只會讓推理混進正文 → 一律送 True，推理才會收進摺疊區塊。
# ponytail: 手動名單，新模型的回答裡出現 </think> 就加進來
ALWAYS_THINK = {"qwen3:4b"}
EMBED_MODEL = "qwen3-embedding:0.6b"
# Qwen3-Embedding 的用法：查詢端加任務指示，文件端不加
QUERY_PREFIX = "Instruct: Given a question, retrieve passages from web pages that answer it\nQuery: "
CHUNK_CHARS = 800      # 一段大約一個小節，夠完整又能塞好幾段進 context
TOP_K = 6
CANDIDATES = 20        # 混合檢索：向量與關鍵字各取前 20 名再合併
RRF_K = 60             # RRF 的平滑常數，論文與各家實作的慣用值；越大名次差距的影響越小
HISTORY = 6            # 只帶最近 6 則對話，控制 prompt 長度（M2 Pro 讀 prompt 約每秒幾百 token）
NUM_CTX = 12288        # 不在 CHAT_MODELS 裡的模型用這個
OPTIONS = {"temperature": 0.3, "num_thread": ingest.NUM_THREAD}
# embedding 預設 context 會把 0.6B 撐到 2.4GB;一塊 800 字 + 標題用不到 1024 token，縮小後只佔 1.4GB。
# 16GB 機器上兩顆模型要同時放得下，否則 Ollama 每題都會輪流卸載、重載
EMBED_OPTIONS = {"num_ctx": 1024}

# 排版規則：畫面只會畫 Markdown（含表格、程式碼），所以只要求這些；不要 HTML/JS
FORMAT = """
排版（畫面只支援 Markdown）：
- 第一句就是結論（不要加「核心結論：」這類標籤），接著講關鍵原因、實際例子，最後才是限制或例外。
- 內容長才用 ## 小標題分段；短答案直接用段落，不要為了好看堆格式，也不要重複講同一件事。
- 關鍵概念用 **粗體**；比較兩個以上的方案用表格；操作步驟用編號清單；重要提醒用 > 引言。
- 程式碼放進標明語言的程式碼區塊，例如 ```python。
- 不要輸出 HTML、JavaScript 或 JSX；不確定的數字不要寫成確定的。"""

SYSTEM = """你是使用者的研究助理，根據「資料來源」回答問題。
1. 一律使用台灣繁體中文與台灣慣用語，技術名詞可保留英文，不要出現簡體字。
2. 只根據提供的資料來源段落回答；段落裡沒有的資訊就直說「來源中沒有提到」，不要自己編。
3. 每個論點的句尾標註來源編號，例如 [1]；同時用到多個來源寫成 [1][3]。
4. 直接回答：不要描述你怎麼找資料、怎麼規劃回答，不要客套話。""" + FORMAT

NO_SOURCE = """你是使用者的研究助理。這個對話還沒有資料來源，請依一般知識簡潔回答，
使用台灣繁體中文，不要假裝引用來源。問題需要特定網頁的內容時，提醒使用者貼上網址加入來源。""" + FORMAT

MEMORY = """

關於使用者（長期記憶，使用者自己寫的）:
{items}
回答時依這些調整程度、用詞與偏好，但不要逐條複述，也不要當成資料來源引用。"""

# ---------- 指令（/eli15 這類）----------
# 寫在提問開頭，只影響這一題。前端的「/」選單也是讀這裡（/api/commands），要加新指令只改這一處。
# 寫法參考社群的 eli5 skill（mblode/agent-skills）：保留原本的名詞與數字、不說「很簡單」這類話
ELI15 = """

這一題的特別要求（優先於上面的排版規則）：把使用者當成 15 歲的國高中生來解釋。
- 第一句就講清楚「它是什麼、為什麼重要」。
- 用台灣國高中生熟悉的生活比喻（排隊、便利商店、LINE 群組、上下課鐘聲…），並說明比喻哪裡像、哪裡不像。
- 專有名詞第一次出現時，用一句白話解釋；一次不要丟出太多新名詞。
- 句子短，一段只講一件事；流程用編號步驟。
- 不要說「很簡單」「顯然」「大家都知道」這類會讓人覺得自己笨的話。
- 原本的名稱、指令、數字、錯誤訊息照原樣保留；變簡單不能變成錯的。
- 最後用一句話總結，再出一個可以自己想想看的小問題。
- 有資料來源時，照樣只根據來源回答並標出處。"""

STEPS = """

這一題的特別要求（優先於上面的排版規則）：整理成可以照著做的操作清單。
- 第一句說明做完會得到什麼結果。
- 先列「前置條件」：需要的權限、工具與版本；來源沒寫的不要自己編。
- 主體用編號步驟，一步只做一件事；要輸入的指令或設定放進標明語言的程式碼區塊。
- 重要步驟後面寫「怎麼確認成功」。
- 最後列常見錯誤與排除方式；刪除、覆寫這類做了就回不去的操作，要先用 > 提醒。
- 有資料來源時，照樣只根據來源回答並標出處。"""

CODE = """

這一題的特別要求（優先於上面的排版規則）：以可以直接執行的程式碼為主，少講理論。
- 一兩句說明這段程式碼做什麼、適合什麼情境。
- 給完整的範例（含 import 與必要設定），放進標明語言的程式碼區塊，重點行加註解。
- 處理常見的錯誤情況，不要只寫一切順利的情形。
- 程式碼後面附「怎麼執行」與預期的輸出。
- 不確定的函式或參數就直說，不要自己編名稱。
- 有資料來源時，以來源裡的寫法為準並標出處。"""

QUIZ = """

這一題的特別要求（優先於上面的排版規則）：出 3 到 5 題選擇題，讓使用者檢查自己懂了沒。
- 考觀念與應用，不考死背的細節；由淺到深。
- 每題 A 到 D 四個選項，只有一個正確答案；錯的選項要是常見的誤解。
- 先列完所有題目，最後才用「## 解答」列出每題答案與一句解釋，不要讓人一眼就看到答案。
- 有資料來源時，只根據來源出題，解釋附上出處。"""

# description 顯示在「/」選單；redo 是只打指令、沒接問題時要問的；icon 是前端的圖示名稱
COMMANDS = {
    "eli15": {"description": "把我當 15 歲解釋：白話、生活比喻、術語先講清楚", "prompt": ELI15, "icon": "eli15",
              "redo": "把你上一個回答，用 15 歲聽得懂的方式重新解釋一次。"},
    "steps": {"description": "整理成照著做的步驟：前置條件、指令、怎麼確認成功", "prompt": STEPS, "icon": "steps",
              "redo": "把你上一個回答整理成可以照著做的步驟。"},
    "code": {"description": "直接給可執行的程式碼範例，附執行方式", "prompt": CODE, "icon": "code",
             "redo": "把你上一個回答寫成可以直接執行的程式碼範例。"},
    "quiz": {"description": "出 3–5 題選擇題考考我，解答放最後", "prompt": QUIZ, "icon": "quiz",
             "redo": "根據這個對話的資料來源和剛才聊的內容出題。", "bare_with_sources": True},
}
CMD_RE = re.compile(r"/([a-z0-9_-]+)(?=\s|$)\s*")


def split_command(text):
    """「/eli15 什麼是 DNS」→ ("eli15", "什麼是 DNS")。不認得的 /xxx 當一般文字，不會誤吃掉"""
    if (m := CMD_RE.match(text.strip())) and m[1] in COMMANDS:
        return m[1], text.strip()[m.end():]
    return None, text


SCHEMA = """
CREATE TABLE IF NOT EXISTS chat.threads (
  id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'regular',
  created_at TEXT, updated_at TEXT);
-- message 是 assistant-ui 的 ThreadMessage JSON，原樣存、原樣還；parent_id 讓編輯/重新產生的分支也留得住
CREATE TABLE IF NOT EXISTS chat.messages (
  id TEXT PRIMARY KEY, thread_id TEXT NOT NULL, parent_id TEXT, message TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS chat.messages_thread ON messages (thread_id);
-- 抓過的網頁（所有對話共用）;thread_sources 決定哪個對話用哪些，rowid 順序就是來源編號
CREATE TABLE IF NOT EXISTS chat.sources (
  url TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', updated_at TEXT);
CREATE TABLE IF NOT EXISTS chat.thread_sources (
  thread_id TEXT NOT NULL, url TEXT NOT NULL, PRIMARY KEY (thread_id, url));
CREATE TABLE IF NOT EXISTS chat.chunks (
  url TEXT NOT NULL, idx INTEGER NOT NULL, text TEXT NOT NULL, vec BLOB NOT NULL, model TEXT NOT NULL,
  PRIMARY KEY (url, idx));
-- 關鍵字索引，跟 chunks 一對一，由 index() 同步寫入。trigram:中文沒有空白斷詞，unicode61 會把整句當成一個詞；
-- trigram 把每 3 個字當一個詞，等於子字串搜尋（SQLite 3.34+ 內建，不用裝斷詞套件）
CREATE VIRTUAL TABLE IF NOT EXISTS chat.chunks_fts USING fts5(text, url UNINDEXED, idx UNINDEXED, tokenize='trigram');
-- 長期記憶：關於使用者的事，跨對話共用，每次回答都放進 system prompt
CREATE TABLE IF NOT EXISTS chat.memories (id INTEGER PRIMARY KEY, text TEXT NOT NULL, created_at TEXT);
"""

# 只收 ASCII 網址字元：中文和全形標點（「，」「。」）一出現網址就結束
# 關鍵字檢索的切詞：一段連續的中日韓文字，或一段英數詞（含 _ . - 這類參數名、版本號常用的字元）
TERM_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\uf900-\ufaff]+"
                     r"|[A-Za-z0-9_][A-Za-z0-9_.\-]*[A-Za-z0-9_]|[A-Za-z0-9_]")
URL_RE = re.compile(r"https?://[\w\-.~:/?#\[\]@!$&'()*+,;=%]+", re.ASCII)
TRAILING = ".,;:!?'\""
# 串流時可以安全切開送出的地方：詞不會跨過這些字元
SAFE_CUT = " \n\t，。、；：？！）」』】.,;:!?)"


def connect(kb_file, chat_file):
    """main = 書籤庫 kb.db(只讀 articles),chat = 對話與來源"""
    conn = ingest.connect(kb_file)
    conn.execute("ATTACH DATABASE ? AS chat", (str(chat_file),))
    conn.executescript(SCHEMA)
    _backfill_fts(conn)
    return conn


def _backfill_fts(conn):
    """加上關鍵字索引之前建的 chat.db:段落有、索引是空的 → 補一次。
    BEGIN IMMEDIATE 之後再檢查一次：兩個請求同時進來，只有一個會補，不會補兩份"""
    if conn.execute("SELECT 1 FROM chat.chunks_fts LIMIT 1").fetchone() \
            or not conn.execute("SELECT 1 FROM chat.chunks LIMIT 1").fetchone():
        return
    conn.execute("BEGIN IMMEDIATE")
    if not conn.execute("SELECT 1 FROM chat.chunks_fts LIMIT 1").fetchone():
        conn.execute("INSERT INTO chat.chunks_fts (text, url, idx) SELECT text, url, idx FROM chat.chunks")
    conn.commit()


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def find_urls(text):
    """訊息裡的網址，去重保序。句尾標點不算；右括號沒配對才去掉（維基百科的網址本身有括號）"""
    out = []
    for u in URL_RE.findall(text):
        u = u.rstrip(TRAILING)
        while u.endswith(")") and u.count("(") < u.count(")"):
            u = u[:-1].rstrip(TRAILING)
        if u not in out:
            out.append(u)
    return out


def chunk_text(text, size=CHUNK_CHARS):
    """依段落裝箱：段落不拆開，湊滿 size 字就換下一塊；單一段落比 size 還長才硬切。
    ponytail: 不做重疊切塊。答案剛好跨兩塊時會漏一半，真的常發生再加 overlap"""
    chunks, buf = [], ""
    for para in (p.strip() for p in text.split("\n")):
        if not para:
            continue
        if buf and len(buf) + 1 + len(para) > size:
            chunks.append(buf)
            buf = ""
        while len(para) > size:
            chunks.append(para[:size])
            para = para[size:]
        buf = f"{buf}\n{para}" if buf else para
    if buf:
        chunks.append(buf)
    return chunks


# ---------- 來源 ----------

def _fetch(conn, url):
    """回傳 (title, body, status, reason)。書籤庫裡已經有正文的就不重抓"""
    a = conn.execute("SELECT title, body FROM articles WHERE url = ? AND body != ''", (url,)).fetchone()
    if a:
        return a["title"], a["body"], "ok", ""
    # 使用者親手丟進對話的網址就等於同意 → 政府網站不再逐筆詢問(也避免在伺服器裡卡住等 input())
    content, status, reason = ingest.fetch_content(url, allow_gov=True)
    if not content:
        return "", "", status, reason
    return content["title"] or url, content["body"], "ok", ""


def add_source(conn, thread_id, url):
    """把網址掛到對話上。失敗過的會重抓：使用者又丟一次，就是想再試一次"""
    conn.execute("INSERT OR IGNORE INTO chat.thread_sources (thread_id, url) VALUES (?, ?)", (thread_id, url))
    old = conn.execute("SELECT status FROM chat.sources WHERE url = ?", (url,)).fetchone()
    if not old or old["status"] != "ok":
        title, body, status, reason = _fetch(conn, url)
        conn.execute(
            "INSERT INTO chat.sources (url, title, body, status, reason, updated_at) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(url) DO UPDATE SET title = excluded.title, body = excluded.body, "
            "status = excluded.status, reason = excluded.reason, updated_at = excluded.updated_at",
            (url, title, body, status, reason, now()))
    conn.commit()


def thread_sources(conn, thread_id):
    """對話的來源清單，n 是引用編號（加入順序，失敗的也佔號，面板上的編號才對得起來）"""
    rows = conn.execute(
        "SELECT s.url, s.title, s.status, s.reason, length(s.body) AS chars "
        "FROM chat.thread_sources t JOIN chat.sources s USING (url) "
        "WHERE t.thread_id = ? ORDER BY t.rowid", (thread_id,)).fetchall()
    return [{"n": n, **dict(r)} for n, r in enumerate(rows, 1)]


def memories(conn):
    return [dict(r) for r in conn.execute("SELECT id, text FROM chat.memories ORDER BY id")]


# ---------- 檢索 ----------

def _unit(v):
    norm = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / norm for x in v]


def embed(texts):
    out = []
    for i in range(0, len(texts), 32):
        out += ollama.embed(model=EMBED_MODEL, input=texts[i:i + 32], options=EMBED_OPTIONS)["embeddings"]
    return [_unit(v) for v in out]


def needs_index(conn, url):
    return not conn.execute("SELECT 1 FROM chat.chunks WHERE url = ? AND model = ? LIMIT 1",
                            (url, EMBED_MODEL)).fetchone()


def index(conn, url):
    """切塊 + embedding。換了 embedding 模型就整份重建（不同模型的向量不能比）"""
    s = conn.execute("SELECT title, body FROM chat.sources WHERE url = ?", (url,)).fetchone()
    pieces = chunk_text(s["body"])
    # 段落前補上標題再 embed:段落常常只寫「它」「這個做法」，標題替它補上主題
    vecs = embed([f"{s['title']}\n{p}" for p in pieces]) if pieces else []
    conn.execute("DELETE FROM chat.chunks WHERE url = ?", (url,))
    conn.executemany("INSERT INTO chat.chunks (url, idx, text, vec, model) VALUES (?, ?, ?, ?, ?)",
                     [(url, i, p, array("f", v).tobytes(), EMBED_MODEL)
                      for i, (p, v) in enumerate(zip(pieces, vecs))])
    # 關鍵字索引跟著換，同一個 transaction:中途失敗兩邊一起回滾，不會對不上
    # ponytail: trigram 查不到少於 3 個字的詞（例如「快取」），查詢端要自己退回純向量
    conn.execute("DELETE FROM chat.chunks_fts WHERE url = ?", (url,))
    conn.executemany("INSERT INTO chat.chunks_fts (text, url, idx) VALUES (?, ?, ?)",
                     [(p, url, i) for i, p in enumerate(pieces)])
    conn.commit()


def _vec(blob):
    a = array("f")
    a.frombytes(blob)
    return a


def _in(urls):
    return ",".join("?" * len(urls))


def _vector_ranked(conn, urls, query):
    """向量都是單位長度 → 內積就是 cosine。
    ponytail: 純 Python 暴力比對。一個對話幾十個來源、上千塊都在百毫秒內；
              要拿整個書籤庫一起檢索時再換 sqlite-vec"""
    q = embed([QUERY_PREFIX + query])[0]
    rows = conn.execute(f"SELECT url, idx, text, vec FROM chat.chunks WHERE model = ? AND url IN ({_in(urls)})",
                        (EMBED_MODEL, *urls)).fetchall()
    return sorted(rows, key=lambda r: -sum(map(operator.mul, q, _vec(r["vec"]))))[:CANDIDATES]


def fts_terms(query):
    """問題 → FTS5 查詢字串。TERM_RE 只留英數、_ . - 和中日韓文字，再把每個詞包成 "…" →
    使用者打的 " * ( 根本進不來，NEAR、AND 也只是普通字，不會讓 FTS 語法報錯。
    英數詞（錯誤碼、參數名）和一整段中文各當一個詞；少於 3 個字的 trigram 查不到，直接丟掉，
    全部丟光就回傳空字串，呼叫端退回純向量。
    中文刻意不切成每 3 字一組：試過，「是什麼」這種組合到處都命中，評測的 cross_lang MRR 從 1.00 掉到 0.83"""
    terms = [t for t in TERM_RE.findall(query) if len(t) >= 3]
    return " OR ".join(f'"{t}"' for t in dict.fromkeys(terms))


def _keyword_ranked(conn, urls, query):
    match = fts_terms(query)
    if not match:
        return []
    return conn.execute(f"SELECT url, idx, text FROM chat.chunks_fts WHERE chunks_fts MATCH ? "
                        f"AND url IN ({_in(urls)}) ORDER BY rank LIMIT ?", (match, *urls, CANDIDATES)).fetchall()


def rrf(rankings, k):
    """Reciprocal Rank Fusion:每份排名的第 r 名得 1/(RRF_K + r) 分，加總後取前 k。
    只看名次不看分數 → cosine 和 bm25 不同尺度也不用調權重"""
    score, row = {}, {}
    for ranking in rankings:
        for rank, r in enumerate(ranking, 1):
            key = (r["url"], r["idx"])
            score[key] = score.get(key, 0) + 1 / (RRF_K + rank)
            row.setdefault(key, r)
    return [row[key] for key in sorted(score, key=score.get, reverse=True)[:k]]


def retrieve(conn, urls, query, k=TOP_K):
    """混合檢索：向量（換句話說、跨語言）+ 關鍵字（錯誤碼、參數名、專有名詞）各取前 CANDIDATES 名，RRF 合併"""
    return rrf([_vector_ranked(conn, urls, query), _keyword_ranked(conn, urls, query)], k)


def first_chunks(conn, urls, k=TOP_K):
    """只丟網址沒問問題 → 整理重點，取每個來源的開頭幾塊。
    ponytail: 長文只看得到前段；要整篇摘要時改成 map-reduce 或直接用書籤庫的知識文檔"""
    per = max(1, k // len(urls))
    return conn.execute(f"SELECT url, idx, text FROM chat.chunks WHERE model = ? AND idx < ? AND url IN ({_in(urls)})",
                        (EMBED_MODEL, per, *urls)).fetchall()


def context_block(hits, ok):
    groups = {}
    for h in sorted(hits, key=lambda h: (ok[h["url"]]["n"], h["idx"])):
        groups.setdefault(h["url"], []).append(h["text"])
    return "資料來源：\n\n" + "\n\n".join(
        f"[{ok[u]['n']}] {ok[u]['title']}\n網址：{u}\n" + "\n…\n".join(texts) for u, texts in groups.items())


# ---------- 回答 ----------

@lru_cache(maxsize=None)
def capabilities(model):
    return set(ollama.show(model).capabilities or [])


def chat_models():
    """選單上的模型：裝好的聊天模型全列。CHAT_MODELS 裡的照順序排前面，其他照 Ollama 的順序（最近更新的在前）。
    embedding 模型不能聊天；雲端模型（gemma4:cloud、gpt-oss:120b-cloud）會把來源和記憶送出本機 → 都不列"""
    installed = [m.model for m in ollama.list().models]
    others = [m for m in installed if m not in CHAT_MODELS and not m.endswith((":cloud", "-cloud"))
              and "completion" in capabilities(m)]
    return [m for m in CHAT_MODELS if m in installed] + others


def explain(e):
    if isinstance(e, ollama.ResponseError):
        return f"Ollama 錯誤：{e.error}"
    if isinstance(e, ConnectionError):     # ollama-python 連不上伺服器時丟的是內建 ConnectionError
        return "連不上 Ollama，請先啟動 Ollama 再試一次"
    return f"{e.__class__.__name__}: {e}"


def answer(conn, thread_id, messages, model=CHAT_MODEL, think=False):
    """串流回答，產生事件：status(進度)、sources(這次用到的來源)、reasoning / text(增量)、done(完整全文)。
    messages = [{"role", "text"}, ...]，最後一則是這次的提問"""
    cmd, question = split_command(messages[-1]["text"])
    if cmd and not question.strip():   # 只打 /eli15：把上一個回答用這個方式重講
        replied = any(m["role"] == "assistant" and m["text"] for m in messages[:-1])
        # /quiz 不用先聊過：對話有來源就能出題
        if not replied and not (COMMANDS[cmd].get("bare_with_sources") and thread_sources(conn, thread_id)):
            yield {"type": "done", "text": f"在 /{cmd} 後面接你的問題，例如「/{cmd} 什麼是 DNS？」"}
            return
        question = COMMANDS[cmd]["redo"]
    mentioned = find_urls(question)
    ok_before = {s["url"] for s in thread_sources(conn, thread_id) if s["status"] == "ok"}
    for url in mentioned:
        if url not in ok_before:
            yield {"type": "status", "text": f"正在讀取 {urlparse(url).netloc}…"}
            add_source(conn, thread_id, url)

    srcs = thread_sources(conn, thread_id)
    ok = {s["url"]: s for s in srcs if s["status"] == "ok"}
    note = "".join(f"> 無法讀取 {s['url']}:{s['reason']}\n\n"
                   for s in srcs if s["url"] in mentioned and s["status"] != "ok")
    if todo := [u for u in ok if needs_index(conn, u)]:
        yield {"type": "status", "text": f"建立索引中（{len(todo)} 個來源）…"}
        for u in todo:
            index(conn, u)

    query = URL_RE.sub("", question).strip()
    # 提問裡貼了網址 → 「這篇」就是指它，只在它裡面找；沒貼就在整個對話的來源裡找
    mentioned_ok = [u for u in mentioned if u in ok]
    scope = mentioned_ok or list(ok)
    if not query:
        if not mentioned_ok:
            yield {"type": "done", "text": note.strip() or "請輸入問題，或貼上網址加入資料來源。"}
            return
        question = "請用條列整理這些來源的重點。"
        hits = first_chunks(conn, mentioned_ok)
    elif scope:
        yield {"type": "status", "text": "搜尋相關段落…"}
        # 追問（「那第二點呢？」）本身沒主題 → 連上一個問題一起找
        prev = [split_command(m["text"])[1] for m in messages[:-1] if m["role"] == "user"][-1:]
        hits = retrieve(conn, scope, "\n".join([URL_RE.sub("", p) for p in prev] + [query]))
    else:
        hits = []

    used = sorted({h["url"] for h in hits}, key=lambda u: ok[u]["n"])
    yield {"type": "sources", "sources": [{"n": ok[u]["n"], "url": u, "title": ok[u]["title"]} for u in used]}

    system = SYSTEM if hits else NO_SOURCE
    # 每次回答都重讀記憶：設定裡剛改的，下一題就生效
    if mem := memories(conn):
        system += MEMORY.format(items="\n".join(f"- {m['text']}" for m in mem))
    if cmd:
        system += COMMANDS[cmd]["prompt"]
    prompt = [{"role": "system", "content": system}]
    prompt += [{"role": m["role"], "content": split_command(m["text"])[1][:4000]} for m in messages[-1 - HISTORY:-1]
               if m["role"] in ("user", "assistant") and m["text"]]
    prompt.append({"role": "user", "content": f"{context_block(hits, ok)}\n\n問題：{question}" if hits else question})

    # 推理模式要先想上千字才開口（M2 Pro 上要等幾十秒）→ 預設關掉，前端「深入思考」才打開。
    # 不支援推理的模型（Granite、TAIDE）帶 think 參數 Ollama 會報錯，所以只給支援的
    kwargs = {"think": bool(think) or model in ALWAYS_THINK} if "thinking" in capabilities(model) else {}
    options = {**OPTIONS, "num_ctx": CHAT_MODELS.get(model, NUM_CTX)}
    yield {"type": "status", "text": "閱讀來源、撰寫回答中…" if hits else "撰寫回答中…"}
    shown, pending = note, ""
    if note:
        yield {"type": "text", "delta": note}
    for part in ollama.chat(model=model, messages=prompt, stream=True, options=options, **kwargs):
        if thought := part["message"].get("thinking"):
            yield {"type": "reasoning", "delta": ingest.to_tw(thought)}
        if delta := part["message"]["content"]:
            pending = (pending + delta).lstrip() if not shown else pending + delta
            # 簡轉繁是整個詞一起換：「软」「件」分兩段來就會轉錯。只在標點、空白處切開送出，
            # 詞就不會被拆開，送出去的字之後不會再變。前端打字動畫遇到「前面的字變了」會整段重打，看起來就是閃一下
            if cut := max(pending.rfind(c) for c in SAFE_CUT) + 1:
                out, pending = ingest.to_tw(pending[:cut]), pending[cut:]
                shown += out
                yield {"type": "text", "delta": out}
    if pending:
        shown += (out := ingest.to_tw(pending))
        yield {"type": "text", "delta": out}
    yield {"type": "done", "text": shown}   # 跟串流送出的一字不差，畫面才不會在最後重打一次
