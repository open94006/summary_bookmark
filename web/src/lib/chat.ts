// assistant-ui ↔ Flask(/api)的接線：對話清單、訊息存取、串流回答。後端事件格式見 rag.answer
import {
  useAui,
  useLocalRuntime,
  useRemoteThreadListRuntime,
  type ChatModelAdapter,
  type RemoteThreadListAdapter,
  type SourceMessagePart,
  type ThreadHistoryAdapter,
  type ThreadMessage,
} from "@assistant-ui/react";
import { createAssistantStream } from "assistant-stream";
import { useMemo } from "react";

export const MODEL_KEY = "chat-model";
export const THINK_KEY = "chat-think";
// 跟後端 rag.URL_RE 同一套：只收 ASCII，中文或全形標點一出現網址就結束
export const URL_RE = /https?:\/\/[\w\-.~:/?#[\]@!$&'()*+,;=%]+/g;

export async function api<T = void>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, { ...init, headers: { "content-type": "application/json" } });
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    throw new Error(body?.error ?? `${init?.method ?? "GET"} ${path}:${res.status}`);
  }
  return res.status === 204 ? (undefined as T) : res.json();
}

const textOf = (m: ThreadMessage) =>
  m.content.map((p) => (p.type === "text" ? p.text : "")).join("");

type ThreadRow = { id: string; title: string; status: "regular" | "archived"; updated_at: string };

const meta = (t: ThreadRow) => ({
  remoteId: t.id,
  title: t.title || undefined,
  status: t.status,
  lastMessageAt: new Date(t.updated_at),
});

const patch = (id: string, body: object) =>
  api(`/api/threads/${id}`, { method: "PATCH", body: JSON.stringify(body) });

type Item = { parentId: string | null; message: ThreadMessage };

// 每個對話各自的訊息存取；initialize() 會在第一則訊息時才把對話建到後端，可以重複呼叫
function useHistory() {
  const aui = useAui();
  const history = useMemo<ThreadHistoryAdapter>(() => {
    const save = async (item: Item) => {
      const { remoteId } = await aui.threadListItem.initialize();
      await api(`/api/threads/${remoteId}/messages`, { method: "POST", body: JSON.stringify(item) });
    };
    return {
      async load() {
        const { remoteId } = aui.threadListItem.getState();
        if (!remoteId) return { messages: [] };
        const rows = await api<Item[]>(`/api/threads/${remoteId}/messages`);
        // JSON 沒有 Date,createdAt 讀回來是字串
        return {
          messages: rows.map((r) => ({ ...r, message: { ...r.message, createdAt: new Date(r.message.createdAt) } })),
        };
      },
      append: save,
      update: save,
    };
  }, [aui]);
  return useMemo(() => ({ history }), [history]);
}

const threadListAdapter: RemoteThreadListAdapter = {
  list: async () => ({ threads: (await api<ThreadRow[]>("/api/threads")).map(meta) }),
  initialize: async () => ({
    remoteId: (await api<{ id: string }>("/api/threads", { method: "POST", body: "{}" })).id,
  }),
  fetch: async (id) => meta(await api<ThreadRow>(`/api/threads/${id}`)),
  rename: (id, title) => patch(id, { title }),
  archive: (id) => patch(id, { status: "archived" }),
  unarchive: (id) => patch(id, { status: "regular" }),
  delete: (id) => api(`/api/threads/${id}`, { method: "DELETE" }),
  // ponytail: 標題取第一個問題的開頭（只貼網址就用網域），不另外叫模型取名，省一次推論
  async generateTitle(id, messages) {
    const first = messages.find((m) => m.role === "user");
    const text = (first ? textOf(first) : "").replace(/^\/[a-z0-9_-]+\s*/, "");   // 「/eli15 」這類指令不放進標題
    const title = Array.from(
      text.replace(URL_RE, "").trim() || text.match(URL_RE)?.[0].replace(/^https?:\/\//, "") || "新對話",
    ).slice(0, 24).join("");
    await patch(id, { title });
    return createAssistantStream((c) => c.appendText(title));
  },
  unstable_useAdapters: useHistory,
};

type Event =
  | { type: "status"; text: string }
  | { type: "text"; delta: string }
  | { type: "reasoning"; delta: string }
  | { type: "done"; text: string }
  | { type: "error"; message: string }
  | { type: "sources"; sources: { n: number; url: string; title: string }[] };

async function* ndjson(body: ReadableStream<Uint8Array>): AsyncGenerator<Event> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });   // stream: 中文字被切在兩個封包之間也不會變亂碼
    const lines = buf.split("\n");
    buf = lines.pop() ?? "";
    for (const line of lines) if (line.trim()) yield JSON.parse(line);
  }
  if (buf.trim()) yield JSON.parse(buf);
}

function useThreadRuntime() {
  const aui = useAui();
  const adapter = useMemo<ChatModelAdapter>(
    () => ({
      async *run({ messages, abortSignal }) {
        const { remoteId } = await aui.threadListItem.initialize();
        const res = await fetch(`/api/threads/${remoteId}/chat`, {
          method: "POST",
          headers: { "content-type": "application/json" },
          signal: abortSignal,
          body: JSON.stringify({
            model: localStorage.getItem(MODEL_KEY) || undefined,
            think: localStorage.getItem(THINK_KEY) === "1",
            messages: messages.map((m) => ({ role: m.role, text: textOf(m) })),
          }),
        });
        if (!res.ok || !res.body) throw new Error(`聊天服務錯誤（HTTP ${res.status}）`);

        // 每次 yield 都是「整則訊息目前的樣子」：推理（可收合）+ 正文 + 引用到的來源
        let text = "", reasoning = "", status = "", done = false;
        let sources: SourceMessagePart[] = [];
        for await (const ev of ndjson(res.body)) {
          if (ev.type === "error") throw new Error(ev.message);
          if (ev.type === "status") status = ev.text;
          if (ev.type === "text") text += ev.delta;
          if (ev.type === "reasoning") reasoning += ev.delta;
          if (ev.type === "done") [text, done] = [ev.text, true];
          if (ev.type === "sources")
            sources = ev.sources.map((s) => ({
              type: "source", sourceType: "url", id: String(s.n), url: s.url, title: `[${s.n}] ${s.title}`,
            }));
          yield {
            content: [
              ...(reasoning ? [{ type: "reasoning" as const, text: reasoning }] : []),
              { type: "text", text: text || (status && `_${status}_`) },
              ...sources,
            ],
          };
        }
        // 後端中途掛掉時串流會直接結束：當成錯誤，使用者才看得到「重試」而不是半截回答
        if (!done) throw new Error("連線中斷，回答沒有完成");
      },
    }),
    [aui],
  );
  return useLocalRuntime(adapter);
}

export const useChatRuntime = () =>
  useRemoteThreadListRuntime({ runtimeHook: useThreadRuntime, adapter: threadListAdapter });
