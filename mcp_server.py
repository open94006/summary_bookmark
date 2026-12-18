"""唯讀 MCP server：讓 Claude Code、Jan、LM Studio 這些 MCP client 查書籤庫。

    claude mcp add bookmark -- <專案>/.venv/bin/python <專案>/mcp_server.py

走 stdio:client 把這支程式當子行程啟動，不開任何網路埠。
只讀 kb.db 裡整理完成（status = 'ok'）的文章；對話與記憶在 chat.db，這裡完全不碰。
"""

import json
import sqlite3
from pathlib import Path

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

# client 啟動時的工作目錄不一定是專案資料夾 → 用這支檔案的位置找 kb.db
DB_FILE = Path(__file__).resolve().parent / "kb.db"
COLUMNS = ("title", "url", "tags", "category", "doc", "body")

mcp = MCPServer("BookMark")


def _db():
    """mode=ro:連線層就擋掉寫入；檔案不存在時直接報錯，不會像預設模式那樣偷偷建一個空的"""
    conn = sqlite3.connect(f"{Path(DB_FILE).resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _like(term):
    """使用者的 % 和 _ 當成一般字元，不是萬用字元"""
    return "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


@mcp.tool()
def search_bookmarks(query: str, limit: int = 10) -> list[dict]:
    """搜尋使用者的書籤知識庫（已整理成繁體中文知識文檔的技術文章）。
    query 用空白分隔多個關鍵字，每個都要出現（比對標題、網址、標籤、分類、知識文檔與原文）。
    回傳 url、title、category、tags；要看內容再用 get_article(url)。"""
    terms = query.split()
    if not terms:
        raise ToolError("query 不能是空的")
    any_col = "(" + " OR ".join(f"{c} LIKE ? ESCAPE '\\'" for c in COLUMNS) + ")"
    sql = ("SELECT url, title, category, tags FROM articles WHERE status = 'ok' AND "
           + " AND ".join([any_col] * len(terms)) + " ORDER BY add_date DESC LIMIT ?")
    params = [p for t in terms for p in [_like(t)] * len(COLUMNS)] + [max(1, min(limit, 50))]
    with _db() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [{**dict(r), "tags": json.loads(r["tags"] or "[]")} for r in rows]


@mcp.tool()
def get_article(url: str) -> dict:
    """讀一篇書籤的知識文檔（300 字以上的繁中整理）、重點與延伸學習路線。url 用 search_bookmarks 回傳的。"""
    with _db() as conn:
        r = conn.execute("SELECT url, title, category, tags, doc, key_points, explore FROM articles "
                         "WHERE url = ? AND status = 'ok'", (url,)).fetchone()
    if not r:
        raise ToolError(f"書籤庫裡沒有這篇，或還沒整理完成：{url}")
    return {**dict(r), **{k: json.loads(r[k] or "[]") for k in ("tags", "key_points", "explore")}}


if __name__ == "__main__":
    mcp.run()
