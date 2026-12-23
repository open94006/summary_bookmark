# BookMark.

書籤知識庫。
把網頁書籤變成可以對話的資料來源。全部在本機跑，用 Ollama 上的開源模型，不呼叫任何雲端 AI。

網站分成兩塊，另外有一頁介紹（`/about`，可以操作的問答示範與安裝說明，雲端唯讀版也看得到）：

- **聊天室（`/`）**：每個對話是一個主題，丟進去的網址就是它的資料來源（類似 NotebookLM）。模型只根據這些網頁回答，句尾標出 [1]、[2]，點了就連回原文。
- **書籤庫（`/library`）**：原本的功能，把瀏覽器匯出的書籤整理成知識文檔，可以搜尋、篩選。書籤庫裡的文章也能直接加進對話當來源。

```
聊天室  網址 → trafilatura 擷取正文 → 切段 → qwen3-embedding 向量 → chat.db
        提問 → 只在這個對話的來源裡，用向量＋關鍵字（FTS5）找最相關的段落 → qwen3.5:9b 依段落回答並標註出處

書籤庫  bookmarks.html → trafilatura 擷取正文 → Ollama 產生知識文檔＋分類標籤 → kb.db
```

書籤庫的每筆書籤會產出：

- 300 字以上的知識文檔
- 3–5 條重點
- 3 條延伸學習路線
- 1 個分類（資安、前端、後端、網路與基礎建設、DevOps、AI與資料、工具與服務、其他）與 3–5 個標籤

所有輸出都是台灣繁體中文：prompt 要求之外，再用 opencc（s2twp）轉一次，聊天室的回答也一樣。

## 檔案

| 檔案 | 用途 |
|---|---|
| `ingest.py` | 整理程式：解析書籤、抓正文、呼叫模型、寫入資料庫 |
| `rag.py` | 聊天室的資料來源與回答：抓網頁、切段、embedding、檢索、串流回答 |
| `app.py` | Flask 網站：聊天室的 `/api`、服務前端，以及書籤庫的列表、搜尋、新增網址 |
| `mcp_server.py` | 唯讀 MCP server，讓 Claude Code 這類 MCP client 查書籤庫，見「給其他 AI 工具用（MCP）」 |
| `web/` | 聊天室前端：Vite + React + [assistant-ui](https://www.assistant-ui.com/) |
| `templates/` | 書籤庫（`list.html`、閱讀頁 `article.html`）與介紹頁（`about.html`）的網頁樣板 |
| `bookmarks.html` | 預設輸入的書籤檔（瀏覽器匯出的 HTML） |
| `kb.db` | 書籤庫，只有一張 `articles` 表 |
| `chat.db` | 對話、訊息、對話的來源、段落向量。私人資料，不進 git、不部署 |
| `Dockerfile` | 部署到 Cloud Run 用的唯讀版 |
| `tests/` | pytest 測試，`pytest` 執行 |
| `eval/` | 聊天室檢索的評測集與腳本，見「檢索評測」 |
| `v1/bookmarks.py` | 第一版腳本，只留檔參考，現行流程不會用到 |

`v1/bookmarks.py` 是改寫前的第一版：用 requests 抓網頁、呼叫一次模型，把結果輸出成一份 Markdown 檔，沒有資料庫、分類和網站。現在的 `ingest.py` 是由它改寫而來。

## 安裝

需要 Python 3.12 以上、[Ollama](https://ollama.com)，聊天室的前端還需要 Node.js 22 與 pnpm。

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
| `gemma4:12b`、`granite4.1:8b` | 備選，跟聊天室共用 |

只想瀏覽現有的 `kb.db` 的話，不需要 Ollama。

## 聊天室

### 第一次啟動

```bash
ollama pull qwen3.5:9b                # 聊天模型，6.6 GB
ollama pull qwen3-embedding:0.6b      # 檢索用的 embedding 模型，0.64 GB
cd web && pnpm install && pnpm build && cd ..
flask --app app run --port 5050
```

打開 http://localhost:5050 。之後只要 `flask --app app run --port 5050`；改了 `web/` 才要重新 `pnpm build`。

### 怎麼用

- **左欄是對話清單**：一個對話就是一個主題，可以重新命名、刪除。
- **右欄是這個對話的資料來源**：貼上網址（一次貼好幾個也可以），或按「從書籤庫加入」挑已經整理過的書籤。編號就是回答裡 [1]、[2] 指的來源。
- **在對話裡直接貼網址也會變成來源**：
  - 只貼網址、不打字：整理那幾篇的重點。
  - 網址加上問題（例如「https://… 這篇的重點是什麼」）：只在那篇裡找答案。
  - 只打問題：在這個對話所有的來源裡找。
- **輸入框左下角**有三個設定：
  - **深入思考**：打開後模型會先推理再回答，品質較好但要多等幾十秒，推理過程收在回答上方的摺疊區塊。
  - **模型**：切換回答用的模型，和深入思考一樣記在瀏覽器裡。
  - **記憶**：寫下關於你的事（職稱、程度、偏好的回答方式），所有對話共用。每次回答前後端都會重讀記憶、放進 system prompt，改了下一題就生效；記憶只影響回答方式，不會被當成來源引用。
- **指令**：在輸入框打「/」會跳出指令選單，也可以直接手打。指令只影響這一題，下一題就恢復正常。
  - `/eli15 問題`：把你當成 15 歲來解釋，用白話和生活比喻，專有名詞先講清楚；只打 `/eli15` 會把上一個回答用這個方式重講。
  - `/steps 問題`：整理成照著做的步驟，含前置條件、指令區塊、怎麼確認成功、常見錯誤。
  - `/code 問題`：直接給可執行的程式碼範例，附執行方式與預期輸出。
  - `/quiz`：出 3–5 題選擇題，解答放最後；對話有來源時，只打 `/quiz` 就會根據來源出題。
  - 新增指令只要改 `rag.py` 的 `COMMANDS`，前端選單會自動出現。
- **手機**：畫面寬度不到 1024px 時，對話清單和資料來源會收成左右抽屜，用上方的「☰」和「來源」打開；點遮罩、按 Esc 或選了對話都會收起來。

網頁抓取沿用書籤庫的規則：社群、購物、金流、登入牆這些網站一樣會被略過，來源旁會顯示原因。政府網站不再逐筆詢問，因為是你親手貼的網址。

### 模型（以 M2 Pro 16GB 為準）

| 模型 | 大小 | 用途 | 說明 |
|---|---|---|---|
| `qwen3.5:9b` | 6.6 GB | 預設聊天模型 | 最快、最守來源，引用標得最穩 |
| `gemma4:12b` | 8.0 GB | 聊天 | 結構最完整（小標、條列、引用），支援深入思考；速度約慢三成 |
| `granite4.1:8b` | 5.3 GB | 聊天 | 寫得最詳細，但常漏標引用；中文分詞較耗 token，同一題 prompt 多約六成 |
| `taide-2602` | 8.2 GB | 聊天、整理書籤 | Gemma 3 TAIDE 12B，台灣用語最自然，回答較短；不支援深入思考 |
| `qwen3-embedding:0.6b` | 0.64 GB | 檢索 | 中文檢索分數高（C-MTEB 66.3），中文提問也找得到英文網頁的段落 |

聊天室選單會自動列出 Ollama 上所有裝好的聊天模型：想試新模型，`ollama pull` 之後重新整理網頁就能選，不用改程式或重啟。上面四個實測過的（`rag.py` 的 `CHAT_MODELS`）排在最前面，其他接在後面。embedding 模型不會列出；Ollama 的雲端模型（名稱結尾是 `:cloud` 或 `-cloud`）會把內容送出本機，也不列。不支援推理的模型，「深入思考」會自動停用；`qwen3:4b` 則相反，關不掉推理，沒開「深入思考」也會先想再答。新模型如果把推理過程寫進回答（看得到 `</think>`），就加進 `rag.py` 的 `ALWAYS_THINK`。

沒實測過的模型一律用 12288 的 context。太大的模型會有一部分跑在 CPU、慢很多，選了之後可以用 `ollama ps` 看是不是 `100% GPU`；要給它不同的 context 或排到前面，就加進 `CHAT_MODELS`。

實測（M2 Pro 16GB、同一題同一個來源、context 12288、embedding 模型同時常駐、不開深入思考）：

| 模型 | 讀 prompt | 生成 | 第一個字（含載入） | 記憶體 |
|---|---|---|---|---|
| `qwen3.5:9b` | 205 token/s | 19.7 token/s | 約 15 秒 | 6.6 GB，全在 GPU |
| `gemma4:12b` | 126 token/s | 13.6 token/s | 約 25 秒 | 全在 GPU |
| `granite4.1:8b` | 190 token/s | 19.4 token/s | 約 19 秒 | 7.2 GB，全在 GPU |
| `taide-2602` | 137 token/s | 13.4 token/s | 約 19 秒 | 8.1 GB，全在 GPU |

四個模型在 12288 的 context 下都能整個放進 GPU，所以都用同一個值。第一個字的時間有 5–11 秒是換模型時的載入，同一個模型連續問就沒有這段。

換 embedding 模型（`rag.py` 的 `EMBED_MODEL`）不用手動處理，下次提問時會自動重建索引。

### Mac App

```bash
sh mac/build.sh     # 打包成 ~/Applications/BookMark.app
```

只用 macOS 內建的 swiftc、sips、iconutil，不用另外安裝東西。App 打開時會自己用 `.venv` 啟動後端（已經有 `flask run` 開著就直接用），Ollama 沒開會叫它起來，關閉 App 時只停掉自己啟動的後端。外部連結交給預設瀏覽器開。後端的紀錄檔在 `~/Library/Logs/BookMark.log`。專案資料夾的路徑是打包時寫進去的，搬動資料夾或改了 `web/` 之後要重新打包（改 `web/` 要先 `pnpm build`）。

### 前端開發

```bash
cd web && pnpm dev     # http://localhost:5173，/api 轉給 5050 的 Flask
```

`web/src/components/assistant-ui/` 是從 assistant-ui registry 複製進來的元件原始碼（`pnpm dlx shadcn@latest add @assistant-ui/thread` 這類指令加的），可以直接改；介面文字已經改成中文、加上引用連結與來源標籤。

顏色、元件分層、深淺色與文案規則寫在 [`web/UI_GUIDE.md`](web/UI_GUIDE.md)，新增畫面前先看這份。色碼只寫在 `static/tokens.css`，聊天室與書籤庫共用。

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

## 書籤庫（/library）

```bash
flask --app app run --port 5050
```

打開 http://localhost:5050/library 。macOS 的 AirPlay 接收器常佔用預設的 5000 埠，所以改用 5050。

網站的功能：

- **書籤紀錄：** 每筆顯示標題、描述（知識文檔的第一段）、分類、網域和建立時間，新的在前。搜尋框會比對標題、網址、正文和知識文檔，下面可以再用分類篩選。
- **閱讀頁：** 點標題看完整的一篇：重點、知識文檔、延伸學習與標籤，上方可以打開原網頁。雲端唯讀版也看得到。
- **未成功：** 點分類右邊的「未成功 N 筆」，可以看失敗或被略過的書籤和原因，並重試或刪除。
- **新增：** 按右上角的「新增書籤」，貼上網址，或上傳瀏覽器匯出的書籤檔。網站會在背景跑 `ingest.py`，列表會自動刷新顯示進度。這個功能需要本機的 Ollama 正在執行。
- **深淺色：** 右上角切換，跟聊天室共用同一個設定。

設定環境變數 `READONLY=1` 會關掉新增功能和整個聊天室（`/` 直接轉到 `/library`，`/api` 一律 403），雲端版就是用這個設定。

## 給其他 AI 工具用（MCP）

`mcp_server.py` 把書籤庫開放成 MCP server，Claude Code、Jan、LM Studio 這些支援 MCP 的工具都能直接查你的書籤：

```bash
pip install -r requirements.txt     # 含官方 MCP Python SDK（mcp 2.x）
claude mcp add bookmark -- "$PWD/.venv/bin/python" "$PWD/mcp_server.py"
```

其他工具在它們的 MCP 設定裡填同一條指令即可：command 是 `.venv/bin/python` 的完整路徑，args 是 `mcp_server.py` 的完整路徑。走 stdio，由工具把它當子行程啟動，不開任何網路埠。

| 工具 | 做什麼 |
|---|---|
| `search_bookmarks(query, limit=10)` | 空白分隔多個關鍵字，每個都要出現；比對標題、網址、標籤、分類、知識文檔與原文，回傳網址、標題、分類、標籤 |
| `get_article(url)` | 回傳一篇的知識文檔、重點與延伸學習 |

只會讀 `kb.db` 裡整理完成（`ok`）的文章，而且用唯讀模式開檔，寫入會直接失敗；對話與記憶所在的 `chat.db` 完全不碰。

## 測試

```bash
pip install -r requirements-dev.txt
pytest
```

測試不連網、不呼叫 Ollama：網路下載、embedding 與模型回應都換成假的，資料庫用暫存檔，不會動到 `kb.db` 和 `chat.db`。前端的型別檢查是 `cd web && pnpm build`，回答版型的測試是 `pnpm test`，CI 都會跑。書籤檔用的是 `tests/fixtures/bookmarks.html`，不是你自己的 `bookmarks.html`。

### 檢索評測

pytest 只驗證程式邏輯，找得準不準要另外量。改了 `rag.py` 的 embedding 模型、`CHUNK_CHARS` 或 `retrieve()` 之後跑一次，跟下面的基準比：

```bash
python eval/rag_eval.py     # 要本機 Ollama 開著，約 10 秒
```

- `eval/sources/`：8 篇固定的技術文章正文（中英混合，含錯誤碼、指令、版本號），第一行是標題。
- `eval/golden.jsonl`：25 題標準答案，每題指定應該命中的來源，以及正確段落一定會出現的字串（`must_contain`）。分成三種題型：`keyword`（問錯誤碼、參數名）、`paraphrase`（換句話說、不用原文的詞）、`cross_lang`（中文問英文文章，或反過來）。
- 腳本用暫存資料庫建索引、逐題檢索，印出各題型的 recall@1／@3／@6 與 MRR@6，最後列出沒找到的題目和實際排前三名的段落。不進 CI，因為要真的 embedding 模型。

目前的分數（`qwen3-embedding:0.6b`、`CHUNK_CHARS 800`，8 個來源共 28 段），只列 recall@1／MRR@6：

| 題型 | 題數 | 純向量 | 混合檢索（現行） | 混合，中文切成 3 字一組 |
|---|---|---|---|---|
| cross_lang | 9 | 1.00／1.00 | 1.00／1.00 | 0.78／0.83 |
| keyword | 8 | 0.62／0.79 | **0.88／0.94** | 0.88／0.94 |
| paraphrase | 8 | 0.50／0.73 | 0.50／0.73 | 0.50／0.73 |
| 全部 | 25 | 0.72／0.85 | **0.80／0.89** | 0.72／0.83 |

混合檢索把問錯誤碼、參數名的題目從 0.62 拉到 0.88，其他題型沒有變差。中文切成 3 字一組會讓「是什麼」這類常見組合到處命中，反而把中文問英文的題目擠下去，所以中文整段當一個詞。

來源只有 28 段，取 6 段幾乎一定命中，所以 recall@6 沒有鑑別度，比較時看 recall@1 和 MRR。新增題目時，`must_contain` 要挑正確段落獨有的字串；腳本會先檢查每題的 `must_contain` 真的出現在該來源的段落裡，對不上就直接停下來。

#### 回答的引用

找到對的段落，不代表模型會標對出處。加上 `--answer` 會讓聊天模型逐題回答（8 篇來源掛在同一個對話上，編號照檔名排序），再解析回答裡的 [n]：

```bash
python eval/rag_eval.py --answer --model qwen3.5:9b                    # 25 題約 7 分鐘
python eval/rag_eval.py --answer --models qwen3.5:9b,gemma4:12b --limit 5   # 多個模型並列，先跑前 5 題
```

- **引用率**：回答裡有標任何 [n] 的比例。
- **引用正確率**：有標到題目指定的那個來源的比例。
- **平均秒數**：從送出到回答完的時間。開始前會先把模型載進記憶體，不含載入時間。

最後會列出每個模型沒標到正確來源的題目。目前 `qwen3.5:9b`（不開深入思考）25 題的引用率、引用正確率都是 1.00，平均 15.6 秒。

## 部署到 Cloud Run（唯讀）

`kb.db` 會直接包進映像檔，雲端版只能瀏覽書籤庫、不能新增，也沒有聊天室（Cloud Run 上沒有 Ollama）。`chat.db` 和 `web/` 在 `.gcloudignore`、`.dockerignore` 裡，對話不會被上傳。要更新內容，就在本機整理完再重新部署一次：

```bash
gcloud run deploy bookmark --source .
```

`kb.db` 在 `.gitignore` 裡。`.gcloudignore` 一定要保留：少了它，gcloud 會沿用 `.gitignore`，上傳的映像檔就沒有資料庫。
