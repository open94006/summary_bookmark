import { AssistantRuntimeProvider, useAuiState } from "@assistant-ui/react";
import { BookMarkedIcon, LibraryIcon, MenuIcon, XIcon } from "lucide-react";
import { useEffect, useState } from "react";

import { ComposerTools } from "@/components/ComposerTools";
import { SourcesPanel } from "@/components/SourcesPanel";
import { ThemeToggle } from "@/components/ThemeToggle";
import { Thread } from "@/components/assistant-ui/elements/thread.aui";
import { ThreadList } from "@/components/assistant-ui/elements/thread-list.aui";
import { Button, buttonVariants } from "@/components/ui/button";
import { useChatRuntime } from "@/lib/chat";
import { cn } from "@/lib/utils";

export default function App() {
  const runtime = useChatRuntime();
  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <Layout />
    </AssistantRuntimeProvider>
  );
}

type Side = "threads" | "sources";
// 跟 Tailwind 的 lg 同一個寬度：以上三欄並排，以下兩側收成抽屜
const WIDE = "(min-width: 64rem)";

function Layout() {
  const [drawer, setDrawer] = useState<Side | null>(null);
  const threadId = useAuiState((s) => s.threads.mainThreadId);
  const title = useAuiState((s) => s.threadListItem.title);

  // 點了別的對話或「新對話」就收起抽屜，手機上才看得到對話
  useEffect(() => setDrawer(null), [threadId]);

  useEffect(() => {
    if (!drawer) return;
    document.getElementById(drawer)?.focus();
    const close = () => setDrawer(null);
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && close();
    // 抽屜開著時視窗變寬（平板轉橫向）會變回三欄，也要收掉，不然主畫面一直是 inert
    const wide = matchMedia(WIDE);
    addEventListener("keydown", onKey);
    wide.addEventListener("change", close);
    return () => {
      removeEventListener("keydown", onKey);
      wide.removeEventListener("change", close);
      // 收起後焦點回到打開它的按鈕，鍵盤使用者才不會跳回頁首
      document.querySelector<HTMLElement>(`[aria-controls="${drawer}"]`)?.focus();
    };
  }, [drawer]);

  const panel = (side: Side) =>
    cn(
      "bg-background fixed inset-y-0 z-40 flex w-[min(20rem,85vw)] shrink-0 flex-col outline-none transition-[translate] duration-200",
      "lg:visible lg:static lg:translate-x-0 lg:transition-none",
      side === "threads" ? "left-0 border-r lg:bg-muted/30 lg:w-64" : "right-0 border-l lg:w-80",
      // 打開時立刻 visible(才能把焦點移進去);關閉時 visibility 跟著滑出動畫結束才隱藏
      drawer === side
        ? "shadow-xl"
        : ["invisible transition-[translate,visibility]", side === "threads" ? "-translate-x-full" : "translate-x-full"],
    );
  const closeButton = (
    <Button variant="ghost" size="icon-sm" className="lg:hidden" aria-label="關閉" onClick={() => setDrawer(null)}>
      <XIcon />
    </Button>
  );

  return (
    <div className="flex h-dvh">
      <aside id="threads" tabIndex={-1} aria-label="對話清單" className={panel("threads")}>
        <div className="flex items-center justify-between gap-2 px-4 py-3">
          <h1 className="font-semibold tracking-tight">Book<span className="bg-brand text-on-brand rounded-sm px-0.5">Mark.</span></h1>
          <div className="flex items-center gap-1">
            {/* 換頁用 <a>，套按鈕外觀即可（見 UI_GUIDE.md「元件怎麼選」） */}
            <a href="/library" aria-label="前往書籤庫" title="前往書籤庫" className={buttonVariants({ variant: "ghost", size: "icon-sm" })}>
              <BookMarkedIcon aria-hidden />
            </a>
            <ThemeToggle />
            {closeButton}
          </div>
        </div>
        <div className="flex-1 overflow-y-auto px-2">
          <ThreadList />
        </div>
      </aside>

      {/* 抽屜開著時主畫面 inert:Tab 不會跑到遮罩後面 */}
      <main inert={drawer !== null} className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center gap-1 border-b px-2 py-1.5 lg:hidden">
          <Button
            variant="ghost"
            size="icon"
            aria-label="對話清單"
            aria-controls="threads"
            aria-expanded={drawer === "threads"}
            onClick={() => setDrawer("threads")}
          >
            <MenuIcon />
          </Button>
          <span className="min-w-0 flex-1 truncate text-center text-sm font-medium">{title || "新對話"}</span>
          <Button
            variant="ghost"
            size="sm"
            aria-controls="sources"
            aria-expanded={drawer === "sources"}
            onClick={() => setDrawer("sources")}
          >
            <LibraryIcon />
            來源
          </Button>
        </header>
        <div className="min-h-0 flex-1">
          <Thread components={{ ComposerExtra: ComposerTools }} />
        </div>
      </main>

      <aside id="sources" tabIndex={-1} aria-label="資料來源" className={panel("sources")}>
        <SourcesPanel action={closeButton} />
      </aside>

      {drawer && (
        <div
          aria-hidden
          className="animate-in fade-in-0 fixed inset-0 z-30 bg-black/30 lg:hidden"
          onClick={() => setDrawer(null)}
        />
      )}
    </div>
  );
}
