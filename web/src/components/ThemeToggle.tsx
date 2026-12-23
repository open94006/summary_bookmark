// 深淺色切換。<html class="dark"> 由 index.html 開頭那段 script 先決定（記住的選擇優先，沒選過跟系統）,
// 選擇存在 localStorage.theme，跟書籤庫（templates/base.html）共用同一個 key
import { MoonIcon, SunIcon } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";

export function ThemeToggle() {
  const [dark, setDark] = useState(() => document.documentElement.classList.contains("dark"));
  return (
    <Button
      variant="ghost"
      size="icon-sm"
      aria-label="切換深淺色"
      title="切換深淺色"
      onClick={() => {
        const next = document.documentElement.classList.toggle("dark");
        localStorage.setItem("theme", next ? "dark" : "light");
        setDark(next);
      }}
    >
      {dark ? <SunIcon /> : <MoonIcon />}
    </Button>
  );
}
