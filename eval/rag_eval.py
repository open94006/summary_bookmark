"""檢索評測：固定的來源快照（eval/sources）+ 標準答案（eval/golden.jsonl）→ recall@1/3/k、MRR@k。

    python eval/rag_eval.py                                     # 只評檢索（約 10 秒）
    python eval/rag_eval.py --answer --model qwen3.5:9b         # 再讓聊天模型逐題回答，評引用（一題十幾秒）
    python eval/rag_eval.py --answer --models qwen3.5:9b,gemma4:12b --limit 5

要本機 Ollama 開著（用 rag.EMBED_MODEL 做 embedding），所以不進 CI。
全程只用暫存資料庫，不碰專案根目錄的 kb.db / chat.db。

命中 = 回傳的段落來自題目的 url，且含有 must_contain 字串（不綁 chunk 編號，改切段方式也能沿用）。
來源只有 8 篇、28 段，recall@6 很容易滿分 → 一併看 recall@1、@3 和 MRR，比較改動前後才有鑑別度。

--answer:8 篇全掛在同一個對話上（編號 [1]–[8] 照檔名排序），每題走 rag.answer() 拿完整回答，
解析句中的 [n]：引用率 = 有標任何出處的比例，引用正確率 = 有標到正確來源的比例。
"""

import argparse
import json
import re
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from time import perf_counter

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import ollama  # noqa: E402

import rag  # noqa: E402

URL = "https://eval.local/{}"
THREAD = "eval"
# [1]、[1, 3]、[1，3]、[1][2] 都算
CITE_RE = re.compile(r"\[(\d+(?:\s*[,，、]\s*\d+)*)\]")


def load_sources(conn):
    """每個 .md 第一行是標題，其餘是正文 → 寫進 chat.sources 並建索引，回傳所有網址"""
    urls = []
    for f in sorted((HERE / "sources").glob("*.md")):
        title, _, body = f.read_text(encoding="utf-8").partition("\n")
        url = URL.format(f.stem)
        conn.execute("INSERT INTO chat.sources (url, title, body, status, updated_at) VALUES (?, ?, ?, 'ok', ?)",
                     (url, title.strip(), body.strip(), rag.now()))
        conn.execute("INSERT INTO chat.thread_sources (thread_id, url) VALUES (?, ?)", (THREAD, url))
        rag.index(conn, url)
        urls.append(url)
    return urls


def check_golden(conn, golden):
    """標準答案本身要對得上段落，不然分數是假的"""
    bad = [g["q"] for g in golden
           if not conn.execute("SELECT 1 FROM chat.chunks WHERE url = ? AND instr(text, ?) > 0",
                               (g["url"], g["must_contain"])).fetchone()]
    if bad:
        sys.exit("golden.jsonl 的 must_contain 在來源段落裡找不到：\n  " + "\n  ".join(bad))


def rank_of(hits, g):
    return next((i for i, h in enumerate(hits, 1) if h["url"] == g["url"] and g["must_contain"] in h["text"]), None)


def eval_retrieval(conn, urls, golden):
    k = rag.TOP_K
    by_type, fails = defaultdict(list), []
    for g in golden:
        hits = rag.retrieve(conn, urls, g["q"], k)
        r = rank_of(hits, g)
        by_type[g["type"]].append(r)
        if r is None:
            fails.append((g, hits[:3]))

    cuts = sorted({1, 3, k})

    def row(name, ranks):
        recalls = "".join(f"{sum(r is not None and r <= c for r in ranks) / len(ranks):>10.2f}" for c in cuts)
        mrr = sum(1 / r for r in ranks if r) / len(ranks)
        return f"{name:<12}{len(ranks):>4}{recalls}{mrr:>9.2f}"

    n_chunks = conn.execute("SELECT count(*) FROM chat.chunks").fetchone()[0]
    print(f"embedding {rag.EMBED_MODEL} · CHUNK_CHARS {rag.CHUNK_CHARS} · {len(urls)} 個來源 {n_chunks} 段 · {len(golden)} 題\n")
    print(f"{'題型':<10}{'題數':>4}" + "".join(f"{f'recall@{c}':>10}" for c in cuts) + f"{f'MRR@{k}':>9}")
    for t, ranks in sorted(by_type.items()):
        print(row(t, ranks))
    print(row("全部", [r for ranks in by_type.values() for r in ranks]))

    if fails:
        print(f"\n沒找到的 {len(fails)} 題：")
        for g, top in fails:
            print(f"- [{g['type']}] {g['q']}\n  應該是 {g['url']}（含「{g['must_contain']}」）")
            for h in top:
                print(f"  {h['url']} #{h['idx']}：{h['text'][:40].replace(chr(10), ' ')}…")


def cited(text):
    return {int(n) for group in CITE_RE.findall(text) for n in re.split(r"\s*[,，、]\s*", group)}


def eval_answers(conn, golden, model):
    """回傳 (引用率, 引用正確率, 平均秒數, 引用錯的題目)"""
    number = {s["url"]: s["n"] for s in rag.thread_sources(conn, THREAD)}
    # 先把模型載進記憶體（options 要跟 answer() 一樣，不然 Ollama 會再重載一次），第一題的秒數才不會含載入時間
    ollama.generate(model=model, prompt="", options={**rag.OPTIONS, "num_ctx": rag.CHAT_MODELS.get(model, rag.NUM_CTX)})
    any_cite, right, secs, wrong = 0, 0, [], []
    for i, g in enumerate(golden, 1):
        print(f"\r  {model}：{i}/{len(golden)}", end="", file=sys.stderr, flush=True)
        t = perf_counter()
        text = next(ev["text"] for ev in rag.answer(conn, THREAD, [{"role": "user", "text": g["q"]}], model)
                    if ev["type"] == "done")
        secs.append(perf_counter() - t)
        ns = cited(text)
        any_cite += bool(ns)
        if number[g["url"]] in ns:
            right += 1
        else:
            wrong.append((g, number[g["url"]], sorted(ns)))
    print(file=sys.stderr)
    return any_cite / len(golden), right / len(golden), sum(secs) / len(secs), wrong


def main():
    ap = argparse.ArgumentParser(description="BookMark 聊天室的檢索與引用評測")
    ap.add_argument("--answer", action="store_true", help="讓聊天模型逐題回答，評引用率與引用正確率")
    ap.add_argument("--model", help=f"--answer 用的聊天模型，預設 {rag.CHAT_MODEL}")
    ap.add_argument("--models", help="一次比較多個聊天模型，逗號分隔")
    ap.add_argument("--limit", type=int, help="只跑前 N 題（試跑用）")
    args = ap.parse_args()
    models = (args.models.split(",") if args.models else [args.model or rag.CHAT_MODEL])

    golden = [json.loads(line) for line in (HERE / "golden.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    golden = golden[:args.limit] if args.limit else golden
    with tempfile.TemporaryDirectory() as tmp:
        conn = rag.connect(Path(tmp) / "kb.db", Path(tmp) / "chat.db")
        urls = load_sources(conn)
        check_golden(conn, golden)
        eval_retrieval(conn, urls, golden)
        if args.answer:
            results = [(m, *eval_answers(conn, golden, m.strip())) for m in models]
        conn.close()
    if not args.answer:
        return

    print(f"\n回答評測（{len(golden)} 題，不開深入思考）\n")
    print(f"{'模型':<20}{'引用率':>6}{'引用正確率':>8}{'平均秒數':>8}")
    for m, rate, acc, avg, _ in results:
        print(f"{m:<22}{rate:>6.2f}{acc:>10.2f}{avg:>10.1f}")
    for m, *_, wrong in results:
        if wrong:
            print(f"\n{m} 沒標到正確來源的 {len(wrong)} 題：")
            for g, want, got in wrong:
                print(f"- {g['q']}  應標 [{want}]，實際 {got or '沒標'}")


if __name__ == "__main__":
    main()
