"""コミット（仮想メモリ）の余裕の見張り．Claude Code の hook（標準ライブラリのみ，常駐しない）．
2026-12-14：コミットの上限（RAM 32 GB + ページファイル 19 GB）に達し，Claude Code の会話 3 つ・Codex・OneDrive が同時に落ちた（イベント 2004 が 4 回）．
- PreToolUse（Agent）：余裕が BLOCK_GB 未満なら内部エージェントの起動を止める（exit 2 で理由をモデルに返す）．
- SessionStart：余裕が WARN_GB 未満なら，メモリ逼迫と上位の消費者を文脈に入れる．
Windows はコミットの余裕，Linux は MemAvailable＋空きスワップで測る．測れない OS（macOS など）では何もしない．
閾値：環境変数 MEMGUARD_WARN_GB・MEMGUARD_BLOCK_GB > ~/.aros/config.json の min_commit_gb > 容量に比例した既定（全体の 8 %，2〜4 GB）．
どの失敗でも作業を止めない（fail-open）．"""
import ctypes, json, os, sys

if os.name == "nt":
    import ctypes.wintypes as W


    class MS(ctypes.Structure):
        _fields_ = [("dwLength", W.DWORD), ("dwMemoryLoad", W.DWORD), ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def commit_free_gb():  # (余裕, 全体) GB．測れなければ None
    if os.name != "nt":
        try:
            mi = {l.split(":")[0]: int(l.split()[1]) for l in open("/proc/meminfo") if l.split()[1:] and l.split()[1].isdigit()}
            return (mi["MemAvailable"] + mi.get("SwapFree", 0)) / 2 ** 20, (mi["MemTotal"] + mi.get("SwapTotal", 0)) / 2 ** 20
        except Exception: return None
    m = MS(); m.dwLength = ctypes.sizeof(MS)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.ullAvailPageFile / 2 ** 30, m.ullTotalPageFile / 2 ** 30


if os.name == "nt":
    class PMC(ctypes.Structure):
        _fields_ = [("cb", W.DWORD), ("PageFaultCount", W.DWORD)] + [(n, ctypes.c_size_t) for n in (
            "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
            "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage", "PrivateUsage")]


def top(n=4):  # tasklist は負荷時に 20 s を超えるので，OS の関数で直接数える（全プロセスで 0.1 s 程度）
    try:
        k, ps = ctypes.windll.kernel32, ctypes.windll.psapi
        k.OpenProcess.restype = W.HANDLE
        arr = (W.DWORD * 4096)(); got = W.DWORD()
        ps.EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(got))
        agg = {}
        for pid in arr[:got.value // 4]:
            h = k.OpenProcess(0x1000 | 0x0010, False, pid)
            if not h: continue
            try:
                m = PMC(); m.cb = ctypes.sizeof(PMC); buf = ctypes.create_unicode_buffer(520); sz = W.DWORD(520)
                if ps.GetProcessMemoryInfo(h, ctypes.byref(m), m.cb) and k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(sz)):
                    nm = os.path.basename(buf.value); agg[nm] = agg.get(nm, 0) + m.PrivateUsage
            finally:
                k.CloseHandle(h)
        return "，".join(f"{a} {b / 2 ** 30:.1f} GB" for a, b in sorted(agg.items(), key=lambda x: -x[1])[:n])
    except Exception:
        return "不明"


def thresholds(total):
    try: cfg = json.load(open(os.environ.get("AROS_CONFIG") or os.path.join(os.path.expanduser("~"), ".aros", "config.json"), encoding="utf-8"))
    except Exception: cfg = {}
    block = float(os.environ.get("MEMGUARD_BLOCK_GB") or cfg.get("min_commit_gb") or max(2.0, min(4.0, 0.08 * total)))
    return float(os.environ.get("MEMGUARD_WARN_GB") or 2 * block), block


def running_agents(window=120):
    """今動いている内部エージェントの数：全ての会話の subagents/ の記録のうち window 秒以内に書かれたもの（全テーマ共通．査読 I09）"""
    import glob, time
    root = os.environ.get("AROS_TRANSCRIPTS") or os.path.join(os.path.expanduser("~"), ".claude", "projects"); lim = time.time() - window
    n = 0
    for f in glob.glob(os.path.join(root, "*", "*", "subagents", "*.jsonl")):
        try:
            if os.path.getmtime(f) >= lim: n += 1
        except OSError: pass
    return n


def main():
    sys.stdout.reconfigure(encoding="utf-8"); sys.stderr.reconfigure(encoding="utf-8")  # Claude Code は UTF-8 で読む
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    sys.stdin.read()
    if mode == "agent":
        try: cfg = json.load(open(os.environ.get("AROS_CONFIG") or os.path.join(os.path.expanduser("~"), ".aros", "config.json"), encoding="utf-8"))
        except Exception: cfg = {}
        cap = int(os.environ.get("AROS_MAX_AGENTS") or cfg.get("max_agents") or 4); n = running_agents()
        if n >= cap:
            print(f"資源の上限：全テーマで動いている内部エージェントが {n}（上限 {cap}．~/.aros/config.json の max_agents）．終わるのを待つか，この会話で直列に処理する．", file=sys.stderr)
            sys.exit(2)
    r = commit_free_gb()
    if not r:
        if mode == "start": print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "[AROS 警告] メモリの余裕を測れない（メモリの見張りが働いていない）．内部エージェントの多重の起動を控える．"}}, ensure_ascii=False))
        return
    free, total = r; WARN_GB, BLOCK_GB = thresholds(total)
    if mode == "agent" and free < BLOCK_GB:
        print(f"メモリの見張り：コミットの余裕 {free:.1f} GB（上限 {total:.0f} GB）が {BLOCK_GB:.0f} GB 未満のため，内部エージェントの起動を止めた．"
              f"PC 全体が上限に達すると全ての会話が落ちる（12/14 に発生）．この会話の中で直列に処理するか，余裕が戻るまで待つ．上位：{top()}", file=sys.stderr)
        sys.exit(2)
    if mode == "start" and free < WARN_GB:
        msg = (f"[メモリ逼迫] コミットの余裕 {free:.1f} GB / 上限 {total:.0f} GB（{WARN_GB:.0f} GB 未満）．上位：{top()}．"
               "内部エージェント・重い処理・ブラウザの新しいタブを控え，ユーザーに使っていない大きなアプリ（CAD・ブラウザの多数のタブなど）を閉じてよいか一行で尋ねる．")
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": msg}}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        pass
