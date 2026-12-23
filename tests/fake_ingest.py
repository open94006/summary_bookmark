"""test_concurrency.py 用的真實子行程:把網路與模型 mock 掉後跑 ingest.main()。
每次 ollama.chat 都把網址寫一行到 $CHAT_LOG;$CHAT_SLEEP 秒數讓兩個行程有機會重疊"""

import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import ingest  # noqa: E402


def fake_chat(model, messages, format, options, **kw):
    url = re.search(r"網址:(\S+)", messages[0]["content"]).group(1)
    with open(os.environ["CHAT_LOG"], "a") as f:   # 一行一次 write,O_APPEND 跨行程不會交錯
        f.write(url + "\n")
    time.sleep(float(os.environ.get("CHAT_SLEEP", "0")))
    if format is ingest.DOC_SCHEMA:
        data = {"doc": "內" * 300, "key_points": ["一", "二", "三"], "explore": ["甲", "乙", "丙"]}
    else:
        data = {"category": "後端", "tags": ["HTTP", "狀態碼", "網路"]}
    return {"message": {"content": json.dumps(data, ensure_ascii=False)}}


ingest.trafilatura.fetch_url = lambda url: "<html></html>"
ingest.trafilatura.extract = lambda *a, **k: json.dumps({"text": "正文" * 100})
ingest.ollama.chat = fake_chat

sys.exit(ingest.main())
