"""把獅尾加糖宋體精簡成「網站標題實際用到的字」,輸出 static/fonts/swei-sugar.woff2。

原始字檔整包 7.6 MB,Google Fonts 那種依字切片沒有現成的,所以只留用到的字。
ponytail: 字集取自 kb.db 的標題與知識文檔小標 + 樣板文字。新文章標題若有沒收的字,
          那幾個字會退回系統宋體;新增文章或部署前重跑一次即可。
          文章多到字集破數千字時,再改成依字頻切片 + unicode-range。

需要:pip install "fonttools[woff]"(只有跑這支腳本要,網站本身不用)
原始字檔:fonts-src/SweiSugarCJKtc-Regular.woff2
          (github.com/max32002/swei-sugar,SIL OFL 1.1,授權全文在 fonts-src/OFL.txt)
用法:python subset_font.py
"""

import re
import sqlite3
from pathlib import Path

from fontTools import subset

ROOT = Path(__file__).parent
SRC = ROOT / "fonts-src" / "SweiSugarCJKtc-Regular.woff2"
OUT = ROOT / "static" / "fonts" / "swei-sugar.woff2"


def wanted_chars(db_file=ROOT / "kb.db"):
    chars = {chr(c) for c in range(0x20, 0x7F)}            # 英數與半形符號
    chars |= set("，。、：；！？「」『』（）《》〈〉—…·／～")   # 常用全形標點
    for tpl in (ROOT / "templates").glob("*.html"):         # 樣板裡寫死的標題字
        chars |= set(tpl.read_text())
    conn = sqlite3.connect(db_file)
    for title, category, doc in conn.execute("SELECT title, category, doc FROM articles"):
        chars |= set(title or "") | set(category or "")
        # 詳情頁的知識文檔小標(# / ## / ###)也用襯線字
        for line in re.findall(r"^#{1,6} .*$", doc or "", re.M):
            chars |= set(line)
    conn.close()
    return "".join(sorted(c for c in chars if c.isprintable()))


def main():
    text = wanted_chars()
    opts = subset.Options()
    opts.flavor = "woff2"
    opts.layout_features = ["*"]
    font = subset.load_font(str(SRC), opts)
    sub = subset.Subsetter(opts)
    sub.populate(text=text)
    sub.subset(font)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    subset.save_font(font, str(OUT), opts)
    print(f"{len(text)} 字 → {OUT.relative_to(ROOT)}({OUT.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
