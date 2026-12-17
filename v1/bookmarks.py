"""
書籤知識庫整理腳本
流程:解析 bookmarks.html → 爬取內文 → 逐筆呼叫本機 Ollama 模型 → 輸出 Markdown

需求:
1. 輸出繁體中文(台灣)與英數字,嚴禁簡體
2. 需要帳號密碼的網站略過
3. 每筆產出 300 字以上知識文檔,有程式碼用程式碼區塊示範
4. 每筆附三個可延伸的學習路線/管道
"""

import ollama                       # 官方套件,自動連 localhost:11434
import requests
from bs4 import BeautifulSoup

BOOKMARKS_FILE = "bookmarks.html"

# MODEL = "qwen2.5-coder:7b"
MODEL = "taide-2602"

# OUTPUT_FILE = "knowledge_base_taide.md"
OUTPUT_FILE = "knowledge_base_qwen.md"

HEADERS = {"User-Agent": "Mozilla/5.0 (bookmark-organizer)"}
MAX_CONTENT = 6000              # 餵給模型的內文上限字元,避免爆 context

# 需要帳號密碼 / 登入牆的網域,直接略過(需求 2)
# ponytail: 硬編清單,不夠再加;登入偵測另有 password 欄位那道
LOGIN_DOMAINS = (
    "mail.google.com", "gmail.com", "facebook.com", "instagram.com",
    "linkedin.com", "twitter.com", "x.com", "netflix.com", "notion.so",
    "web.whatsapp.com", "discord.com/channels", "account", "login", "signin",
)

# opencc 若有安裝就用來保證繁體(需求 1);沒有就只靠 prompt
try:
    from opencc import OpenCC
    _cc = OpenCC("s2twp")           # 簡體 → 台灣正體(含慣用詞)
    to_tw = _cc.convert
except Exception:
    def to_tw(s):                   # ponytail: 沒 opencc 就原樣回傳
        return s


def parse_bookmarks(filepath):
    """解析瀏覽器匯出的 HTML,回傳 [{title, url}, ...]"""
    with open(filepath, "r", encoding="utf-8") as f:
        soup = BeautifulSoup(f, "html.parser")
    bookmarks = []
    for a in soup.find_all("a"):
        href = a.get("href")
        title = a.get_text(strip=True)
        if href and href.startswith("http"):
            bookmarks.append({"title": title, "url": href})
    return bookmarks


def is_login_site(url):
    """URL 命中登入網域清單就判定為需登入"""
    low = url.lower()
    return any(d in low for d in LOGIN_DOMAINS)


def fetch_content(url):
    """爬取網頁純文字內文。回傳 (text, skip_reason)。skip_reason 非 None 代表略過"""
    if is_login_site(url):
        return None, "疑似需登入/帳密網站"
    try:
        r = requests.get(url, headers=HEADERS, timeout=15)
    except requests.RequestException as e:
        return None, f"爬取失敗:{e.__class__.__name__}"
    if r.status_code in (401, 403):
        return None, f"需授權({r.status_code})"
    if r.status_code != 200:
        return None, f"HTTP {r.status_code}"

    soup = BeautifulSoup(r.text, "html.parser")
    # 有 password 欄位 → 登入頁,略過(需求 2)
    if soup.find("input", {"type": "password"}):
        return None, "頁面含密碼輸入欄"

    for tag in soup(["script", "style", "nav", "footer", "header"]):
        tag.decompose()
    text = " ".join(soup.get_text(" ", strip=True).split())
    if len(text) < 80:
        return None, "內文過少,無法摘要"
    return text[:MAX_CONTENT], None


def analyze_bookmark(title, url, content):
    """請本機模型針對單筆書籤產生知識文檔(需求 1/3/4)"""
    prompt = f"""你是台灣的知識庫整理助手。以下是一個網頁書籤與其實際內文。

標題:{title}
網址:{url}
內文:
{content}

嚴格要求:
1. 全程使用台灣人習慣的繁體中文與英數字,嚴禁出現任何簡體字。
2. 輸出一份 300 字以上的知識文檔,說明這個網頁在講什麼、重點知識與可帶走的觀念。
3. 若內容涉及程式碼,務必用 Markdown 程式碼區塊(```語言)示範一段可讀的範例。
4. 最後列出三個可延伸的學習路線或管道(具體到書名、課程、官方文件或關鍵字)。

直接輸出 Markdown 內文,不要客套話,不要重複標題與網址。"""

    response = ollama.chat(
        model=MODEL,
        messages=[{"role": "user", "content": prompt}],
    )
    return to_tw(response["message"]["content"].strip())


def main():
    bookmarks = parse_bookmarks(BOOKMARKS_FILE)
    print(f"共讀取到 {len(bookmarks)} 筆書籤,開始整理...\n")

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        f.write("# 我的書籤知識庫\n\n")
        skipped = []
        for i, bm in enumerate(bookmarks, 1):
            print(f"[{i}/{len(bookmarks)}] {bm['title'][:40]}")
            content, skip = fetch_content(bm["url"])
            if skip:
                print(f"    略過:{skip}")
                skipped.append((bm, skip))
                continue

            doc = analyze_bookmark(bm["title"], bm["url"], content)
            f.write(f"## {to_tw(bm['title'])}\n\n")
            f.write(f"<{bm['url']}>\n\n")
            f.write(doc + "\n\n---\n\n")
            f.flush()               # 邊跑邊存,中斷也保住已完成的

        if skipped:
            f.write("## 略過清單\n\n")
            for bm, reason in skipped:
                f.write(f"- [{to_tw(bm['title'])}]({bm['url']}) — {reason}\n")

    print(f"\n完成!已輸出到 {OUTPUT_FILE}(略過 {len(skipped)} 筆)")


if __name__ == "__main__":
    main()
