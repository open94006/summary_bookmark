// 輸入框左下的工具列：推理開關、模型、記憶。三個都用 chip 外觀（見 UI_GUIDE.md「輸入框工具列」）
import { BrainIcon } from "lucide-react";
import { useEffect, useState } from "react";

import { MemoryDialog } from "@/components/MemoryDialog";
import { chip } from "@/components/ui/chip";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Toggle } from "@/components/ui/toggle";
import { api, MODEL_KEY, THINK_KEY } from "@/lib/chat";

type ModelInfo = { models: string[]; default: string; thinking: string[] };

export function ComposerTools() {
  const [info, setInfo] = useState<ModelInfo>();
  const [model, setModel] = useState(() => localStorage.getItem(MODEL_KEY) ?? "");

  useEffect(() => {
    api<ModelInfo>("/api/models")
      .then((r) => {
        setInfo(r);
        // 存著的模型已經不在選單上（被移除或沒裝）→ 換回預設值，畫面才不會跟實際送出的不一樣
        setModel((m) => {
          const next = !m || (r.models.length > 0 && !r.models.includes(m)) ? r.default : m;
          localStorage.setItem(MODEL_KEY, next);
          return next;
        });
      })
      .catch(() => {});
  }, []);

  const pick = (m: string) => {
    setModel(m);
    localStorage.setItem(MODEL_KEY, m);
  };
  return (
    <>
      <ThinkToggle supported={!info || info.thinking.includes(model)} />
      <ModelPicker models={info?.models ?? []} model={model} onChange={pick} />
      <MemoryDialog />
    </>
  );
}

// 推理模式：先想再答，品質較好但要多等幾十秒。推理內容收在回答上方的摺疊區塊。
// 模型不支援推理時停用（後端本來就不會送 think），但保留使用者的選擇，換回來就恢復
function ThinkToggle({ supported }: { supported: boolean }) {
  const [on, setOn] = useState(() => localStorage.getItem(THINK_KEY) === "1");
  return (
    <Toggle
      variant="outline"
      size="sm"
      pressed={on && supported}
      disabled={!supported}
      onPressedChange={(next) => {
        localStorage.setItem(THINK_KEY, next ? "1" : "0");
        setOn(next);
      }}
      title={supported ? "先推理再回答：品質較好，但要多等一陣子" : "這個模型不支援深入思考"}
      className={`${chip} aria-pressed:border-on-brand aria-pressed:bg-brand aria-pressed:text-on-brand`}
    >
      <BrainIcon />
      深入思考
    </Toggle>
  );
}

function ModelPicker({ models, model, onChange }: { models: string[]; model: string; onChange: (m: string) => void }) {
  const options = models.length ? models : model ? [model] : [];   // Ollama 沒開時至少顯示目前的選擇
  return (
    <Select value={model} onValueChange={(m) => m && onChange(m)}>
      <SelectTrigger size="sm" aria-label="模型" title="回答用的模型" className={`${chip} min-w-0 shrink gap-1 pr-1.5`}>
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {options.map((m) => (
          <SelectItem key={m} value={m}>
            {m}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}
