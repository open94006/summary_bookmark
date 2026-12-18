// 輸入框打「/」跳出的指令選單。清單由後端給（rag.py 的 COMMANDS，/api/commands），
// 選了只是在輸入框留下「/eli15 」：真正套用是後端看到提問開頭的指令，所以手打也有效
import {
  ComposerPrimitive,
  unstable_useSlashCommandAdapter,
  type Unstable_DirectiveFormatter,
  type Unstable_SlashCommand,
} from "@assistant-ui/react";
import { CircleHelpIcon, CodeXmlIcon, GraduationCapIcon, ListChecksIcon, SlashIcon, type LucideIcon } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { api } from "@/lib/chat";

type Command = { id: string; description: string; icon: string };

// 後端只給名稱（rag.py COMMANDS 的 icon），圖示由前端決定；沒對到的用斜線
const ICONS: Record<string, LucideIcon> = {
  eli15: GraduationCapIcon,
  steps: ListChecksIcon,
  code: CodeXmlIcon,
  quiz: CircleHelpIcon,
};

// 預設會插入 :command[…] 這種 directive 語法；這裡要的是使用者看得懂、也能手打的純文字
const asPlainText: Unstable_DirectiveFormatter = {
  serialize: (item) => `/${item.id}`,
  parse: (text) => [{ kind: "text", text }],
};

export function SlashCommands() {
  const [list, setList] = useState<Command[]>([]);
  useEffect(() => {
    api<Command[]>("/api/commands").then(setList).catch(() => {});
  }, []);
  const commands = useMemo<Unstable_SlashCommand[]>(() => list.map(({ id, description, icon }) => ({ id, description, icon, execute: () => {} })), [list]);
  const slash = unstable_useSlashCommandAdapter({ commands });

  return (
    <ComposerPrimitive.TriggerPopover
      char="/"
      adapter={slash.adapter}
      aria-label="指令"
      // 跟輸入框同寬、貼在正上方；只有浮起來的東西才加陰影（UI_GUIDE「間距、圓角、陰影」）
      className="bg-popover text-popover-foreground animate-in fade-in-0 slide-in-from-bottom-1 absolute inset-x-0 bottom-full z-20 mb-2 overflow-hidden rounded-(--composer-radius) border shadow-md duration-150"
    >
      <ComposerPrimitive.TriggerPopover.Action formatter={asPlainText} onExecute={slash.action.onExecute} />
      {/* 標題、提示都要放在 Items 裡：TriggerPopover 關閉時照樣會畫 children，只有 Items 會自己藏起來 */}
      <ComposerPrimitive.TriggerPopoverItems>
        {(items) => (
          <>
            <p className="text-muted-foreground px-3 pt-2.5 pb-1 text-xs font-medium">指令</p>
            <div className="max-h-72 overflow-y-auto px-1.5 pb-1.5">
              {items.length ? (
                items.map((item, index) => {
                  const Icon = ICONS[String(item.metadata?.icon ?? item.id)] ?? SlashIcon;
                  return (
                    <ComposerPrimitive.TriggerPopoverItem
                      key={item.id}
                      item={item}
                      index={index}
                      className="group data-highlighted:bg-muted flex w-full cursor-pointer items-center gap-3 rounded-lg px-2 py-1.5 text-start outline-none"
                    >
                      <span className="bg-muted text-muted-foreground group-data-highlighted:bg-brand/15 group-data-highlighted:text-brand-ink flex size-8 shrink-0 items-center justify-center rounded-md transition-colors">
                        <Icon className="size-4" aria-hidden />
                      </span>
                      <span className="flex min-w-0 flex-col">
                        <span className="font-mono text-sm font-medium">/{item.id}</span>
                        {item.description && (
                          <span className="text-muted-foreground truncate text-xs">{item.description}</span>
                        )}
                      </span>
                    </ComposerPrimitive.TriggerPopoverItem>
                  );
                })
              ) : (
                <p className="text-muted-foreground px-2 py-3 text-center text-xs">沒有符合的指令</p>
              )}
            </div>
            {/* 觸控螢幕沒有鍵盤，提示就不顯示 */}
            <p aria-hidden className="text-muted-foreground pointer-coarse:hidden flex gap-3 border-t px-3 py-1.5 text-[11px]">
              <span><Kbd>↑</Kbd><Kbd>↓</Kbd> 選擇</span>
              <span><Kbd>Enter</Kbd> 使用</span>
              <span><Kbd>Esc</Kbd> 關閉</span>
            </p>
          </>
        )}
      </ComposerPrimitive.TriggerPopoverItems>
    </ComposerPrimitive.TriggerPopover>
  );
}

const Kbd = ({ children }: { children: string }) => (
  <kbd className="bg-muted me-0.5 rounded border px-1 font-sans text-[10px]">{children}</kbd>
);
