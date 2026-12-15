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
    if AROS_CMD is None: AROS_CMD = _Strict(re.compile(r"^\s*(?:cd\s+(?:\"[^\"]*\"|'[^']*'|\S+)\s*&&\s*)?(?:AROS_\w+=\S+\s+)*\"?[\w:/\\. -]*py(?:thon)?[\d.]*(?:\.exe)?\"?\s+(?:-X\s+utf8\s+)?\"?[^\"\s]*aros\.py\"?\s+(?:-p\s+(?:\"[^\"]*\"|'[^']*'|\S+)\s+)?([a-z-]+)"))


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
    os.replace(t, p)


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
            f"引継ぎ（済み・未解決・次の一手・関係ファイル）をファイルに書き，`python -X utf8 \"{home}/aros.py\" rotate-file \"<そのファイル>\"`")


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
        if (r.get("status") == "pending" and age < 1800) or (r.get("status") == "accepted" and now - r.get("accepted_t", r.get("t", 0)) < 7 * 86400): out.append((p, r))
    return out


def tag_in(tp, tag):
    try:
        if os.path.getsize(tp) > 8 * 2 ** 20: return False
        with open(tp, encoding="utf-8", errors="replace") as f: return tag in f.read()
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
    sys.stdout.flush(); sys.stdout.buffer.write((json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": msg}}, ensure_ascii=False) + "\n").encode("utf-8")); sys.stdout.buffer.flush()


def emit(event, msg):  # 呼び出し元の標準出力の文字コードに依らず UTF-8 で書く（Claude Code は UTF-8 で読む）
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
    try: return os.path.getmtime(os.path.join(D, "errors.log")) > (os.path.getmtime(os.path.join(D, sid + ".err")) if os.path.exists(os.path.join(D, sid + ".err")) else 0)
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
        return deny(f"[AROS 交代の強制] 文脈 {ctx:,} トークンが上限 {hard:,} を超えた．交代に要る道具だけを通す：{how_to_rotate(work_theme(j))}．交代が成立しない（画面の切断など）ときは，その旨をユーザーに一行で伝えて止まる．")
    msgs = []
    if ctx >= soft and n - int(st.get("warned_n", -99)) >= 5:
        m = advice(j, ctx)
        if m: msgs.append(m); st["warned_n"] = n; js(os.path.join(D, sid + ".json"), st)
    if err_new(sid):
        msgs.append(f"[AROS 警告] 文脈と交代の門が失敗した（{os.path.join(D, 'errors.log')} の末尾を見て直す．失敗の間は強制が効かない）．"); wr(os.path.join(D, sid + ".err"), b"")
    if msgs: emit("PreToolUse", " ".join(msgs))


def post(j): pre(dict(j, hook_event_name="PreToolUse"))  # 0.5.0 の初版との互換（PostToolUse は登録しない）


def main():
    raw = sys.stdin.buffer.read()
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
