"""コミット（仮想メモリ）の余裕の見張り．Claude Code の hook（標準ライブラリのみ，常駐しない）．
2026-12-14：コミットの上限（RAM 32 GB + ページファイル 19 GB）に達し，Claude Code の会話 3 つ・Codex・OneDrive が同時に落ちた（イベント 2004 が 4 回）．
- PreToolUse（Agent）：余裕が WARN_GB 未満なら（12/31 ユーザー：8 GB 未満は新しく起動しない．前は BLOCK_GB）内部エージェントの起動を止める（exit 2 で理由をモデルに返す）．
- SessionStart：余裕が WARN_GB 未満なら，メモリ逼迫と上位の消費者を文脈に入れる．
Windows はコミットの余裕，Linux は MemAvailable＋空きスワップで測る．測れない OS（macOS など）では何もしない．
閾値：環境変数 MEMGUARD_WARN_GB・MEMGUARD_BLOCK_GB > ~/.aros/config.json の min_commit_gb > 容量に比例した既定（全体の 8 %，2〜4 GB）．
どの失敗でも作業を止めない（fail-open）．"""
import ctypes, json, os, sys, time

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


def how_audit():
    """独立監査の案内の文．生成に失敗しても，拒否と警告を消さない（Codex 51-重大4・53-中2）"""
    w = "余裕が戻るまで，重い処理（Codex の査読・試験・内部エージェント）を起動も再試行もせず，自分が起動した背景の処理を止める（12/31 の枯渇）．"
    try: return w + f"戻った後の独立監査（UD-131）は {review_cmd()} で代える．"
    except Exception: return w + "独立監査（UD-131）は，経緯を切り離した手順で自分で直列に行う．"


def review_cmd():
    """独立監査の道具の完全なパス．相対パスだけを示すと，他のテーマの会話が `find /` でディスク全体を探し，CPU を埋めた（12/27）"""
    c = []
    try:
        h = config().get("home")
        if isinstance(h, str) and os.path.isabs(h): c.append(os.path.join(h, "env", "review_codex.py"))
    except Exception: pass
    c.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "review_codex.py"))
    for x in c:
        if os.path.isfile(x):
            if any(k in x for k in '"\u201c\u201d\u201e\u2018\u2019\u201a\u201b') or "'" in x and any(k in x for k in "$`"):  # PowerShell は曲がった引用符も引用符と読む（Codex 57-中1）
                return f"Codex の査読（道具は {x}．シェルに合わせて引用符を付けて起動する）"
            q = "'" if any(k in x for k in "$`") else '"'  # 二重引用符の中の $ と ` は，PowerShell と bash が展開する（Codex 54-中1）
            return f'`python -X utf8 {q}{x.replace(chr(92), "/")}{q} <束> --out <結果>`（Codex の査読）'
    return "Codex の査読（道具 review_codex.py はこの PC の AROS の本体に見つからない．探さず，経緯を切り離した手順で自分で監査する）"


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


def config():
    p = os.environ.get("AROS_CONFIG") or os.path.join(os.path.expanduser("~"), ".aros", "config.json"); c = {}
    for i in range(11):  # 置き換えの最中の拒否を約 0.5 秒まで読み直す．すぐに既定の値へ落とさない（票 56）
        try:
            with open(p, encoding="utf-8") as f: c = json.load(f)
            break
        except PermissionError:
            if i < 10: time.sleep(0.05)
        except Exception: break
    return c if isinstance(c, dict) else {}


def num(*vs):
    """vs のうち最初の有限の数．数でない設定の例外で main が抜けると，確かめずに起動を許す（監査 audit22-3）．最後の値は必ず数を渡す"""
    for v in vs:
        try: x = float(v or "")
        except (TypeError, ValueError, OverflowError): continue
        if abs(x) < float("inf"): return x


def thresholds(total):
    block = num(os.environ.get("MEMGUARD_BLOCK_GB"), config().get("min_commit_gb"), max(2.0, min(4.0, 0.08 * total)))
    return num(os.environ.get("MEMGUARD_WARN_GB"), 2 * block or "0"), block


AGENT_GB = 0.2  # 内部エージェント 1 本の予約の量：親の claude の処理の中で動くので，処理 1 本の確保量の最大（12/24 実測 13 本：中央 0.14 GB・最大 0.18 GB）を上限の見積もりに使う
HOLD_S = 60  # 予約の寿命：起動の許可から記録（subagents/*.jsonl）の最初の行までの待ちの上限．記録が現れた分は予約から引く


def reserve(cap, room):
    """起動の許可を錠の中で決める（A16-H15：複数の会話が同時に確かめると，全てが同じ起動前の本数を見て上限を超えた）．
    本数は全ての会話の subagents/ の記録のうち 120 秒以内に書かれたもの（全テーマ共通．査読 I09）．
    許せば予約を書いて None，許さなければ (種類, 動いている本数, 起動待ちの本数)．room()＝（余裕, 止める線）か None"""
    import glob, re, time, datetime
    d = os.path.dirname(os.environ.get("AROS_CONFIG") or os.path.join(os.path.expanduser("~"), ".aros", "config.json")); os.makedirs(d, exist_ok=True)
    bk = os.path.join(d, "agents_reserved.json"); t0 = time.time()
    try: lim = float(os.environ.get("AROS_AGENT_LOCK_S") or 20); lim = lim if 0 <= lim <= 25 else 20.0
    except ValueError: lim = 20.0  # 数でない値の例外で main が抜け，確かめずに起動を許していた（監査 audit20-6）
    if os.name == "nt": import msvcrt; grab = lambda fd: msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else: import fcntl; grab = lambda fd: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    with open(os.path.join(d, "agents.lock"), "a+b") as lk:  # OS の錠：落ちた処理の錠は OS が解く．ファイルは消さない
        while True:
            try: lk.seek(0); grab(lk.fileno()); break
            except OSError:
                if time.time() - t0 > lim: return "錠", 0, 0  # hook の期限 30 秒より短い
                time.sleep(0.05)
        now = time.time()
        try: res = [t for t in json.load(open(bk, encoding="utf-8")) if 0 <= now - t < HOLD_S]
        except Exception: res = []
        root = os.environ.get("AROS_TRANSCRIPTS") or os.path.join(os.path.expanduser("~"), ".claude", "projects"); n = born = 0
        for f in glob.glob(os.path.join(root, "*", "*", "subagents", "*.jsonl")):
            try:
                if os.path.getmtime(f) < now - 120: continue
                n += 1
                if not res: continue
                m = re.search(rb'"timestamp":\s*"([^"]+)"', open(f, "rb").read(262144))  # 記録の始まりの時刻：予約の後に始まったものは予約と同じ 1 本
                if m and datetime.datetime.fromisoformat(m.group(1).decode().replace("Z", "+00:00")).timestamp() >= min(res) - 1: born += 1
            except (OSError, ValueError): pass
        wait = max(0, len(res) - born); r = room()
        if n + wait >= cap: return "本数", n, wait
        if r and r[0] - wait * AGENT_GB < r[1]: return "メモリ", n, wait
        tmp = bk + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh: json.dump(sorted(res + [now])[-64:], fh)
        os.replace(tmp, bk); return None  # 錠はファイルを閉じる時に OS が解く


def main():
    sys.stdout.reconfigure(encoding="utf-8"); sys.stderr.reconfigure(encoding="utf-8")  # Claude Code は UTF-8 で読む
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    sys.stdin.read()
    if mode == "agent":
        cap = int(num(os.environ.get("AROS_MAX_AGENTS"), config().get("max_agents"), 4))
        def room():
            r = commit_free_gb(); return (r[0], max(thresholds(r[1]))) if r else None
        no = reserve(cap, room)
        if no and no[0] == "錠":
            print("資源の確認：他の会話の確認が終わらず，内部エージェントの本数を確かめられない．もう一度起動するか，この会話で直列に処理する．", file=sys.stderr); sys.exit(2)
        if no and no[0] == "本数":
            print(f"資源の上限：全テーマで動いている内部エージェントが {no[1]}，起動待ちが {no[2]}（合計の上限 {cap}．~/.aros/config.json の max_agents）．終わるのを待つか，この会話で直列に処理する．起動待ちは許可の {HOLD_S} 秒後に消える（起動が他の理由で拒否された分も）．", file=sys.stderr)
            sys.exit(2)
    r = commit_free_gb()
    if not r:
        if mode == "start": print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "[AROS 警告] メモリの余裕を測れない（メモリの見張りが働いていない）．内部エージェントの多重の起動を控える．"}}, ensure_ascii=False))
        return
    free, total = r; WARN_GB, BLOCK_GB = thresholds(total)
    if mode == "agent" and no:
        print(f"メモリの見張り：コミットの余裕 {free:.1f} GB（上限 {total:.0f} GB）が {max(WARN_GB, BLOCK_GB):.0f} GB 未満のため，内部エージェントの起動を止めた（起動待ち {no[2]} 本の分 {no[2] * AGENT_GB:.1f} GB を余裕から引いて比べる）．"
              f"PC 全体が上限に達すると全ての会話が落ちる（12/14 に発生）．この会話の中で直列に処理する．{how_audit()}", file=sys.stderr)
        sys.exit(2)
    if mode == "start" and free < WARN_GB:
        msg = (f"[メモリ逼迫] コミットの余裕 {free:.1f} GB / 上限 {total:.0f} GB（{WARN_GB:.0f} GB 未満）．上位：{top()}．"
               f"内部エージェント・重い処理・並列の試験・ブラウザの新しいタブを控え，直列に処理する．{how_audit()}"
               "メモリ不足は解消できない恒常の制約としてユーザーが決めた（12/22）：アプリを閉じてよいかをユーザーに尋ねない．")
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": msg}}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        pass
