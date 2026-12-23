// 右側「資料來源」面板：這個對話只根據這裡列的網址回答（NotebookLM 式）
import { useAui, useAuiState } from "@assistant-ui/react";
import { BookmarkIcon, Loader2Icon, PlusIcon, XIcon } from "lucide-react";
import { useEffect, useState, type FormEvent, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/chat";

type Source = { n: number; url: string; title: string; status: string; reason: string; chars: number };
type Bookmark = { url: string; title: string; domain: string; category: string };

const host = (url: string) => {
  try {
    return new URL(url).hostname;
  } catch {
    return url;
  }
};

// action:標題列右邊的按鈕（手機抽屜的關閉鈕）
export function SourcesPanel({ action }: { action?: ReactNode }) {
  const aui = useAui();
  const remoteId = useAuiState((s) => s.threadListItem.remoteId);
  const isRunning = useAuiState((s) => s.thread.isRunning);
  // 最後一則訊息的 part 數：後端送出 sources 事件時會變 → 回答途中就能看到剛加進來的網址
  const parts = useAuiState((s) => s.thread.messages.at(-1)?.content.length ?? 0);
  const [sources, setSources] = useState<Source[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [picking, setPicking] = useState(false);

  // 換對話、回答拿到來源、回答結束時重抓：訊息裡貼的網址是後端在回答途中加成來源的
  useEffect(() => {
    if (!remoteId) return setSources([]);
    let live = true;
    api<Source[]>(`/api/threads/${remoteId}/sources`)
      .then((s) => live && setSources(s))
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [remoteId, isRunning, parts]);

  const add = async (text: string) => {
    setBusy(true);
    setError("");
    try {
      // 新對話還沒存到後端：先建起來，才有地方掛來源
      const { remoteId } = await aui.threadListItem.initialize();
      setSources(await api(`/api/threads/${remoteId}/sources`, { method: "POST", body: JSON.stringify({ url: text }) }));
      setInput("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const remove = async (url: string) => {
    if (remoteId)
      setSources(await api(`/api/threads/${remoteId}/sources?url=${encodeURIComponent(url)}`, { method: "DELETE" }));
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (input.trim()) add(input);
  };

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-start gap-2 border-b px-4 py-3">
        <div className="min-w-0 flex-1">
          <h2 className="text-sm font-semibold">資料來源</h2>
          <p className="text-muted-foreground text-xs">這個對話只根據這些網頁回答，回答裡的 [1] 對應下面的編號。</p>
        </div>
        {action}
      </div>

      <form onSubmit={submit} className="flex gap-2 px-3 pt-3">
        <Input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="貼上網址，可以一次貼好幾個"
          aria-label="新增來源網址"
          disabled={busy}
          className="h-8 text-sm"
        />
        <Button type="submit" size="icon" className="size-8 shrink-0" disabled={busy} aria-label="加入來源">
          {busy ? <Loader2Icon className="animate-spin" /> : <PlusIcon />}
        </Button>
      </form>
      {busy && <p className="text-muted-foreground px-4 pt-2 text-xs">正在讀取網頁…</p>}
      {error && <p className="text-destructive px-4 pt-2 text-xs">{error}</p>}

      <ol className="flex-1 overflow-y-auto px-2 py-3">
        {sources.length === 0 && (
          <li className="text-muted-foreground px-2 text-sm leading-relaxed">
            還沒有來源。貼上網址、從下方的書籤庫挑，或直接在對話裡貼網址都可以。
          </li>
        )}
        {sources.map((s) => (
          <li key={s.url} className="group hover:bg-muted flex items-start gap-2 rounded-md px-2 py-1.5">
            <span className="text-muted-foreground w-6 shrink-0 pt-0.5 font-mono text-xs">[{s.n}]</span>
            <div className="min-w-0 flex-1">
              <a href={s.url} target="_blank" rel="noreferrer" className="block truncate text-sm hover:underline">
                {s.title || s.url}
              </a>
              <p className={s.status === "ok" ? "text-muted-foreground truncate text-xs" : "text-destructive truncate text-xs"}>
                {s.status === "ok" ? `${host(s.url)} · ${s.chars.toLocaleString()} 字` : `無法使用：${s.reason}`}
              </p>
            </div>
            <button
              type="button"
              onClick={() => remove(s.url)}
              aria-label={`移除來源 ${s.title || s.url}`}
              className="text-muted-foreground hover:text-foreground rounded p-0.5 opacity-0 group-hover:opacity-100 focus-visible:opacity-100 pointer-coarse:opacity-100"
            >
              <XIcon className="size-4" />
            </button>
          </li>
        ))}
      </ol>

      <div className="border-t p-2">
        <Button variant="ghost" className="w-full justify-start gap-2" onClick={() => setPicking((p) => !p)}>
          <BookmarkIcon className="size-4" />
          從書籤庫加入
        </Button>
        {picking && <LibraryPicker exclude={new Set(sources.map((s) => s.url))} onPick={add} disabled={busy} />}
      </div>
    </div>
  );
}

function LibraryPicker({ exclude, onPick, disabled }: { exclude: Set<string>; onPick: (url: string) => void; disabled: boolean }) {
  const [q, setQ] = useState("");
  const [items, setItems] = useState<Bookmark[]>([]);

  useEffect(() => {
    // 打字停 200ms 再查，不要每個字都打一次 API
    const t = setTimeout(
      () => api<Bookmark[]>(`/api/library?q=${encodeURIComponent(q)}`).then(setItems).catch(() => setItems([])),
      200,
    );
    return () => clearTimeout(t);
  }, [q]);

  const shown = items.filter((b) => !exclude.has(b.url));
  return (
    <div className="flex max-h-72 flex-col gap-1 pt-1">
      <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="搜尋書籤" aria-label="搜尋書籤" className="h-8 text-sm" />
      <ul className="overflow-y-auto">
        {shown.length === 0 && <li className="text-muted-foreground px-2 py-1 text-xs">沒有可加入的書籤</li>}
        {shown.map((b) => (
          <li key={b.url}>
            <button
              type="button"
              disabled={disabled}
              onClick={() => onPick(b.url)}
              className="hover:bg-muted w-full rounded-md px-2 py-1.5 text-start disabled:opacity-50"
            >
              <span className="block truncate text-sm">{b.title}</span>
              <span className="text-muted-foreground block truncate text-xs">
                {[b.category, b.domain].filter(Boolean).join(" · ")}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
