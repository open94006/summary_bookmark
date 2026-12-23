"use client";

import "@assistant-ui/react-markdown/styles/dot.css";

import {
  type CodeHeaderProps,
  MarkdownTextPrimitive,
  type MarkdownTextPrimitiveProps,
  memoizeMarkdownComponents,
  useIsMarkdownCodeBlock,
} from "@assistant-ui/react-markdown";
import remarkGfm from "remark-gfm";
import {
  createContext,
  type FC,
  memo,
  useContext,
  useMemo,
  useState,
} from "react";
import { useAuiState, type TextMessagePartProps } from "@assistant-ui/react";
import { CheckIcon, ChevronRightIcon, CopyIcon, ImageIcon, LightbulbIcon } from "lucide-react";

import { TooltipIconButton } from "@/components/assistant-ui/elements/tooltip-icon-button";
import { useCopyToClipboard } from "@/hooks/use-copy-to-clipboard";
import { rehypeLayouts } from "@/lib/layouts";
import { cn } from "@/lib/utils";
import { canPreload, hostOf } from "../utils/href";

type MarkdownTextProps = Partial<TextMessagePartProps> & {
  components?: Parameters<typeof memoizeMarkdownComponents>[0];
  componentsByLanguage?: MarkdownTextPrimitiveProps["componentsByLanguage"];
  /**
   * Origins whose images load as the message renders. An image from any
   * other origin waits for a click, since its URL comes from the model and
   * loading it tells that host the chat was viewed. Same-page paths always
   * load; `["*"]` loads every `http:` and `https:` origin.
   */
  imageOrigins?: readonly string[] | undefined;
};

const ImageOriginsContext = createContext<readonly string[] | undefined>(
  undefined,
);

const isShallowEqual = (
  a: Record<string, unknown> | undefined,
  b: Record<string, unknown> | undefined,
) =>
  a !== undefined &&
  b !== undefined &&
  Object.keys(a).length === Object.keys(b).length &&
  Object.keys(b).every((key) => a[key] === b[key]);

const useShallowStable = <T extends Record<string, unknown> | undefined>(
  value: T,
): T => {
  const [stable, setStable] = useState(value);
  if (value !== stable && !isShallowEqual(stable, value)) {
    setStable(value);
    return value;
  }
  return stable;
};

const MarkdownTextImpl: FC<MarkdownTextProps> = ({
  components,
  componentsByLanguage,
  imageOrigins,
}) => {
  const stableComponents = useShallowStable(components);
  const stableComponentsByLanguage = useShallowStable(componentsByLanguage);
  const markdownComponents = useMemo(() => {
    if (!stableComponents) return defaultComponents;
    return {
      ...defaultComponents,
      ...memoizeMarkdownComponents(stableComponents),
    };
  }, [stableComponents]);

  const preprocess = useCitations();

  return (
    <ImageOriginsContext.Provider value={imageOrigins}>
      <MarkdownTextPrimitive
        preprocess={preprocess}
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[rehypeLayouts]}
        className="aui-md"
        components={markdownComponents}
        componentsByLanguage={stableComponentsByLanguage}
        defer
      />
    </ImageOriginsContext.Provider>
  );
};

export const MarkdownText = memo(MarkdownTextImpl);

// 程式碼（``` 區塊與 `行內`）裡的 arr[1] 不能動；串流中還沒收尾的 ``` 也算到結尾
const CODE_RE = /(```[\s\S]*?(?:```|$)|`[^`\n]*`)/g;
// 前面緊貼英數字的（arr[1]）不是引用；後面接 ( 的本來就是連結
const CITE_RE = /(?<!\w)\[(\d+)\](?!\()/g;

/**
 * 串流到一半的 Markdown 先補齊再畫：不然 `**重` 會先顯示成星號、等 `**` 收尾才突然變粗體，
 * 半截的 `[1` 也會先閃出括號才變成引用標籤。完整的文字補不到東西，所以不用分串流中或結束。
 * ponytail: 只處理粗體、行內程式碼、``` 區塊、還沒有分隔列的表格、結尾的半截引用，要更完整再換 streamdown 的 remend
 */
export const closeOpenMarkdown = (text: string) => {
  let out = text.replace(/\[\d*$/, "").replace(/(?<!\*)\*$/, "");   // 半截引用、半個 **
  if ((out.match(/^```/gm)?.length ?? 0) % 2) return `${out}\n\`\`\``;   // 程式碼區塊裡的符號不用管
  const prose = out.replace(CODE_RE, "");
  // 剛冒出來的開頭符號先藏起來（不然會顯示成空的 ****），已經有內容的就幫它收尾。
  // 收尾前去掉結尾空白：`**粗 **` 的結尾符號前面是空白，Markdown 不認，會原樣顯示星號
  if ((prose.match(/\*\*/g)?.length ?? 0) % 2) out = /\*\*\s*$/.test(out) ? out.replace(/\*\*\s*$/, "") : `${out.trimEnd()}**`;
  if ((prose.match(/`/g)?.length ?? 0) % 2) out = /`\s*$/.test(out) ? out.replace(/`\s*$/, "") : `${out.trimEnd()}\``;
  // 表格要等分隔列（|---|）到了才成形：之前先不畫，不然會先閃出一行豎線、再突然變成表格
  return out.replace(/(^|\n)((?:\|[^\n]*(?:\n|$))+)$/, (block, pre: string, rows: string) =>
    /^\|?\s*:?-+:?\s*(\||$)/m.test(rows) ? block : pre);
};

/** 回答裡的 [1] 換成連到第 1 個來源的連結。來源是同一則訊息的 source parts(見 lib/chat.ts) */
const useCitations = () => {
  // 只在來源變動時重建：選整個 content 的話，每個字串進來都會換一個新函式
  const sourcesKey = useAuiState((s) =>
    JSON.stringify(
      s.message.content.flatMap((p) => (p.type === "source" && p.sourceType === "url" ? [[p.id, p.url, p.title ?? ""]] : [])),
    ),
  );
  return useMemo(() => {
    const byId = new Map((JSON.parse(sourcesKey) as string[][]).map(([id, url, title]) => [id, { url, title }]));
    const link = (m: string, n: string) => {
      const s = byId.get(n);
      return s ? `[\\[${n}\\]](<${s.url}> "${s.title.replace(/"/g, "'")}")` : m;
    };
    return (text: string) =>
      closeOpenMarkdown(text)
        .split(CODE_RE)
        .map((seg, i) => (i % 2 || !byId.size ? seg : seg.replace(CITE_RE, link)))
        .join("");
  }, [sourcesKey]);
};

const CodeHeader: FC<CodeHeaderProps> = ({ language, code }) => {
  const { isCopied, copyToClipboard } = useCopyToClipboard();
  const onCopy = () => {
    if (!code || isCopied) return;
    copyToClipboard(code);
  };

  return (
    <div className="aui-code-header-root border-border/50 bg-muted/50 mt-3 flex items-center justify-between rounded-t-xl border border-b-0 px-3.5 py-1.5 text-xs">
      <span className="aui-code-header-language text-muted-foreground font-medium lowercase">
        {language}
      </span>
      <TooltipIconButton tooltip="Copy" onClick={onCopy}>
        {!isCopied && (
          <CopyIcon className="animate-in zoom-in-75 fade-in duration-150 motion-reduce:animate-none" />
        )}
        {isCopied && (
          <CheckIcon className="animate-in zoom-in-50 fade-in duration-200 ease-out motion-reduce:animate-none" />
        )}
      </TooltipIconButton>
    </div>
  );
};

const defaultComponents = memoizeMarkdownComponents({
  h1: ({ className, ...props }) => (
    <h1
      className={cn(
        "aui-md-h1 mt-5 mb-2 scroll-m-20 text-xl font-semibold first:mt-0 last:mb-0",
        className,
      )}
      {...props}
    />
  ),
  h2: ({ className, ...props }) => (
    <h2
      className={cn(
        "aui-md-h2 mt-5 mb-2 scroll-m-20 text-lg font-semibold first:mt-0 last:mb-0",
        className,
      )}
      {...props}
    />
  ),
  h3: ({ className, ...props }) => (
    <h3
      className={cn(
        "aui-md-h3 mt-4 mb-1.5 scroll-m-20 text-base font-semibold first:mt-0 last:mb-0",
        className,
      )}
      {...props}
    />
  ),
  h4: ({ className, ...props }) => (
    <h4
      className={cn(
        "aui-md-h4 mt-3.5 mb-1 scroll-m-20 text-base font-medium first:mt-0 last:mb-0",
        className,
      )}
      {...props}
    />
  ),
  h5: ({ className, ...props }) => (
    <h5
      className={cn(
        "aui-md-h5 mt-3 mb-1 text-sm font-semibold first:mt-0 last:mb-0",
        className,
      )}
      {...props}
    />
  ),
  h6: ({ className, ...props }) => (
    <h6
      className={cn(
        "aui-md-h6 mt-3 mb-1 text-sm font-medium first:mt-0 last:mb-0",
        className,
      )}
      {...props}
    />
  ),
  p: ({ className, ...props }) => (
    <p
      className={cn(
        "aui-md-p my-3 leading-relaxed first:mt-0 last:mb-0",
        className,
      )}
      {...props}
    />
  ),
  // 連結一律開新分頁：點來源不該把聊天室換掉。引用編號 [1] 畫成小角標
  a: ({ className, children, ...props }) => {
    const cite = typeof children === "string" && /^\[\d+\]$/.test(children);
    return (
      <a
        target="_blank"
        rel="noreferrer"
        className={cn(
          cite
            ? "aui-md-cite bg-brand text-on-brand hover:bg-brand-ink hover:text-background mx-0.5 rounded px-1 align-super text-[0.7em] font-medium no-underline"
            : "aui-md-a text-primary hover:text-primary/80 underline underline-offset-2",
          className,
        )}
        {...props}
      >
        {cite ? children.slice(1, -1) : children}
      </a>
    );
  },
  // 引言當提示框用（提示詞要求重要提醒寫成 >）
  blockquote: ({ className, children, ...props }) => (
    <blockquote
      className={cn(
        "aui-md-blockquote bg-brand/25 my-3 flex gap-2.5 rounded-lg px-3.5 py-2.5 first:mt-0 last:mb-0",
        className,
      )}
      {...props}
    >
      <LightbulbIcon aria-hidden className="mt-1 size-4 shrink-0" />
      <div className="min-w-0 flex-1">{children}</div>
    </blockquote>
  ),
  // data-layout 由 lib/layouts.ts 標上：cards/card/card-title 是卡片，steps/step 是步驟
  ul: ({ className, ...props }) => (
    <ul
      className={cn(
        "aui-md-ul marker:text-muted-foreground my-3 ms-5 list-disc [&>li]:mt-1",
        "data-[layout=cards]:ms-0 data-[layout=cards]:grid data-[layout=cards]:list-none data-[layout=cards]:gap-2 data-[layout=cards]:@lg:grid-cols-2",
        className,
      )}
      {...props}
    />
  ),
  ol: ({ className, ...props }) => (
    <ol
      className={cn(
        "aui-md-ol marker:text-muted-foreground my-3 ms-5 list-decimal [&>li]:mt-1",
        "data-[layout=steps]:ms-0 data-[layout=steps]:list-none",
        className,
      )}
      {...props}
    />
  ),
  hr: ({ className, ...props }) => (
    <hr
      className={cn("aui-md-hr border-muted-foreground/20 my-3", className)}
      {...props}
    />
  ),
  table: ({ className, ...props }) => (
    <div className="aui-md-table-wrapper my-3 overflow-x-auto">
      <table
        className={cn(
          "aui-md-table w-full border-separate border-spacing-0",
          className,
        )}
        {...props}
      />
    </div>
  ),
  th: ({ className, ...props }) => (
    <th
      className={cn(
        "aui-md-th bg-muted px-3 py-1.5 text-start font-medium first:rounded-ss-lg last:rounded-se-lg [[align=center]]:text-center [[align=right]]:text-right",
        className,
      )}
      {...props}
    />
  ),
  td: ({ className, ...props }) => (
    <td
      className={cn(
        "aui-md-td border-muted-foreground/20 border-s border-b px-3 py-1.5 text-start last:border-e [[align=center]]:text-center [[align=right]]:text-right",
        className,
      )}
      {...props}
    />
  ),
  tr: ({ className, ...props }) => (
    <tr
      className={cn(
        "aui-md-tr m-0 border-b p-0 first:border-t [&:last-child>td:first-child]:rounded-es-lg [&:last-child>td:last-child]:rounded-ee-lg",
        className,
      )}
      {...props}
    />
  ),
  li: ({ className, ...props }) => (
    <li
      className={cn(
        "aui-md-li leading-relaxed",
        // 單數張時最後一張佔滿整列；含程式碼的也佔滿，才不會擠
        "data-[layout=card]:bg-card data-[layout=card]:mt-0 data-[layout=card]:min-w-0 data-[layout=card]:rounded-lg data-[layout=card]:border data-[layout=card]:px-3.5 data-[layout=card]:py-3 data-[layout=card]:last:odd:col-span-full data-[layout=card]:has-[pre]:col-span-full",
        // 左邊是編號，before 是圓圈、after 是連到下一步的線
        "data-[layout=step]:relative data-[layout=step]:mt-0 data-[layout=step]:min-h-6 data-[layout=step]:ps-9 data-[layout=step]:not-last:pb-4",
        "data-[layout=step]:before:bg-foreground data-[layout=step]:before:text-background data-[layout=step]:before:absolute data-[layout=step]:before:start-0 data-[layout=step]:before:top-0.5 data-[layout=step]:before:flex data-[layout=step]:before:h-6 data-[layout=step]:before:min-w-6 data-[layout=step]:before:items-center data-[layout=step]:before:justify-center data-[layout=step]:before:rounded-full data-[layout=step]:before:px-1 data-[layout=step]:before:text-xs data-[layout=step]:before:font-medium data-[layout=step]:before:content-[attr(data-step)]",
        "data-[layout=step]:not-last:after:bg-border data-[layout=step]:not-last:after:absolute data-[layout=step]:not-last:after:start-3 data-[layout=step]:not-last:after:top-7.5 data-[layout=step]:not-last:after:bottom-0.5 data-[layout=step]:not-last:after:w-px",
        className,
      )}
      {...props}
    />
  ),
  strong: ({ className, ...props }) => (
    <strong
      className={cn("aui-md-strong font-semibold data-[layout=card-title]:mb-0.5 data-[layout=card-title]:block", className)}
      {...props}
    />
  ),
  // 測驗的解答：原生 <details>，鍵盤和螢幕報讀器都能用
  details: ({ className, ...props }) => (
    <details className={cn("aui-md-details group/answers my-4 rounded-lg border last:mb-0", className)} {...props} />
  ),
  summary: ({ className, children, ...props }) => (
    <summary
      className={cn(
        "aui-md-summary hover:bg-muted focus-visible:ring-ring flex cursor-pointer list-none items-center gap-2 rounded-lg px-3.5 py-2.5 font-semibold outline-none focus-visible:ring-2 [&::-webkit-details-marker]:hidden [&+div]:px-3.5 [&+div]:pb-3.5",
        className,
      )}
      {...props}
    >
      <ChevronRightIcon aria-hidden className="size-4 shrink-0 transition-transform group-open/answers:rotate-90 motion-reduce:transition-none" />
      {children}
    </summary>
  ),
  sup: ({ className, ...props }) => (
    <sup
      className={cn("aui-md-sup [&>a]:text-xs [&>a]:no-underline", className)}
      {...props}
    />
  ),
  pre: ({ className, ...props }) => (
    <pre
      className={cn(
        "aui-md-pre border-border/50 bg-muted/30 overflow-x-auto rounded-t-none rounded-b-xl border border-t-0 p-3.5 text-[13px] leading-relaxed",
        className,
      )}
      {...props}
    />
  ),
  img: function Image({ className, src, alt, ...props }) {
    const origins = useContext(ImageOriginsContext);
    const [approved, setApproved] = useState<string>();
    const url = typeof src === "string" ? src : undefined;
    if ((url === undefined || approved !== url) && !canPreload(url, origins)) {
      const host = hostOf(url);
      if (!host)
        return alt ? <span className="aui-md-img-alt">{alt}</span> : null;
      return (
        <button
          type="button"
          onClick={(event) => {
            event.preventDefault();
            setApproved(url);
          }}
          className="aui-md-img-placeholder border-border/60 text-muted-foreground hover:bg-muted/50 inline-flex max-w-full items-center gap-1.5 rounded-md border px-2 py-1 align-middle text-xs"
        >
          <ImageIcon aria-hidden className="size-3.5 shrink-0" />
          <span className="truncate">{alt || "Image"}</span>
          <span className="shrink-0 opacity-70">· Load from {host}</span>
        </button>
      );
    }
    return (
      // A picture wrapper marks a deliberate native img for the Next.js lint, because
      // next/image needs per-host config for runtime URLs and only exists in Next.js.
      <picture className="contents">
        <img
          src={url}
          alt={alt ?? ""}
          referrerPolicy="no-referrer"
          className={cn("aui-md-img max-w-full rounded-lg", className)}
          {...props}
        />
      </picture>
    );
  },
  code: function Code({ className, ...props }) {
    const isCodeBlock = useIsMarkdownCodeBlock();
    return (
      <code
        className={cn(
          !isCodeBlock &&
            "aui-md-inline-code bg-muted rounded-md px-1.5 py-0.5 font-mono text-[0.85em]",
          className,
        )}
        {...props}
      />
    );
  },
  CodeHeader,
});
