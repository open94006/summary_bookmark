// 跑法：pnpm test。用真的 react-markdown 轉成 HTML 再檢查，跟聊天室走同一條路
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";
import { pathToFileURL } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import remarkGfm from "remark-gfm";

import { rehypeLayouts } from "../src/lib/layouts.ts";

// react-markdown 是 @assistant-ui/react-markdown 的相依套件，從它那裡找，不另外安裝
const require = createRequire(import.meta.resolve("@assistant-ui/react-markdown"));
const { default: Markdown } = await import(pathToFileURL(require.resolve("react-markdown")).href);

const html = (md: string) =>
  renderToStaticMarkup(createElement(Markdown, { remarkPlugins: [remarkGfm], rehypePlugins: [rehypeLayouts] }, md));
const count = (s: string, part: string) => s.split(part).length - 1;
const TITLE = '<strong data-layout="card-title">';

test("並列的「名稱：說明」變成卡片，分隔符號拿掉", () => {
  const out = html("- **Image**：範本\n- **容器：** 執行中\n- **磁碟區**（Volume）：存資料\n- **網路** - 互相連線\n\n結尾");
  assert.equal(count(out, 'data-layout="card"'), 4);
  for (const s of [`${TITLE}Image</strong>範本`, `${TITLE}容器</strong>`, `${TITLE}磁碟區（Volume）</strong>存資料`, `${TITLE}網路</strong>互相連線`])
    assert.ok(out.includes(s), `${s}\n${out}`);
});

test("項目之間有空行、帶引用連結也可以", () => {
  const out = html("- **A**：甲 [1](https://ex.com)\n\n- **B**：乙\n\n結尾");
  assert.equal(count(out, 'data-layout="card"'), 2);
  assert.ok(out.includes('href="https://ex.com"'));
});

test("一般清單、只有部分有名稱、只有一項的都不動", () => {
  for (const md of ["- 甲\n- 乙\n\n結尾", "- **A**：甲\n- 乙\n\n結尾", "- **A**：甲\n\n結尾", "- **重點**是這個\n- **另外**還有\n\n結尾"])
    assert.ok(!html(md).includes("data-layout"), md);
});

test("串流到任何一個字，卡片都不會變回清單", () => {
  const md = "- **Image**：範本\n- **Container**：執行中\n- **Volume**：存資料";
  let seen = false;
  for (let i = 1; i <= md.length; i++) {
    // 粗體還沒收尾的由 closeOpenMarkdown 補上，這裡模擬同樣的結果
    let part = md.slice(0, i).replace(/(?<!\*)\*$/, "").replace(/\*\*$/, (m, at, s) => (count(s, "**") % 2 ? "" : m));
    if (count(part, "**") % 2) part += "**";
    const cards = html(part).includes('data-layout="cards"');
    assert.ok(cards || !seen, JSON.stringify(part));
    seen ||= cards;
  }
  assert.ok(seen);
});

test("編號清單變成步驟，中斷後的編號接得上，裡面的小清單不動", () => {
  const out = html("1. 安裝\n   - **注意**：版本\n   - **路徑**：預設\n2. 啟動\n\n```\nx\n```\n\n3. 檢查");
  assert.deepEqual([...out.matchAll(/data-step="(\d+)"/g)].map((m) => m[1]), ["1", "2", "3"]);
  assert.ok(!out.includes("card"));
});

test("解答收合到下一個同級標題為止，裡面照樣排版", () => {
  const out = html("## 題目\n\n1. 問題\n\n## 解答\n\n### 第一題\n\n1. **B**，因為…\n\n## 延伸\n\n內容");
  const [, inside, after] = out.match(/<details><summary>解答<\/summary><div>([\s\S]*)<\/div><\/details>([\s\S]*)/)!;
  assert.ok(inside.includes("第一題") && inside.includes('data-layout="step"'));
  assert.ok(after.includes("延伸"));
  assert.ok(!html("## 解答方式的差異\n\n內容").includes("<details>"));
});

test("模型常寫成 > > 的兩層引言，只畫一個提示框", () => {
  assert.equal(count(html("> > 提示：注意版本"), "<blockquote>"), 1);
  assert.equal(count(html("1. 步驟\n   > > 提示"), "<blockquote>"), 1);
  assert.equal(count(html("> 前言\n>\n> > 引用"), "<blockquote>"), 2);   // 外層有自己的內容就保留
});

test("測驗選項各自一行，本來就有換行的不會多空一行", () => {
  for (const [md, n] of [
    ["1. **問題？**\n   A. 甲\n   B. `b()`\n   C. 丙\n   D. 丁", 4],
    ["問題？\n(A) 甲\n（B）乙\nC) 丙\nD、丁", 4],
    ["問題？\n**A.** 甲\n**B.** 乙", 2],
    ["問題？  \n(A) 甲  \n(B) 乙", 2],                       // 行尾兩個空格，Markdown 自己會換行
    ["一般段落\nAPI 說明\nA.B 是名稱\nA 計畫", 0],
    ["```\nx\nA. 甲\n```", 0],
  ] as const) assert.equal(count(html(md), "<br/>"), n, `${md}\n${html(md)}`);
});

test("模型寫的 HTML 仍然不會生效", () => {
  assert.ok(!html("- **A**：<img src=x onerror=alert(1)>\n- **B**：<script>alert(1)</script>\n\n結尾").match(/<(img|script)/));
});
