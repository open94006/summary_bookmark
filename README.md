# 書籤知識庫

把瀏覽器匯出的書籤，用本機 AI 模型整理成可以搜尋的繁體中文知識庫。

```
bookmarks.html → trafilatura 擷取正文 → Ollama 產生知識文檔＋分類標籤 → SQLite (kb.db) → Flask 網站瀏覽
```

每筆書籤會產出：

- 300 字以上的知識文檔
- 3–5 條重點
- 3 條延伸學習路線
- 1 個分類（資安、前端、後端、網路與基礎建設、DevOps、AI與資料、工具與服務、其他）與 3–5 個標籤

所有輸出都是台灣繁體中文：prompt 要求之外，再用 opencc（s2twp）轉一次。

## 檔案

| 檔案 | 用途 |
|---|---|
| `ingest.py` | 整理程式：解析書籤、抓正文、呼叫模型、寫入資料庫 |
| `app.py` | Flask 網站：列表、搜尋、篩選、詳情、新增網址 |
| `templates/` | 網頁樣板（`list.html`、`detail.html`） |
| `bookmarks.html` | 預設輸入的書籤檔（瀏覽器匯出的 HTML） |
| `kb.db` | SQLite 資料庫，只有一張 `articles` 表 |
| `Dockerfile` | 部署到 Cloud Run 用的唯讀版 |
| `tests/` | pytest 測試，`pytest` 執行 |
| `v1/bookmarks.py` | 第一版腳本，只留檔參考，現行流程不會用到 |

`v1/bookmarks.py` 是改寫前的第一版：用 requests 抓網頁、呼叫一次模型，把結果輸出成一份 Markdown 檔，沒有資料庫、分類和網站。現在的 `ingest.py` 是由它改寫而來。

## 安裝

需要 Python 3.12 以上。要整理新書籤的話，還需要 [Ollama](https://ollama.com)。

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

`ingest.py` 的 `MODELS` 列出了可用的模型，要先在 Ollama 準備好：

| 模型 | 用途 |
|---|---|
| `taide-2602` | 預設的長文模型，繁中品質優先 |
| `qwen3:4b` | 預設的分類模型，速度優先 |
| `Llama-3.1-TAIDE-LX-8B-Chat`、`qwen2.5-coder:7b` | 備選 |

只想瀏覽現有的 `kb.db` 的話，不需要 Ollama。

## 整理書籤（ingest.py）

```bash
python ingest.py --limit 3        # 先試跑 3 筆
python ingest.py                  # 全部跑，已完成的會自動跳過
```

| 參數 | 說明 |
|---|---|
| `--file` | 書籤檔路徑，預設 `bookmarks.html` |
| `--db` | 資料庫路徑，預設 `kb.db` |
| `--url URL` | 只處理這一個網址（失敗過的會重做；已完成的要加 `--retry` 才重跑） |
| `--limit N` | 只處理前 N 筆 |
| `--retry` | 先前失敗或略過的也重跑（預設不重跑） |
| `--doc-model` / `--tag-model` | 切換長文模型與分類模型 |
| `--allow-gov` | 台灣政府網站不逐筆詢問，一律處理 |

低配電腦可以兩個都改用小模型：

```bash
python ingest.py --doc-model qwen3:4b --tag-model qwen3:4b
```

### 會被略過的網站

以下網站會自動略過，規則寫在 `ingest.py` 的 `SKIP_RULES`，網址含有清單中的字串就命中：

- 社群網站
- AI 問答網站
- 工作環境
- 購物網站
- 金流相關
- 需要登入的網站

另外兩種情況的處理方式：

- **抓不到正文、但頁面有密碼欄：** 視為登入頁，略過。
- **台灣政府網站：** 不自動略過，會在終端機逐筆詢問。背景執行時問不到，會先標成 `ask_gov`，下次在終端機重跑時再問。

### 資料狀態（`status` 欄位）

| 狀態 | 意思 |
|---|---|
| `pending` | 已登記，待處理 |
| `ok` | 完成 |
| `fetch_fail` | 下載失敗或取不到正文 |
| `skip_login` | 需要登入 |
| `skip_policy` | 命中略過規則 |
| `ask_gov` | 政府網站，等你確認 |
| `ai_fail` | 模型產生失敗 |

## 瀏覽網站（app.py）

```bash
flask --app app run --port 5050
```

打開 http://localhost:5050 。macOS 的 AirPlay 接收器常佔用預設的 5000 埠，所以改用 5050。

網站的功能：

- **首頁：** 列出所有已完成的文章，可依關鍵字搜尋（標題、正文、知識文檔、標籤）、依分類或模型篩選，點標籤也能篩選。
- **未成功：** 點首頁的「未成功 N 篇」，可以看失敗或被略過的書籤和原因。
- **新增：** 貼上網址，或上傳瀏覽器匯出的書籤檔，選好模型後按「加入處理」。網站會在背景跑 `ingest.py`，首頁會自動刷新顯示進度。這個功能需要本機的 Ollama 正在執行。
- **詳情頁：** 顯示知識文檔、重點、延伸學習路線和原文連結。

設定環境變數 `READONLY=1` 會關掉新增功能，雲端版就是用這個設定。

## 測試

```bash
pip install -r requirements-dev.txt
pytest
```

測試不連網、不呼叫 Ollama：網路下載與模型回應都換成假的，資料庫用暫存檔，不會動到 `kb.db`。書籤檔用的是 `tests/fixtures/bookmarks.html`，不是你自己的 `bookmarks.html`。

## 部署到 Cloud Run（唯讀）

`kb.db` 會直接包進映像檔，雲端版只能瀏覽、不能新增。要更新內容，就在本機整理完再重新部署一次：

```bash
gcloud run deploy bookmark --source .
```

`kb.db` 在 `.gitignore` 裡。`.gcloudignore` 一定要保留：少了它，gcloud 會沿用 `.gitignore`，上傳的映像檔就沒有資料庫。
