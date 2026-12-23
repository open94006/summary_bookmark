# UI Guide

這份文件是聊天室（`web/`）與書籤庫（`templates/`）共用的設計規則。目標有兩個：畫面不要看起來像瀏覽器原生控制項拼出來的，以及之後加功能時照著既有元件組合就好，不用每次重新決定顏色、尺寸和互動。

## 設計原則

**內容優先，版面安靜。** 這是研究工具，使用者大部分時間在讀回答和來源。外觀是「螢光筆」：冷白紙、墨藍字，黃色只塗在需要被找到的地方——選中的項目、開啟中的開關、引用編號與被引用的句子。

**一份 token，兩個前端。** 色碼、字型、圓角只寫在 [`static/tokens.css`](../static/tokens.css)。聊天室透過 Tailwind 語意色使用，書籤庫直接用 `var(--bm-*)`。兩邊永遠同色、同時支援深淺色。

**不用原生控制項的預設外觀。** 下拉選單用 `Select`、開關用 `Toggle`、彈出視窗用 `Dialog`，不要直接寫 `<select>`、`<input type="checkbox">` 或 `window.confirm`。書籤庫是純 HTML，原生控制項沒辦法避免時，至少要套上 token 的邊框、圓角和底色。

**先找現成元件，再寫新的。** 新畫面先從 `components/ui/` 組合；真的沒有才用 shadcn CLI 加，最後才自己寫。

## 檔案結構

| 位置 | 內容 | 怎麼改 |
|---|---|---|
| `static/tokens.css` | 色碼、字型、圓角，含深色版本 | 唯一可以寫色碼的地方 |
| `web/src/index.css` | 把 tokens 對到 shadcn 語意色與 Tailwind theme | 加新 token 時在這裡對應 |
| `web/src/components/ui/` | 基礎元件（shadcn，base-nova 風格，底層是 Base UI） | 用 CLI 加；可以改，但改的是全站 |
| `web/src/components/assistant-ui/elements/` | 從 assistant-ui registry 複製的聊天元件 | 可以直接改，文案已中文化 |
| `web/src/components/*.tsx` | 應用層元件：`SourcesPanel`、`ComposerTools`、`MemoryDialog`、`ThemeToggle` | 一個檔案一個功能區塊 |
| `web/src/App.tsx` | 只放版面：三欄、抽屜、標題列 | 不放功能邏輯 |
| `templates/` | 書籤庫（Jinja，沒有 Tailwind） | 只用 `var(--bm-*)` 與 `base.html` 的 `.btn`、`.chip` |

## 色彩

所有顏色都有淺色、深色兩組值，名稱相同。寫元件時用右邊兩欄的名稱，不要用色碼，也不要用 Tailwind 的調色盤顏色（`bg-gray-100`、`text-red-500`）。

| token（tokens.css） | Tailwind 類別 | 用途 |
|---|---|---|
| `--bm-paper` | `bg-background` | 頁面底色 |
| `--bm-surface` | `bg-card`、`bg-popover` | 浮起來的面：輸入框、對話框、下拉選單 |
| `--bm-ink` | `text-foreground`、`bg-primary` | 主要文字、主要按鈕 |
| `--bm-muted` | `text-muted-foreground` | 次要文字、說明、時間 |
| `--bm-line` | `border-border` | 邊框、分隔線 |
| `--bm-wash` | `bg-muted`、`bg-accent` | hover、選取、程式碼底 |
| `--bm-accent` | `bg-brand` | 螢光黃，只當底色：選中的項目、開啟中的開關、引用編號、標亮的句子 |
| `--bm-on-accent` | `text-on-brand`、`border-on-brand` | 放在螢光黃上的文字與外框 |
| `--bm-accent-ink` | `text-brand-ink`、`ring-ring` | 原子筆藍：連結、焦點框、進度條 |
| `--bm-danger` | `text-destructive` | 錯誤、刪除 |

有一條容易踩到的規則：**黃色只當底色，上面一定放 `on-brand` 的字**。它在淺色底上只有 1.2:1，拿來寫字、畫線、當焦點框都看不見；這些一律用 `brand-ink` 的藍色。會切換狀態的東西塗黃時，外框也要加 `on-brand`，淺色底上才看得出邊界。tokens.css 開頭記了每組顏色的實際對比值；新增顏色時要補上，文字至少 4.5:1，圖示與邊框至少 3:1。

注意 shadcn 的 `accent` 指的是「hover 淡底」，不是品牌色。品牌色在 Tailwind 裡叫 `brand`。

## 深淺色模式

`<html>` 上有沒有 `dark` class 決定深淺色。頁面 `<head>` 最前面有一行 script：使用者選過就用 `localStorage.theme`，沒選過就跟系統設定。聊天室與書籤庫用同一個 key，在一邊切換，另一邊也會跟著變。

元件裡**不要寫 `dark:` 開頭的顏色**。顏色都來自 token，token 在 `:root.dark` 換值，元件自然跟著變。`dark:` 只留給 shadcn 元件內建的少數細節。要新增顏色時，在 tokens.css 的 `:root` 和 `:root.dark` 各加一行，再到 `index.css` 對應成 Tailwind 名稱。

## 字型與字級

字型只有一組：拉丁字母用 Geist，中文用系統的蘋方、思源黑體或微軟正黑體。程式碼用系統等寬字。

| 類別 | 大小 | 用在 |
|---|---|---|
| `text-xs` | 12px | 膠囊按鈕、時間、來源網域這類 metadata |
| `text-sm` | 14px | 介面文字：側欄、面板、對話框內文 |
| `text-base` | 16px | 對話內容、輸入框（手機上小於 16px 會被 iOS 自動放大） |
| `font-semibold` | — | 區塊標題，例如「資料來源」「記憶」 |

不另外用更大的標題字級；層次靠粗細、顏色（`text-muted-foreground`）與留白拉開。唯一的例外是介紹頁（`templates/about.html`）：它是給人看的，不是工具介面，所以提問與段落標題用大字。

## 間距、圓角、陰影

間距用 Tailwind 的 4px 級距：元件內部 `gap-1`～`gap-2`，區塊之間 `p-3`～`p-4`。圓角從 `--bm-radius` 衍生：一般元件 `rounded-lg`，膠囊按鈕 `rounded-full`。陰影只給真的浮在上面的東西，例如抽屜（`shadow-xl`）、下拉選單、對話框；平面上的區塊用邊框分隔，不加陰影。

## 元件怎麼選

| 需求 | 用這個 | 寫法 |
|---|---|---|
| 主要動作（送出、加入） | `Button` | 預設 variant，一個區塊最多一個 |
| 次要動作 | `Button variant="outline"` | |
| 工具、圖示按鈕 | `Button variant="ghost" size="icon-sm"` | **一定要有 `aria-label`** |
| 換頁的圖示連結 | `<a>` 加上 `buttonVariants({ variant: "ghost", size: "icon-sm" })`；書籤庫用 `.btn.icon` | `aria-label` 與 `title` 寫目的地，例如「前往書籤庫」；圖示加 `aria-hidden` |
| 一排小設定（輸入框工具列） | `chip` + `size="sm"` 的 Button、Toggle、SelectTrigger | 見下方「輸入框工具列」 |
| 從清單選一個 | `Select` | 不用 `<select>` |
| 開或關 | `Toggle` | `pressed` 與 `onPressedChange`，`aria-pressed` 會自動帶上 |
| 需要使用者專心處理的設定 | `Dialog` | 標題用 `DialogTitle`，說明用 `DialogDescription` |
| 單行與多行輸入 | `Input`、`Textarea` | |
| 窄螢幕的側欄 | `App.tsx` 的 `panel()` 抽屜 | 開著時主畫面 `inert`，Esc 關閉，焦點進出 |

### 輸入框工具列

[`ComposerTools.tsx`](src/components/ComposerTools.tsx) 是「一排小設定」的範本。每個按鈕都套 [`ui/chip.ts`](src/components/ui/chip.ts) 的 `chip` class（高 28px、膠囊形、12px 字、平常是次要色），再搭配元件自己的 `size="sm"`。開啟中的狀態塗黃：`aria-pressed:border-on-brand aria-pressed:bg-brand aria-pressed:text-on-brand`。書籤庫、閱讀頁與介紹頁的同類按鈕用 `base.html` 的 `.chip`。要加第四個設定時，照這個模式新增一個元件、放進 `ComposerTools` 就好。

## 新增元件

shadcn 已經有的元件用 CLI 加，會照 `components.json` 的 base-nova 風格產生在 `components/ui/`：

```bash
cd web && pnpm dlx shadcn@latest add popover
```

應用層元件（`components/*.tsx`）的規則：

- 一個檔案一個功能區塊，檔頭用一兩行註解說明它負責什麼。
- 外觀只用 `components/ui/` 的元件與語意色；要合併 class 用 `cn()`。
- 跟後端溝通用 `lib/chat.ts` 的 `api()`，錯誤訊息用 `api()` 丟出的中文訊息顯示給使用者。
- 版面（放在哪一欄、抽屜）交給 `App.tsx`，元件本身不要假設自己有多寬。需要放在別人的標題列或角落時，用 `action` 這類 `ReactNode` prop 把按鈕傳進來，像 `SourcesPanel` 的關閉鈕那樣。

## 串流輸出

回答是一個字一個字串進來的，要避免畫面閃爍和跳動，記住兩條規則：

- **送出去的字不能再改。** assistant-ui 的打字動畫一發現新文字不是舊文字的延續，就會整段清空重打。後端只在標點、空白處切開送出（`rag.py` 的 `SAFE_CUT`），最後的 `done` 必須跟串流內容一字不差。
- **還沒收尾的 Markdown 先補齊再畫。** `markdown-text.tsx` 的 `closeOpenMarkdown` 會補上粗體、行內程式碼、``` 區塊的結尾，也會先藏起半截的引用編號，以及還沒出現分隔列的表格。要支援新語法時，在這裡補規則。

## 回答的版型

模型只寫一般 Markdown，由 [`lib/layouts.ts`](src/lib/layouts.ts) 改結構、`markdown-text.tsx` 給外觀。不要請模型輸出 HTML 或 JSON 卡片：本機小模型常寫錯格式，外部網頁的內容也可能誘導它寫出惡意 HTML。

| Markdown 寫法 | 畫面 |
|---|---|
| 兩項以上，每項都是「`- **名稱**：說明`」 | 卡片，窄畫面變單欄 |
| 編號清單 | 有連接線的步驟 |
| `>` 引言 | 黃底提示框 |
| `## 解答`（或「答案」） | 收合，點了才展開 |
| 行首的 `A.`、`(A)`、`A)` | 每個選項各自一行 |

只處理最外層的清單，項目裡的小清單維持原樣。要加新版型時，記得考慮「最後一項還沒打完」的畫面，並在 `tests/layouts.test.ts` 補測試。

## 響應式

只有一個斷點：`lg`（1024px）。以上是三欄並排，以下左右兩欄收成抽屜，用標題列的「☰」和「來源」打開。全頁高度用 `h-dvh`，手機瀏覽器的網址列伸縮時，輸入框才不會被擋住。

觸控螢幕沒有 hover。只在 hover 時才出現的按鈕（刪除、更多選項），要加上 `pointer-coarse:opacity-100` 讓它在觸控時一直顯示。

## 無障礙檢查清單

- 文字對比至少 4.5:1，圖示與邊框至少 3:1（只用 token 就自動符合）。
- 焦點框不能拿掉：全站用藍色的 `ring`，自訂元件要保留 `focus-visible` 樣式。
- 只有圖示的按鈕要有 `aria-label`；開關用 `Toggle`，`aria-pressed` 才會正確。
- 會蓋住畫面的東西（抽屜、對話框）要能用 Esc 關閉，開啟時焦點移進去，關閉後回到原本的按鈕。
- 動畫維持在 200ms 左右，只用位移與透明度。

## 文案

- 台灣繁體中文與台灣用語，技術名詞保留英文。
- 中文句子一律用全形標點：，。：？！（）「」；省略號用「…」。
- 中文與英文、數字之間空一格：「12,316 字」「qwen3.5:9b 模型」。
- 按鈕用動詞開頭，兩到四個字：「加入」「重試」「新對話」。
- 錯誤訊息講原因和下一步：「連不上 Ollama，請先啟動 Ollama 再試一次」，不要只寫「發生錯誤」。

## 改完要檢查

```bash
cd web && pnpm build && pnpm test
```

建置通過之後，在瀏覽器確認三種情況：桌機寬度、手機寬度（375px），以及深色模式。書籤庫（`/library`）與閱讀頁（`/library/<id>`）的改動也要在兩種模式下看過。
