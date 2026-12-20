"""文脈と交代の門（Claude Code の PreToolUse の hook．1 回の起動で全てを行う．標準ライブラリのみ・常駐しない）．
自然言語の指示に頼らず，次を道具の呼び出しの前で決定論的に強制する（0.5.0．査読 C01・C02・C03・C10・A03〜A06・A09・A10・X01）．
- 文脈：道具の前（PreToolUse）に，15 回に 1 回（目安の 8 割を超えたら毎回）記録の末尾から直近の文脈の大きさを測る．目安（rotate_tokens，既定 120,000）を超えたら
  交代の手順を差し込み，上限（block_tokens，既定 160,000）を超えたら，交代に要る道具（aros.py・引継ぎの書き込み・keep-running の印の削除）
  以外の呼び出しを拒否する．閾値は ~/.aros/config.json の 1 か所だけで決める（aros.py・perf_audit.py も同じ関数の値を使う）．
- 交代：aros.py rotate が置いた交代票（~/.aros/rotations/<票>.json）を見て，(1) 交代先の会話は `aros.py takeover <票>` を実行するまで
  読み取り以外を拒否，(2) 受領の後は交代元の会話の作業を拒否（二重の実行を防ぐ）．
- 停止：pause 中のテーマでは書き込み・実行を拒否する（読み取りと aros.py は通す）．
- 生存：会話ごとの最後の呼び出しの時刻・文脈を ~/.aros/ctx_guard/<会話>.json に残す（ダッシュボードの生存の確認）．
- 呼び出し元：aros.py を呼ぶシェルの命令は ~/.aros/calls/<会話>.json に記録し，aros.py が呼び出し元の会話を特定する（票の所有者の照合）．
強制の範囲は ctx_enforce（{"themes": "block", "other": "warn"} が既定．"warn" は拒否せず警告だけ）．
失敗しても作業は止めない（fail-open）が，失敗は ~/.aros/ctx_guard/errors.log に残し，次の呼び出しで知らせる．"""
import os, sys  # 速い経路は os だけで判定する（json・re の読み込みは負荷時 0.6 s．12/14 実測）．他は必要なときだけ _imp() で読む

HOME = os.path.expanduser("~")
STATE = os.environ.get("AROS_STATE_DIR") or os.path.join(HOME, ".aros")  # aros.py の STATE_DIR と同じ
D = os.path.join(STATE, "ctx_guard")
ROT_D = os.path.join(STATE, "rotations")
CALL_D = os.path.join(STATE, "calls")
CFG_P = os.environ.get("AROS_CONFIG") or os.path.join(HOME, ".aros", "config.json")
DEF_SOFT, DEF_HARD_RATIO = 120000, 4 / 3  # 120k＝200k の窓の 60 %．上限 160k は 200k の窓の自動要約（約 83 %）の手前
WRITE_TOOLS = {"Edit", "Write", "NotebookEdit", "MultiEdit"}
SHELLS = {"Bash", "PowerShell"}
READ_TOOLS = {"Read", "Glob", "Grep"}
AROS_CMD = None


def _imp():
    global json, re, glob, time, AROS_CMD
    import json, re, glob, time
    if AROS_CMD is None: AROS_CMD = _Strict(re.compile(r"^\s*(?:cd\s+(?:\"[^\"]*\"|'[^']*'|\S+)\s*&&\s*)?(?:AROS_\w+=\S+\s+)*\"?[\w:/\\. -]*py(?:thon)?[\d.]*(?:\.exe)?\"?\s+(?:-X\s+utf8\s+)?(?:\"[^\"]*aros\.py\"|'[^']*aros\.py'|[^\"'\s]*aros\.py)\s+(?:-p\s+(?:\"[^\"]*\"|'[^']*'|\S+)\s+)?([a-z-]+)"))


class _Strict:  # aros.py を直接呼ぶ 1 文だけを認める（連結・置換・別の命令の引数の中の aros.py は認めない．監査 0.5-4）
    def __init__(self, rx): self.rx = rx
    def search(self, cmd):
        rest = cmd.split("&&", 1)[1] if cmd.lstrip().startswith("cd ") and "&&" in cmd else cmd
        if any(ch in rest for ch in ";|`\n") or "$(" in rest or "&&" in rest or ">" in rest: return None
        return self.rx.search(cmd)


def cfg():
    _imp()
    try: return json.load(open(CFG_P, encoding="utf-8"))
    except Exception: return {}


def limits(C=None):
    """(目安, 上限)．全ての部品がこの値を使う（査読 C03）"""
    C = cfg() if C is None else C
    soft = int(os.environ.get("AROS_ROTATE_TOKENS") or C.get("rotate_tokens") or DEF_SOFT)
    hard = int(os.environ.get("AROS_BLOCK_TOKENS") or C.get("block_tokens") or round(soft * DEF_HARD_RATIO))
    return soft, max(hard, soft)


def ctx_of(tp):
    _imp()
    with open(tp, "rb") as f:
        f.seek(max(0, os.path.getsize(tp) - 262144)); lines = f.read().decode("utf-8", "replace").splitlines()
    for line in reversed(lines):
        if '"usage"' not in line: continue
        try: o = json.loads(line)
        except Exception: continue
        u = (o.get("message") or {}).get("usage") if o.get("type") == "assistant" and not o.get("isSidechain") else None
        if u: return (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
    return None


def theme_of(d):
    d = os.path.abspath(d or ".")
    while True:
        if os.path.isfile(os.path.join(d, ".aros", "project.json")): return d
        n = os.path.dirname(d)
        if n == d: return None
        d = n


def sid_of(j): return "".join(ch for ch in str(j.get("session_id") or "x") if ch.isalnum() or ch == "-")[:80]


def jl(p, d=None):
    try: return json.load(open(p, encoding="utf-8"))
    except Exception: return d


def js(p, o):
    os.makedirs(os.path.dirname(p), exist_ok=True); t = p + f".{os.getpid()}.tmp"
    with open(t, "w", encoding="utf-8") as f: json.dump(o, f, ensure_ascii=False)
    for i in range(20):  # Windows は読み手が開いている間の置き換えを拒否する（12/17：calls の記録で PermissionError，門が失敗）
        try: os.replace(t, p); return
        except PermissionError:
            if i == 19:
                try: os.remove(t)
                except OSError: pass
                raise
            import time; time.sleep(0.02 * (1 + i % 5))


def work_theme(j):
    """会話が作業しているテーマ：最後に呼んだ aros.py のテーマ（無ければ作業フォルダのテーマ）．
    12/15：磁気のフォルダで起動し AROS を作業していた会話に，磁気の aros.py の交代を案内した"""
    try:  # 記録は aros.py を直接呼ぶ 1 文だけから note_theme が書く（git・grep の引数の aros.py では変わらない．監査 V07-1〜3）
        t = rd(os.path.join(D, sid_of(j) + ".theme"), b"").decode("utf-8", "replace").strip()
        if t and os.path.isfile(os.path.join(t, ".aros", "project.json")): return t
    except Exception: pass
    return theme_of(j.get("cwd"))


def note_theme(j, cmd):
    """aros.py を直接呼んだ命令なら，そのスクリプトのテーマを会話の作業テーマとして記録する"""
    try:
        _imp()
        if not AROS_CMD.search(cmd): return
        m = re.search(r'(?:^|&&)\s*(?:AROS_\w+=\S+\s+)*"?[\w:/\\. -]*py(?:thon)?[\d.]*(?:\.exe)?"?\s+(?:-X\s+utf8\s+)?(?:"([^"]*aros\.py)"|(\S*aros\.py))(?=\s|$)', cmd.split("&&")[-1] if cmd.lstrip().startswith("cd ") else cmd)
        if not m: return
        p = os.path.expandvars(os.path.expanduser(m.group(1) or m.group(2)))
        if not os.path.isabs(p):
            cd = re.match(r'^\s*cd\s+(?:"([^"]*)"|\'([^\']*)\'|(\S+))\s*&&', cmd)
            base = next((g for g in cd.groups() if g), None) if cd else None
            base = base if base and os.path.isabs(base) else os.path.join(j.get("cwd") or ".", base or "")
            p = os.path.join(base, p)
        t = theme_of(os.path.dirname(p)) if os.path.isfile(p) else None
        if t: wr(os.path.join(D, sid_of(j) + ".theme"), t.encode("utf-8"))
    except Exception: pass


def how_to_rotate(th):
    home = (cfg().get("home") or "").replace("\\", "/")
    return (f"`python -X utf8 \"{th}/.aros/aros.py\" handoff \"<済み>\" \"<未解決>\" \"<次の一手>\"` の後 `python -X utf8 \"{th}/.aros/aros.py\" rotate`" if th else
            f"引継ぎ（済み・未解決・次の一手・関係ファイル）をファイルに書き，`python -X utf8 \"{home}/aros.py\" rotate-file \"<そのファイル>\"`") + "（rotate は受領まで最長 570 秒待つので，道具の timeout を 600000 ミリ秒にする）"


def advice(j, ctx=None):
    _imp()
    """目安を超えていれば交代の指示の文（超えていなければ None）．決定論的"""
    tp = j.get("transcript_path")
    if ctx is None:
        if not tp or not os.path.exists(tp) or "/subagents/" in tp.replace("\\", "/"): return None
        ctx = ctx_of(tp)
    soft, hard = limits()
    if not ctx or ctx < soft: return None
    return (f"[AROS 交代] この会話の文脈は {ctx:,} トークンで目安 {soft:,} を超えた（1 応答の消費は文脈の大きさに比例する）．"
            f"ユーザーに頼まず，今の小さな区切りで自分で交代する：{how_to_rotate(work_theme(j))}．{hard:,} を超えると交代に要る道具以外は拒否される．")


def enforce_mode(th, C):
    e = C.get("ctx_enforce") or {}
    if isinstance(e, str): return e
    return e.get("themes", "block") if th else e.get("other", "warn")


def rotations():
    _imp()
    now = time.time(); out = []
    for p in glob.glob(os.path.join(ROT_D, "*.json")):
        r = jl(p)
        if not r or not r.get("tag"): continue
        age = now - r.get("t", 0)
        if (r.get("status") == "pending" and age < 1800) or (r.get("status") == "reserved" and now - r.get("reserved_t", r.get("t", 0)) < 24 * 3600) or (r.get("status") == "accepted" and now - r.get("accepted_t", r.get("t", 0)) < 7 * 86400): out.append((p, r))
    return out


def failed_rotations(sid, within=3600):
    """この会話の直近の交代票のうち，最後の受領の後に続けて失効（交代の不成立）したものの数"""
    now = time.time(); rs = []
    for p in glob.glob(os.path.join(ROT_D, "*.json")):
        r = jl(p)
        if r and r.get("from") == sid and now - r.get("t", 0) < within: rs.append(r)
    n = 0
    for r in sorted(rs, key=lambda r: r.get("t", 0), reverse=True):
        if r.get("status") != "expired": break
        n += 1
    return n


def tag_in(tp, tag):
    """交代先の判定：会話の最初の利用者の発言（system-reminder を除く）の中に「（交代票 TAG）」の印があるか．
    12/15：記録の全文に票の名があるかで判定していたため，NOW.md の引継ぎ文に別のテーマの票の名が書かれていただけの会話が
    その票の交代先と誤認され，takeover 以外の全ての道具を拒否された"""
    _imp()
    try:
        if os.path.getsize(tp) > 8 * 2 ** 20: return False
        mark = f"交代票 {tag}）"
        with open(tp, encoding="utf-8", errors="replace") as f:
            for ln in f:
                if '"user"' not in ln: continue
                try: o = json.loads(ln)
                except ValueError: continue
                if not isinstance(o, dict) or o.get("type") != "user" or o.get("isMeta"): continue
                c = (o.get("message") or {}).get("content")
                if isinstance(c, list): c = "".join(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text")
                if not isinstance(c, str): continue
                c = re.sub(r"<system-reminder>.*?</system-reminder>", "", c, flags=re.S)
                if not c.strip(): continue
                return mark in c  # 最初の利用者の発言だけを見る
        return False
    except OSError: return False


def keep_rm(cmd):  # keep-running の印を外す命令だけ（他の命令を連結していないもの）
    _imp()
    return bool(re.search(r"keep[-_]running", cmd)) and bool(re.match(r"^\s*(rm|del|Remove-Item)\b", cmd)) and not re.search(r"[;&|`$]", cmd)


def allowed_when_blocked(tool, inp, takeover_only=False):
    _imp()
    cmd = str(inp.get("command") or "")
    if tool in SHELLS:
        m = AROS_CMD.search(cmd)
        if takeover_only: return bool(m and m.group(1) == "takeover")
        return bool(m) or keep_rm(cmd)
    if takeover_only: return tool in READ_TOOLS
    if tool in WRITE_TOOLS: return bool(re.search(r"handoff|HANDOFF|引継", str(inp.get("file_path") or "")))
    return tool in ("ExitPlanMode",)


def deny(msg):
    if _PACE: msg = msg + "\n" + _PACE.pop()
    sys.stdout.flush(); sys.stdout.buffer.write((json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": msg}}, ensure_ascii=False) + "\n").encode("utf-8")); sys.stdout.buffer.flush()


_PACE = []  # 5 時間枠の配分の知らせ：同じ呼び出しの他の門の出力（拒否・知らせ）に添えるか，最後に単独で出す（監査 票23-中3：他の門の検査を飛ばさない）


def emit(event, msg):  # 呼び出し元の標準出力の文字コードに依らず UTF-8 で書く（Claude Code は UTF-8 で読む）
    if _PACE: msg = _PACE.pop() + "\n" + msg
    sys.stdout.flush(); sys.stdout.buffer.write((json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": msg}}, ensure_ascii=False) + "\n").encode("utf-8")); sys.stdout.buffer.flush()


def rd(p, d=""):
    try:
        with open(p, "rb") as f: return f.read()
    except OSError: return d


def wr(p, b):
    try:
        with open(p, "wb") as f: f.write(b)
    except FileNotFoundError:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f: f.write(b)


def field(raw, key):  # JSON の文字列の値を json を読み込まずに取る（\\ と \" だけを戻す．日本語は UTF-8 のまま）
    k = b'"' + key + b'"'; i = raw.find(k)
    if i < 0: return ""
    i = raw.find(b'"', raw.find(b":", i + len(k)) + 1)
    if i < 0: return ""
    j = i + 1
    while True:
        j = raw.find(b'"', j)
        if j < 0: return ""
        n = 0
        while raw[j - 1 - n] == 92: n += 1
        if n % 2 == 0: break
        j += 1
    return raw[i + 1:j].replace(b'\\\\', b'\\').replace(b'\\"', b'"').decode("utf-8", "replace")


def num_after(line, key):
    i = line.find(key)
    if i < 0: return 0
    i += len(key); j = i
    while j < len(line) and line[j:j + 1] in b" ": j += 1
    k = j
    while k < len(line) and 48 <= line[k] <= 57: k += 1
    return int(line[j:k] or 0)


def ctx_fast(tp):  # 記録の末尾から直近の主管の応答の文脈の大きさ（json を使わない）
    try:
        with open(tp, "rb") as f:
            f.seek(max(0, os.path.getsize(tp) - 262144)); lines = f.read().split(b"\n")
    except OSError: return None
    for line in reversed(lines):
        if b'"usage"' not in line or b'"assistant"' not in line or b'"isSidechain":true' in line: continue
        u = line[line.find(b'"usage"'):]
        return num_after(u, b'"input_tokens":') + num_after(u, b'"cache_read_input_tokens":') + num_after(u, b'"cache_creation_input_tokens":')
    return None


def sid_b(s): return "".join(ch for ch in str(s or "x") if ch.isalnum() or ch == "-")[:80]


def limits_cached():  # (目安, 上限, テーマ内の強制, テーマ外の強制)．設定の時刻が変わったときだけ json で読み直す
    try: mt = str(int(os.path.getmtime(CFG_P)))
    except OSError: mt = "0"
    x = rd(os.path.join(D, "limits.txt")).split()
    if len(x) == 5 and x[4].decode() == mt: return int(x[0]), int(x[1]), x[2].decode(), x[3].decode()
    C = cfg(); soft, hard = limits(C); e = C.get("ctx_enforce") or {}
    mt_, mo_ = (e, e) if isinstance(e, str) else (e.get("themes", "block"), e.get("other", "warn"))
    wr(os.path.join(D, "limits.txt"), f"{soft} {hard} {mt_} {mo_} {mt}".encode()); return soft, hard, mt_, mo_


def err_new(sid):  # 門の失敗の記録が，この会話に最後に知らせた後に増えたか
    # 知らせた記録が無い会話（交代先など）には直近 10 分の失敗だけを知らせる．会話の始まる前の古い失敗で誤って警告しない
    try: return os.path.getmtime(os.path.join(D, "errors.log")) > (os.path.getmtime(os.path.join(D, sid + ".err")) if os.path.exists(os.path.join(D, sid + ".err")) else __import__('time').time() - 600)
    except OSError: return False


def fast(raw):
    """よくある呼び出しを os だけで処理する．処理し終えたら True．交代票・停止・aros.py・上限超え・警告は遅い経路へ"""
    if b"PreToolUse" not in raw or b"aros.py" in raw: return False
    if b'"agent_id"' in raw:  # 内部エージェント：主管の生存の印に触れ（監査 V06-03），交代票があれば遅い経路で交代元の拒否を確かめる
        try: wr(os.path.join(D, sid_b(field(raw, b"session_id")) + ".alive"), b"1")
        except Exception: pass
        try:
            if os.listdir(ROT_D): return False
        except OSError: pass
        return True
    try:
        if os.listdir(ROT_D): return False
    except OSError: pass
    sid = sid_b(field(raw, b"session_id")); th = theme_of(field(raw, b"cwd"))
    if th and b'"paused"' in rd(os.path.join(th, ".aros", "project.json"), b""): return False
    if err_new(sid): return False
    soft, hard, mt_, mo_ = limits_cached()
    np = os.path.join(D, sid + ".n"); n = int(rd(np, b"0") or 0) + 1; wr(np, str(n).encode())  # 回数（時刻は生存の記録）
    cp = os.path.join(D, sid + ".ctx"); ctx = int(rd(cp, b"0") or 0)
    if n % 15 == 1 or ctx >= 0.8 * soft:
        tp = field(raw, b"transcript_path")
        if tp and "/subagents/" not in tp.replace("\\", "/"):
            c2 = ctx_fast(tp)
            if c2: ctx = c2; wr(cp, str(ctx).encode())
    if ctx >= soft: return False  # 警告・拒否は遅い経路
    return True


def pre(j):
    _imp()
    sid, tool, inp = sid_of(j), j.get("tool_name") or "", j.get("tool_input") or {}
    th = theme_of(j.get("cwd")); C = cfg(); mode = enforce_mode(th, C)
    if tool in SHELLS and "aros.py" in str(inp.get("command") or ""):  # 呼び出し元の記録（aros.py が所有者の照合に使う）
        js(os.path.join(CALL_D, sid + ".json"), {"sid": sid, "cmd": str(inp.get("command"))[:65536], "t": time.time(), "cwd": j.get("cwd")})
        note_theme(j, str(inp.get("command")))
    if j.get("agent_id"):  # 内部エージェント：交代元の会話のものなら止める（監査 V06-03）．それ以外は主管の交代で止めない
        wr(os.path.join(D, sid + ".alive"), b"1")
        for p, r in rotations():
            if r.get("from") == sid and r.get("status") == "accepted": return deny(f"[AROS] 主管の会話は交代票 {r['tag']} で移った．内部エージェントも道具を使わない．")
        return
    st = jl(os.path.join(D, sid + ".json"), {}) or {}
    for p, r in rotations():  # 交代票
        if r.get("from") == sid and r.get("status") == "accepted":
            cmd = str(inp.get("command") or ""); m = AROS_CMD.search(cmd)
            ok = tool in SHELLS and ((m and m.group(1) in ("status", "now", "check", "report", "list")) or keep_rm(cmd))
            if not ok:
                return deny(f"[AROS] この会話の作業は交代票 {r['tag']} で新しい会話へ移った（{time.strftime('%H:%M', time.localtime(r.get('accepted_t', r['t'])))}）．二重の実行を防ぐため，この会話では道具を使わない．keep-running の印の削除だけは通す．")
        elif r.get("status") == "pending" and r.get("from") != sid and r["tag"] not in st.get("not_tags", []):
            tp = j.get("transcript_path") or ""
            if tag_in(tp, r["tag"]):
                if allowed_when_blocked(tool, inp, takeover_only=True): return
                return deny(f"[AROS] この会話は交代票 {r['tag']} の交代先．最初に `python -X utf8 \"{(r.get('aros') or 'aros.py')}\" takeover {r['tag']}` を実行して引継ぎを受領する（受領まで読み取り以外は拒否．パイプ・リダイレクト・; を付けない 1 文だけが通る）．")
            st.setdefault("not_tags", []).append(r["tag"]); js(os.path.join(D, sid + ".json"), st)
    if th and tool not in READ_TOOLS:  # 停止中のテーマ
        pj = jl(os.path.join(th, ".aros", "project.json"), {}) or {}
        if pj.get("state") == "paused" and mode == "block" and not (tool in SHELLS and AROS_CMD.search(str(inp.get("command") or ""))):
            return deny(f"[AROS] テーマは停止中（{pj.get('paused_why', '')}）．ユーザーが再開を指示するまで書き込み・実行をしない（再開は aros.py resume）．")
    soft, hard = limits(C)
    np = os.path.join(D, sid + ".n"); n = int(rd(np, b"0") or 0) + 1; wr(np, str(n).encode())
    cp = os.path.join(D, sid + ".ctx"); ctx = int(rd(cp, b"0") or 0); tp = j.get("transcript_path") or ""
    if (n % 15 == 1 or ctx >= 0.8 * soft) and tp and "/subagents/" not in tp.replace("\\", "/"):
        c2 = ctx_fast(tp)
        if c2: ctx = c2; wr(cp, str(ctx).encode())
    if ctx >= hard and mode == "block" and not allowed_when_blocked(tool, inp):
        rsv = [r for p, r in rotations() if r.get("from") == sid and r.get("status") == "reserved"]
        if rsv:  # 票 16：切断中の交代の予約がある会話は，予約の成立まで上限の拒否を猶予する（上限の 1.125 倍＝既定 180k まで．超えたら交代の道具と引継ぎの書き込みだけ）
            if ctx < hard * 1.125:
                if n - int(st.get("reserved_n", -99)) >= 5:
                    st["reserved_n"] = n; js(os.path.join(D, sid + ".json"), st)
                    emit("PreToolUse", f"[AROS 交代の予約中] 交代票 {rsv[0]['tag']} は画面の復帰を待つ予約．上限 {hard:,} の拒否を {int(hard * 1.125):,} まで猶予する．小さな作業に絞り，区切りごとに aros.py handoff で引継ぎを更新する．")
                return
            return deny(f"[AROS 交代の予約中・上限] 文脈 {ctx:,} トークンが猶予の上限 {int(hard * 1.125):,} を超えた．交代票 {rsv[0]['tag']} は画面の復帰で常駐の監視が実行する．aros.py handoff で引継ぎを更新し，その旨をユーザーに一行で伝えて止まる．")
        nf = failed_rotations(sid)
        # 12/15：交代が壊れたまま全ての道具を拒否すると，原因の調査も修正もできず会話が止まる（交代 5 回不成立で停止）．2 回続けて不成立なら拒否を警告に落とす
        if nf >= 2 and ctx < hard * 1.15:  # 解除は上限の 1.15 倍まで（自動要約の手前で再び拒否．監査 V10-M2）
            if n - int(st.get("broken_n", -99)) >= 5:
                st["broken_n"] = n; js(os.path.join(D, sid + ".json"), st)
                emit("PreToolUse", f"[AROS 交代の不成立] 交代が {nf} 回続けて不成立のため，上限 {hard:,} の拒否を解いた．交代の失敗の原因（失効の理由は ~/.aros/rotations の票の why）を直し，直ちに {how_to_rotate(work_theme(j))} を行う．")
            return
        return deny(f"[AROS 交代の強制] 文脈 {ctx:,} トークンが上限 {hard:,} を超えた．交代に要る道具だけを通す：{how_to_rotate(work_theme(j))}．交代が成立しない（画面の切断など）ときは，その旨をユーザーに一行で伝えて止まる．")
    msgs = []
    if ctx >= soft and n - int(st.get("warned_n", -99)) >= 5:
        m = advice(j, ctx)
        if m: msgs.append(m); st["warned_n"] = n; js(os.path.join(D, sid + ".json"), st)
    if err_new(sid):
        msgs.append(f"[AROS 警告] 文脈と交代の門が失敗した（{os.path.join(D, 'errors.log')} の末尾を見て直す．失敗の間は強制が効かない）．"); wr(os.path.join(D, sid + ".err"), b"")
    if msgs: emit("PreToolUse", " ".join(msgs))


def post(j): pre(dict(j, hook_event_name="PreToolUse"))  # 0.5.0 の初版との互換（PostToolUse は登録しない）


TITLE_TAIL = 48 * 1024  # 一覧の題は記録の末尾から読まれる（Claude Code 自身も custom-title の行を繰り返し書き足す）


def ensure_title(raw):
    """テーマの会話に，テーマの短い名前（project.json の thread_name）を custom-title として保つ（12/15 ユーザー「名前の適切な改名
    （AROS開発，研究，ライト，EMS開発など明瞭な名前に）ができていない問題を全スレッドで解決して」）．交代で新しい会話ができるたびに
    拡張の自動の題（「続きの作業」など）に戻っていた．末尾 TITLE_TAIL にこの名前の行が無いときだけ 1 行書き足す．
    PreToolUse の間は Claude Code がこの記録に書き込まないので，行の混線は起きない．内部エージェントの記録には書かない"""
    try:
        if b"PreToolUse" not in raw or b'"agent_id"' in raw: return
        th = theme_of(field(raw, b"cwd")); tp = field(raw, b"transcript_path"); sid = field(raw, b"session_id")
        if not th or not tp or not sid or "/subagents/" in tp.replace("\\", "/") or not tp.endswith(".jsonl"): return
        pj = rd(os.path.join(th, ".aros", "project.json"), b"")
        if b"thread_name" not in pj: return
        _imp(); nm = (json.loads(pj.decode("utf-8", "replace")) or {}).get("thread_name")
        if not nm or not os.path.basename(tp).startswith(sid): return
        key = ('"customTitle":' + json.dumps(nm, ensure_ascii=False)).encode("utf-8")
        with open(tp, "rb") as f:
            f.seek(0, 2); n = f.tell(); f.seek(max(0, n - TITLE_TAIL)); tail = f.read()
        if key in tail or not tail.endswith(b"\n"): return
        line = json.dumps({"type": "custom-title", "customTitle": nm, "sessionId": sid}, ensure_ascii=False, separators=(",", ":"))
        with open(tp, "ab") as f: f.write((line + "\n").encode("utf-8"))
    except Exception: pass  # 題の付与の失敗で門を止めない


def has_ja(s): return any("\u3040" <= ch <= "\u30ff" or "\u3400" <= ch <= "\u9fff" for ch in s)  # 平仮名・片仮名・漢字（全角の記号だけは数えない）


def ja_desc(raw):
    """シェルの道具の説明文（description）に日本語が無ければ拒否し，日本語で書き直させる（12/16 ユーザー「全て日本語で。ログも。
    以降、全て日本語でお願いします。AROSにもそのように改良するように言って。」．LLM の記憶に頼らず門で強制する）．拒否したら True"""
    if b"PreToolUse" not in raw or b'"description"' not in raw or os.environ.get("AROS_JA_DESC") == "0": return False
    if field(raw, b"tool_name") not in SHELLS: return False
    d = field(raw, b"description")
    if "\\u" in d:  # \uXXXX で書かれた場合
        try: _imp(); d = json.loads('"' + d + '"')
        except Exception: pass
    if not d.strip() or has_ja(d): return False
    _imp(); deny(f"[AROS 日本語] 道具の説明文（description）は日本語で書く（ユーザーの指示：全て日本語で．ログも）．今の説明文「{d[:80]}」を日本語に書き直して同じ命令を呼び直す．")
    return True


def ja_count(s): return sum(1 for ch in s if "\u3040" <= ch <= "\u30ff" or "\u3400" <= ch <= "\u9fff")


def last_reply(j):
    """最後の応答文．入力の last_assistant_message を優先し（記録の書き込みの遅れで 1 つ前を見ない．監査 V24-M1），無ければ記録の末尾から
    今の回（最後の利用者の発言より後）の応答文だけを取る．合成の応答（<synthetic>・API の失敗の文）は除く"""
    t = j.get("last_assistant_message")
    if isinstance(t, str): return t
    tp = j.get("transcript_path") or ""
    if not tp or not os.path.isfile(tp): return ""
    with open(tp, "rb") as f:
        f.seek(0, 2); n = f.tell(); f.seek(max(0, n - 400000)); lines = f.read().split(b"\n")
    for ln in reversed(lines):
        if not ln.strip(): continue
        try: e = json.loads(ln)
        except Exception: continue
        if e.get("isSidechain"): continue
        m = e.get("message") or {}; c = m.get("content")
        if e.get("type") == "user":
            if isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c): continue
            return ""  # 利用者の発言に達した：今の回に応答文は無い
        if e.get("type") != "assistant" or m.get("model") == "<synthetic>" or e.get("isApiErrorMessage"): continue
        t = "\n".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text") if isinstance(c, list) else (c if isinstance(c, str) else "")
        if t.strip(): return t
    return ""


def ja_reply(j):
    """応答を終える時（Stop），最後の応答文が日本語でなければ差し戻して日本語で書き直させる（12/16 ユーザー「全て日本語で．ログも」．
    交代・受領の直後・要約の後の報告が英語になる再発を門で止める）．符号の塊・URL・パスや識別子の形の語は数えず，英単語が 5 語以上で
    日本語の字数がそれより少ない時だけ差し戻す（パスだけの応答を誤って差し戻さず，英文に 1 字の日本語で見逃さない．監査 V24-M2）．
    keep-running の門が毎回差し戻すので stop_hook_active には頼らない（監査 V24-H1）：同じ応答文を 2 度は差し戻さず，
    10 分に 3 回までにして無限の差し戻しを防ぐ．内部エージェントは対象外．差し戻したら True"""
    if j.get("agent_id") or os.environ.get("AROS_JA_REPLY") == "0": return False
    txt = last_reply(j)
    if not txt: return False
    s = re.sub(r"```.*?```", " ", txt, flags=re.S); s = re.sub(r"`[^`\n]*`", " ", s); s = re.sub(r"https?://\S+", " ", s)
    s = " ".join(w for w in s.split() if not re.search(r"[/\\_.:=]\S", w))  # パス・ファイル名・識別子の形の語
    en, ja = len(re.findall(r"[A-Za-z]{2,}", s)), ja_count(s)  # 英単語の数と日本語の字数（日本語は 1 字が英語の 1 語ほどの情報を持つ）
    if en < 5 or ja >= en: return False
    import hashlib; h = hashlib.sha1(txt.encode("utf-8", "replace")).hexdigest()[:16]
    sp = os.path.join(D, sid_b(j.get("session_id")) + ".ja"); now_ = time.time()
    try: st = json.loads(rd(sp, b"{}") or b"{}")
    except Exception: st = {}
    hist = [x for x in st.get("t", []) if now_ - x < 600]
    if st.get("h") == h or len(hist) >= 3: return False
    os.makedirs(D, exist_ok=True); wr(sp, json.dumps({"h": h, "t": hist + [now_]}).encode("utf-8"))
    sys.stdout.flush(); sys.stdout.buffer.write((json.dumps({"decision": "block", "reason": "[AROS 日本語] 最後の応答文が日本語でない（ユーザーの指示：全て日本語で．ログも）．同じ内容を日本語で書き直して報告する．"}, ensure_ascii=False) + "\n").encode("utf-8")); sys.stdout.buffer.flush()
    return True


def _acct_other(acct):
    """今のアカウント（~/.claude.json）が印のアカウント acct と違うと確かめられたときだけ True"""
    try:
        import hashlib
        oa = (json.load(open(os.environ.get("AROS_CLAUDE_JSON") or os.path.join(HOME, ".claude.json"), encoding="utf-8")).get("oauthAccount") or {})
        return bool(oa.get("accountUuid")) and hashlib.md5(f"{oa['accountUuid']}|{oa.get('organizationUuid')}".encode()).hexdigest()[:8] != acct
    except Exception: return False


PACE_GRACE_S = 900  # 一時停止の印から区切りの引継ぎを書くまでの猶予．過ぎたら引継ぎの他を拒否する


def pace_block(raw):
    """票 23：常駐の監視が 5 時間枠の配分で置く，この会話の一時停止の印（~/.aros/pace_pause/<sid>.json）．
    段階 1（引継ぎの前・猶予の内）：道具は通し，区切りで aros.py handoff を書いて止まるよう知らせる（3 分に 1 回）．
    段階 2（引継ぎの後か猶予の後）：aros.py の handoff・status・now・takeover と keep-running の印の削除の他を拒否する．
    （12/18 ユーザー「意図的に抑えるセッションは，きれいに切れるように一旦停止する．ぶつ切りは引き継ぎ精度的にも良くない」）"""
    if b"PreToolUse" not in raw or not os.path.isdir(os.path.join(STATE, "pace_pause")): return False
    _imp(); j = json.loads(raw.decode("utf-8", "replace") or "{}")
    if j.get("hook_event_name") != "PreToolUse": return False
    sid = str(j.get("session_id") or "").lower()
    if not re.fullmatch(r"[0-9a-f-]{36}", sid): return False
    p = os.path.join(STATE, "pace_pause", sid + ".json")
    if not os.path.exists(p): return False
    m = jl(p, {}); num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    if not (isinstance(m, dict) and num(m.get("until")) and num(m.get("t")) and isinstance(m.get("acct"), str)): return False  # 壊れた印は止めない（監視が退ける）
    tn = time.time()
    if tn >= m["until"] or _acct_other(m["acct"]): return False
    tool, inp = j.get("tool_name") or "", j.get("tool_input") or {}
    cmd = str(inp.get("command") or ""); a = AROS_CMD.search(cmd)
    if tool in SHELLS and ((a and a.group(1) in ("handoff", "status", "now", "takeover", "issue", "pace-off")) or keep_rm(cmd)): return False  # pace-off の権限は aros.py が確かめる（本体のフォルダの会話だけ）
    ex = jl(os.path.join(STATE, "pace_off.json"), {}); ex = ex.get(sid) if isinstance(ex, dict) else None
    if isinstance(ex, dict) and num(ex.get("until")) and tn < ex["until"]: return False  # 管理の会話が理由を記録して解除した
    hp = os.path.join(str(m.get("cwd") or j.get("cwd") or ""), "management", "HANDOFF.md")
    try: done = os.path.getmtime(hp) > m["t"]
    except OSError: done = False
    until = time.strftime("%H:%M", time.localtime(m["until"]))
    how = ("aros.py handoff で済み・未解決・次の一手・判断を書き，keep-running の印を外して" if os.path.exists(hp)
           else "今の状態と次の一手を応答に短くまとめ，keep-running の印を外して")
    if done or tn - m["t"] > PACE_GRACE_S:
        deny(f"[AROS 5 時間枠の配分] この会話は解除（{until}）まで一時停止中．"
             + ("引継ぎは書けている．" if done else f"猶予を過ぎたので，{how}止まる．") + f"{until} の後に常駐の監視が「続き」を送る．その旨をユーザーに一行で伝えて止まる．")
        return True
    told = p[:-5] + ".told"
    try:
        if tn - os.path.getmtime(told) < 180: return False
    except OSError: pass
    try: open(told, "w").close()
    except OSError: pass
    _PACE.append(f"[AROS 5 時間枠の配分] 5 時間枠を解除（{until}）の直前まで使い切るため，常駐の監視がこの会話を一時停止の対象にした（見込み {m.get('proj', '?')}%＞目標 {m.get('target', '?')}%）．"
         f"今の作業を小さな区切りまで進め（{int((PACE_GRACE_S - (tn - m['t'])) / 60)} 分以内），{how}止まる．{until} の後に常駐の監視が「続き」を送る．")
    return False


def quota_block(raw):
    """票 18：常駐の監視が置く 5 時間枠の停止の印（~/.aros/quota_stop.json）があれば，引継ぎの記録と keep-running の印の削除の他は全ての道具を拒否する．
    （12/17 ユーザー「このアカウントでは絶対に 5h 上限 80% を超過しないように．80% に達したら問答無用で全スレッドの活動を止め」）"""
    qs = os.path.join(STATE, "quota_stop.json")
    if b"PreToolUse" not in raw or not os.path.exists(qs): return False
    _imp(); q = jl(qs, {})
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    if not (isinstance(q, dict) and isinstance(q.get("acct"), str) and num(q.get("until"))):  # 壊れた印（監査 bef3463-3）：監視が退けて測り直すまでは止め，
        q = q if isinstance(q, dict) else {}  # 監視が死んで 10 分たっても残っていれば通す（永久の拒否にしない）
        try:
            if time.time() - os.path.getmtime(qs) > 600: return False
        except OSError: return False
    if num(q.get("until")) and time.time() >= q["until"]: return False  # 期限切れ：監視が外すまでの間は通す
    if isinstance(q.get("acct"), str) and _acct_other(q["acct"]): return False  # 別のアカウントへ替わった後の古い印は通す（監視が止まっていても新しいアカウントを止めない．監査 bef3463-3）
    j = json.loads(raw.decode("utf-8", "replace") or "{}")
    if j.get("hook_event_name") != "PreToolUse": return False
    tool, inp = j.get("tool_name") or "", j.get("tool_input") or {}
    cmd = str(inp.get("command") or ""); m = AROS_CMD.search(cmd)
    if tool in SHELLS and ((m and m.group(1) in ("handoff", "status", "now", "takeover", "issue", "pace-off")) or keep_rm(cmd)): return False
    until = time.strftime("%m/%d %H:%M", time.localtime(q["until"])) if q.get("until") else "?"
    wk = "週" if q.get("kind") == "week" else "5 時間枠"
    deny(f"[AROS {wk}の停止] このアカウントの{wk}の使用率が推定 {q.get('pct', '?')}% に達した（ユーザーの規則：アカウントごとの閾値で全スレッドの活動を止める）．"
         f"道具は aros.py の handoff・status・now・issue（不具合の届け出）と keep-running の印の削除だけを通す．枠の解放（{until} ごろ）か別のアカウントへの切り替えで常駐の監視が「続き」を送るので，その旨をユーザーに一行で伝えて止まる．")
    return True


def main():
    try: _main()
    finally:
        if _PACE: emit("PreToolUse", _PACE.pop())


def _main():
    raw = sys.stdin.buffer.read()
    if quota_block(raw): return
    if pace_block(raw): return
    if b'"Stop"' in raw:  # 事象の名前は JSON を読んで決める（応答文に PreToolUse の語があっても取りこぼさない．監査 V24-H2）
        _imp(); j = json.loads(raw.decode("utf-8", "replace") or "{}")
        if j.get("hook_event_name") == "Stop": ja_reply(j); return
    ensure_title(raw)
    if ja_desc(raw): return
    if fast(raw): return
    _imp(); j = json.loads(raw.decode("utf-8", "replace") or "{}"); ev = j.get("hook_event_name") or "PreToolUse"
    if ev in ("PreToolUse", "PostToolUse"): pre(j)
    elif ev == "UserPromptSubmit":
        m = advice(j)
        if m: emit(ev, m)


if __name__ == "__main__":
    try: main()
    except Exception as e:
        try:
            import time; os.makedirs(D, exist_ok=True)
            with open(os.path.join(D, "errors.log"), "a", encoding="utf-8") as f: f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {type(e).__name__}: {e}\n")
        except Exception: pass
