// 把回答裡的 Markdown 結構排成版型：並列清單 → 卡片、編號清單 → 步驟、「解答」→ 收合、測驗選項 → 各自一行。
// 這裡只改結構並標上 data-layout，外觀在 markdown-text.tsx。引言（提示框）不用改結構，也在那裡。
// 模型照寫一般 Markdown，不必學新格式：本機小模型寫 JSON 或 HTML 常出錯，網頁內容也可能誘導它寫出惡意 HTML

type Node = { type: string; tagName?: string; value?: string; properties?: Record<string, unknown>; children?: Node[] };

const isTag = (n: Node | undefined, ...tags: string[]) => n?.type === "element" && tags.includes(n.tagName!);
const isBlank = (n: Node) => n.type === "text" && !n.value!.trim();
const textOf = (n: Node): string => n.value ?? (n.children ?? []).map(textOf).join("");
const itemsOf = (list: Node) => list.children!.filter((n) => isTag(n, "li"));

// 粗體後面的分隔：「：」「 - 」，中間可以夾一段括號，例如 **映像檔**（Image）：
const SEP = /^\s*([（(][^）)]{1,40}[）)])?\s*(?:[：:]|[-–—]+\s)\s*/;

/** 清單項目開頭是「**名稱**：說明」就回傳要怎麼拆，不是就回傳 null */
function titled(li: Node) {
  const first = li.children!.find((n) => !isBlank(n));
  const box = isTag(first, "p") ? first! : li;   // 項目之間有空行時，內容會多包一層 <p>
  const kids = box.children!.filter((n, i) => i > 0 || !isBlank(n));
  const [strong, next] = kids;
  if (!isTag(strong, "strong")) return null;
  const last = strong.children!.at(-1);
  const inner = last?.type === "text" && /[：:]\s*$/.test(last.value!);   // **名稱：**說明
  const sep = next?.type === "text" ? SEP.exec(next.value!) : null;
  return { box, kids, strong, next, last, inner, sep, ok: inner || !!sep, bare: kids.length === 1 };
}

function toCards(ul: Node, isTail: boolean) {
  const items = itemsOf(ul);
  const parsed = items.map(titled);
  // 串流中，畫面最後的清單有一項正在打字、還看不出格式：先不看它，否則每冒出一項就會在清單和卡片之間跳一次
  // ponytail: 回答剛好以清單結尾時也會放寬（只有一項也算），要更嚴格再傳入訊息是否已完成
  const known = parsed.filter((p, i) => !(isTail && i === items.length - 1 && !p?.ok));
  const typing = isTail && items.length === 1 && parsed[0]?.bare;
  if (!typing && (known.length < (isTail ? 1 : 2) || !known.every((p) => p?.ok))) return;

  ul.properties = { ...ul.properties, dataLayout: "cards", role: "list" };
  items.forEach((li, i) => {
    li.properties = { ...li.properties, dataLayout: "card" };
    const p = parsed[i];
    if (!p) return;
    p.strong.properties = { ...p.strong.properties, dataLayout: "card-title" };
    if (p.inner) p.last!.value = p.last!.value!.replace(/[：:]\s*$/, "");
    else if (p.sep) {
      if (p.sep[1]) p.strong.children!.push({ type: "text", value: p.sep[1] });
      p.next!.value = p.next!.value!.slice(p.sep[0].length);
    }
    p.box.children = p.kids;
  });
}

function toSteps(ol: Node) {
  const start = Number(ol.properties?.start ?? 1);   // 中間插了程式碼區塊時，後半段會從 2、3 開始
  ol.properties = { ...ol.properties, dataLayout: "steps", role: "list" };
  itemsOf(ol).forEach((li, i) => {
    li.properties = { ...li.properties, dataLayout: "step", dataStep: String(start + i) };
  });
}

/** 「> > 提示」這種外層沒有自己內容的引言，合併成一層，不然會變成框中框 */
function flattenQuotes(n: Node) {
  for (;;) {
    const kids = (n.children ?? []).filter((c) => !isBlank(c));
    if (!isTag(n, "blockquote") || kids.length !== 1 || !isTag(kids[0], "blockquote")) break;
    n.children = kids[0].children;
  }
  n.children?.forEach(flattenQuotes);
}

// 選項開頭：A. 、(A) 、A) 、A、。句點後面要有空白，才不會把 A.B 這種名稱當成選項
const OPTION = String.raw`(?:[(（][A-H][)）]|[A-H](?:[)）、]|[.．](?:\s|$)))`;
const OPTION_START = new RegExp(`^${OPTION}`);
const OPTION_LINE = new RegExp(String.raw`\n[ \t]*(?=${OPTION})`);

/** 測驗選項各自一行。模型有換行，但 Markdown 把單一換行當空白，A 到 D 會接成一段
 *  ponytail: 只認行首的選項，模型真的寫在同一行就不拆，免得誤拆一般句子 */
function breakOptions(n: Node) {
  if (!n.children || isTag(n, "pre", "code")) return;
  n.children = n.children.flatMap((c, i, all) => {
    if (c.type !== "text") return breakOptions(c), [c];
    const parts = c.value!.split(OPTION_LINE);
    // **A.** 這種粗體選項：換行在這段文字的結尾，選項在下一個節點
    if (/\n[ \t]*$/.test(parts.at(-1)!) && isTag(all[i + 1], "strong", "em") && OPTION_START.test(textOf(all[i + 1]))) parts.push("");
    const hasBreak = isTag(all[i - 1], "br") && !parts[0].trim();   // 前面已經有 <br> 就不再加
    return parts.flatMap((value, k) => [
      ...(k > (hasBreak ? 1 : 0) ? [{ type: "element", tagName: "br", properties: {}, children: [] }] : []),
      { type: "text", value },
    ]);
  });
}

const level = (n: Node) => (n.type === "element" && /^h[1-6]$/.test(n.tagName!) ? Number(n.tagName![1]) : 0);
const ANSWER = /^(參考)?(解答|答案)(與(解析|解釋|說明))?[：:]?$/;   // /quiz 的提示詞要求用「## 解答」

/** 「解答」標題到下一個同級標題之間收進 <details>，點了才看得到 */
function foldAnswers(nodes: Node[]) {
  const out: Node[] = [];
  for (let i = 0; i < nodes.length; ) {
    const h = level(nodes[i]);
    if (!h || !ANSWER.test(textOf(nodes[i]).trim())) {
      out.push(nodes[i++]);
      continue;
    }
    let end = i + 1;
    while (end < nodes.length && !(level(nodes[end]) && level(nodes[end]) <= h)) end++;
    out.push({
      type: "element", tagName: "details", properties: {}, children: [
        { type: "element", tagName: "summary", properties: {}, children: nodes[i].children },
        { type: "element", tagName: "div", properties: {}, children: nodes.slice(i + 1, end) },
      ],
    });
    i = end;
  }
  return out;
}

/** rehype 外掛。只處理最外層的清單：項目裡的小清單（測驗選項、補充說明）維持原樣 */
export function rehypeLayouts() {
  return (tree: { children: unknown[] }) => {
    const nodes = tree.children as Node[];
    const tail = nodes.findLast((n) => !isBlank(n));
    nodes.forEach(flattenQuotes);
    nodes.forEach(breakOptions);
    for (const n of nodes) {
      if (isTag(n, "ul")) toCards(n, n === tail);
      if (isTag(n, "ol")) toSteps(n);
    }
    tree.children = foldAnswers(nodes);
  };
}
