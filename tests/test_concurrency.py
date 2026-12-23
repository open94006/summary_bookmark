"""BM-16:多個 ingest 行程同時跑。用真實子行程(tests/fake_ingest.py),flock 才是真的跨行程"""

import os
import signal
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import app as webapp
import ingest

FAKE = Path(__file__).parent / "fake_ingest.py"
URLS = [f"https://example.com/post/{i}" for i in range(3)]


def start(tmp_path, sleep=0.2):
    """跟 /add 一樣不帶 --url:處理 DB 裡所有 pending。書籤檔給空的,不額外登記"""
    (tmp_path / "empty.html").write_text("")
    env = {**os.environ, "CHAT_LOG": str(tmp_path / "chat.log"), "CHAT_SLEEP": str(sleep)}
    return subprocess.Popen([sys.executable, FAKE, "--db", tmp_path / "kb.db",
                             "--file", tmp_path / "empty.html"],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def finish(p):
    out, err = p.communicate(timeout=60)
    assert p.returncode == 0, err
    assert "database is locked" not in out + err
    return out


def chat_calls(tmp_path):
    log = tmp_path / "chat.log"
    return Counter(log.read_text().split()) if log.exists() else Counter()


def statuses(tmp_path):
    conn = ingest.connect(tmp_path / "kb.db")
    try:
        return dict(conn.execute("SELECT url, status FROM articles").fetchall())
    finally:
        conn.close()


def seed(tmp_path, *urls):
    conn = ingest.connect(tmp_path / "kb.db")
    ingest.seed(conn, [{"title": u, "url": u} for u in urls])
    conn.close()


def wait_for_chat(tmp_path, timeout=20):
    end = time.time() + timeout
    while not chat_calls(tmp_path):
        assert time.time() < end, "子行程一直沒開始呼叫模型"
        time.sleep(0.05)


def test_two_processes_never_double_process(tmp_path):
    seed(tmp_path, *URLS)
    a, b = start(tmp_path), start(tmp_path)   # 兩個都會撈到全部三筆 pending
    outs = finish(a) + finish(b)

    # 每筆只打兩次模型(文檔 + 標籤),不會因為兩個行程都撈到而變四次
    assert chat_calls(tmp_path) == {u: 2 for u in URLS}
    assert statuses(tmp_path) == {u: "ok" for u in URLS}
    assert "排隊等它結束" in outs      # 確實有一個行程撞到鎖


def test_kill_9_mid_processing_is_redone(tmp_path):
    seed(tmp_path, URLS[0])
    p = start(tmp_path, sleep=60)      # 卡在模型呼叫裡
    wait_for_chat(tmp_path)
    p.send_signal(signal.SIGKILL)
    p.wait()
    assert statuses(tmp_path) == {URLS[0]: "pending"}   # 沒有卡在中間狀態

    # 鎖隨行程死亡釋放,下一次直接接手重做
    finish(start(tmp_path, sleep=0))
    assert statuses(tmp_path) == {URLS[0]: "ok"}


def test_add_during_processing_gets_done(tmp_path, monkeypatch):
    seed(tmp_path, URLS[0])
    p = start(tmp_path, sleep=0.5)
    wait_for_chat(tmp_path)

    # 處理途中從網站加一筆。/add 原本會再開一個 ingest,這裡關掉,
    # 驗證正在跑的那個行程自己就會接著做(更嚴格的情況)
    monkeypatch.setattr(webapp, "DB_FILE", str(tmp_path / "kb.db"))
    monkeypatch.setattr(webapp, "READONLY", False)
    monkeypatch.setattr(webapp.subprocess, "Popen", lambda *a, **k: None)
    r = webapp.app.test_client().post("/add", data={"url": URLS[1]})
    assert r.status_code == 302

    finish(p)
    assert statuses(tmp_path) == {URLS[0]: "ok", URLS[1]: "ok"}
    assert chat_calls(tmp_path) == {URLS[0]: 2, URLS[1]: 2}


# ---------- BM-18:網頁的重試 / 政府網站按鈕,接上真的背景行程 ----------

def web_client(tmp_path, monkeypatch):
    """/retry、/allow-gov 開出來的行程換成 fake_ingest,其餘參數照原樣"""
    procs, real_popen = [], subprocess.Popen
    env = {**os.environ, "CHAT_LOG": str(tmp_path / "chat.log"), "CHAT_SLEEP": "0.3"}

    def popen(cmd, **kw):
        cmd = [FAKE if c == "ingest.py" else c for c in cmd]
        procs.append(real_popen(cmd, **{**kw, "env": env, "stdout": subprocess.PIPE,
                                        "stderr": subprocess.PIPE, "text": True}))
        return procs[-1]

    monkeypatch.setattr(webapp, "DB_FILE", str(tmp_path / "kb.db"))
    monkeypatch.setattr(webapp, "READONLY", False)
    monkeypatch.setattr(webapp.subprocess, "Popen", popen)
    return webapp.app.test_client(), procs


def save_failed(tmp_path, url, status):
    conn = ingest.connect(tmp_path / "kb.db")
    ingest.save(conn, {"title": url, "url": url}, status=status, reason="測試")
    rid = conn.execute("SELECT rowid FROM articles WHERE url=?", (url,)).fetchone()[0]
    conn.close()
    return rid


def test_retry_three_clicks_processes_once(tmp_path, monkeypatch):
    rid = save_failed(tmp_path, URLS[0], "fetch_fail")
    c, procs = web_client(tmp_path, monkeypatch)
    for _ in range(3):
        c.post(f"/retry/{rid}")
    for p in procs:
        finish(p)
    assert statuses(tmp_path) == {URLS[0]: "ok"}
    assert chat_calls(tmp_path) == {URLS[0]: 2}      # 文檔 + 標籤各一次,不是三倍


def test_allow_gov_runs_to_ok(tmp_path, monkeypatch):
    gov = "https://www.example.gov.tw/notice"
    rid = save_failed(tmp_path, gov, "ask_gov")
    c, procs = web_client(tmp_path, monkeypatch)

    c.post(f"/retry/{rid}")            # 一般重試:背景沒有 tty 問不到 → 仍是 ask_gov
    finish(procs[0])
    assert statuses(tmp_path) == {gov: "ask_gov"}

    c.post(f"/allow-gov/{rid}")
    finish(procs[1])
    assert statuses(tmp_path) == {gov: "ok"}
