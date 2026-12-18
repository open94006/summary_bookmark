// 長期記憶：關於使用者的事（職稱、偏好、回答風格），所有對話共用。
// 後端每次回答都會重讀並放進 system prompt(見 rag.answer)，這裡只負責增刪
import { NotebookPenIcon, PlusIcon, XIcon } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { chip } from "@/components/ui/chip";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/chat";

type Memory = { id: number; text: string };

export function MemoryDialog() {
  const [memories, setMemories] = useState<Memory[]>([]);
  const [input, setInput] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    api<Memory[]>("/api/memories").then(setMemories).catch(() => {});
  }, []);

  const save = async (req: Promise<Memory[]>) => {
    try {
      setMemories(await req);
      setError("");
      return true;
    } catch (e) {
      setError((e as Error).message);
      return false;
    }
  };

  const add = async (e: FormEvent) => {
    e.preventDefault();
    if (input.trim() && (await save(api("/api/memories", { method: "POST", body: JSON.stringify({ text: input }) }))))
      setInput("");
  };

  return (
    <Dialog>
      <DialogTrigger
        title="每次回答前都會先讀的、關於你的事"
        render={<Button variant="outline" size="sm" className={chip} />}
      >
        <NotebookPenIcon />
        記憶{memories.length > 0 && ` ${memories.length}`}
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>記憶</DialogTitle>
          <DialogDescription>
            每次回答前，模型都會先讀這些關於你的事，用來調整回答的程度與風格。所有對話共用，不會被當成資料來源引用。
          </DialogDescription>
        </DialogHeader>

        <ul className="flex max-h-64 flex-col gap-1 overflow-y-auto">
          {memories.length === 0 && <li className="text-muted-foreground text-sm">還沒有記憶。</li>}
          {memories.map((m) => (
            <li key={m.id} className="bg-muted/50 flex items-start gap-2 rounded-md px-2.5 py-1.5">
              <span className="min-w-0 flex-1 text-sm break-words">{m.text}</span>
              <button
                type="button"
                aria-label={`刪除記憶：${m.text}`}
                onClick={() => save(api(`/api/memories/${m.id}`, { method: "DELETE" }))}
                className="text-muted-foreground hover:text-foreground rounded p-0.5"
              >
                <XIcon className="size-4" />
              </button>
            </li>
          ))}
        </ul>

        <form onSubmit={add} className="flex gap-2">
          <Input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            maxLength={500}
            placeholder="例如：我是後端工程師，回答請附程式碼"
            aria-label="新增記憶"
            className="h-8 text-sm"
          />
          <Button type="submit" size="icon" className="size-8 shrink-0" aria-label="加入記憶">
            <PlusIcon />
          </Button>
        </form>
        {error && <p className="text-destructive text-xs">{error}</p>}
      </DialogContent>
    </Dialog>
  );
}
