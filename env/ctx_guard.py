"""文脈と交代の門（Claude Code の PreToolUse の hook．1 回の起動で全てを行う．標準ライブラリのみ・常駐しない）．
自然言語の指示に頼らず，次を道具の呼び出しの前で決定論的に強制する（0.5.0．査読 C01・C02・C03・C10・A03〜A06・A09・A10・X01）．
- 文脈：道具の前（PreToolUse）に毎回，記録の末尾から直近の文脈の大きさを測る．目安（rotate_tokens，既定 180,000）を超えたら
  交代の手順を差し込み，上限（block_tokens，既定 225,000）を超えたら，交代に要る道具（aros.py・引継ぎの書き込み・keep-running の印の削除）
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
DEF_SOFT, DEF_HARD = 180000, 225000  # 目安は Opus 5.6 の実測 153 組で，復元 5 回と 0 回の両方の費用の中央値が最小の 2 % 以内に収まる最大の点（env/rotate_optimum.py の best，evals/data/rotate_pairs_20261225.json）．上限までの幅 4.5 万は，目安を超えてから引き継ぐまでの伸びの 90 % 点（41,534）以上
W200 = (130000, 160000)  # 200k の窓（CLAUDE_CODE_DISABLE_1M_CONTEXT）の (目安, 上限)：自動要約（約 83 %）の手前
WRITE_TOOLS = {"Edit", "Write", "NotebookEdit", "MultiEdit"}
SHELLS = {"Bash", "PowerShell"}
READ_TOOLS = {"Read", "Glob", "Grep"}
AROS_CMD = None


def _imp():
    global json, re, glob, time, AROS_CMD
    import json, re, glob, time
    if AROS_CMD is None: AROS_CMD = _Strict()


class _Strict:  # aros.py を直接呼ぶ 1 文だけを認める（前の cd は可．連結・置換・別の命令の引数の中の aros.py は認めない．監査 0.5-4）
    def search(self, cmd, tool=None):
        ps = _parts(cmd, tool); hit = [m for k, m in ps or [] if k == "aros"]
        return hit[0] if len(hit) == 1 and all(k in ("aros", "cd") for k, _ in ps) else None


def _split(c, esc):
    """引用の外の ;・&&・改行（復帰文字だけも）で文に分け，[(原文, 引用を Q に替えた文)] を返す．読み方が決まらない形（閉じない引用，二重引用符の中の置換，\\"・$"・@" で始まる引用）は None．
    esc：二重引用符の中の \\" を続きと読む（bash）か，終わりと読む（PowerShell）か"""
    out, a, b, i = [], [], [], 0
    while i < len(c):
        ch = c[i]
        if ch in "\"'":
            if i and c[i - 1] in "\\$@": return None
            j = i + 1
            while j < len(c) and c[j] != ch: j += 2 if ch == '"' and esc and c[j] == "\\" else 1
            if j >= len(c) or ch == '"' and ("`" in c[i:j] or "$(" in c[i:j]): return None
            a.append(c[i:j + 1]); b.append("Q"); i = j + 1; continue
        w = 2 if c[i:i + 2] == "&&" else 1 if ch in ";\n\r" else 0  # PowerShell は復帰文字だけでも改行と読む
        if w: out.append(("".join(a), "".join(b))); a, b = [], []; i += w; continue
        a.append(ch); b.append(ch); i += 1
    return out + [("".join(a), "".join(b))]


_ARG = r"""(?:"[^"]*"|'[^']*'|[^\s"']+)"""
_TAIL = (r"""(?<!\s)(?:\s*(?:2>&1|2?>\s*(?:/dev/null|\$null)|\|\s*(?:tail|head|Select-Object)(?:\s+-\w*)?(?:\s+\d+)?|\|\s*Out-(?:Null|String|Host)"""
         r"""|\|\s*grep\s+-c\s+(?:"[^"]*"|'[^']*'|[\w-]+)))+\s*$""")  # 表示を減らす・捨てるだけの後置き
_AROS = (r"""(?:&\s+)?(?:timeout\s+\d+\s+)?(?:AROS_\w+=\S+\s+)*(?:"(?:[^"]*[/\\])?py(?:thon)?[\d.]*(?:\.exe)?"|(?:[^\s"']*[/\\])?py(?:thon)?[\d.]*(?:\.exe)?)\s+(?:-X\s+utf8\s+)?"""
         r"""(?:"(?:[^"]*[/\\])?aros\.py"|'(?:[^']*[/\\])?aros\.py'|(?:[^"'\s]*[/\\])?aros\.py)\s+(?:-p\s+%s\s+)?([a-z-]+)(?=\s|$)""" % _ARG)


def _joined(cmd, tool):
    """Bash の行継続（奇数個の \\ と改行）を取り除く．シェルと同じく何も挟まない（監査 32-1：空白に替えると，"$\\<改行>(…)" の置換を見落として許可した）．PowerShell では改行が文を終える"""
    return re.sub(r"(?<!\\)((?:\\\\)*)\\\n", r"\1", cmd) if tool == "Bash" else cmd


def _parts(cmd, tool=None):
    """命令が aros.py の呼び出し・cd・表示だけの文・続行の印（keep-running）の操作だけでできていれば [(種類, 一致)]，他の命令を含むか読み方が決まらなければ None．
    （12/25 の計測：門の拒否 1,398 件の多くは，受領に「印を置く」・| tail，印の削除に「; Test-Path」を続けただけの命令だった）"""
    _imp()
    cmd = _joined(cmd, tool)  # 行継続だけは続きと読む（記録 1,324 件中 15 件が使う）
    if re.search("[\u2018-\u201f]", cmd) and re.search(r"[;|`\n>&(]", cmd): return None  # PowerShell は曲がった引用符も引用符と読む
    res = []
    for esc in ((True,) if tool == "Bash" else (False,) if tool == "PowerShell" else (True, False) if '\\"' in cmd else (True,)):  # 道具が分かればそのシェルの読みだけで決める（監査 30-2：引用の中の \\" を含む Bash の handoff・issue を拒否していた）
        ss = _split(cmd, esc); out = []
        if ss is None: return None
        for a, b in ss:
            a, b = re.sub(_TAIL, "", a).strip(), re.sub(_TAIL, "", b.replace("Q", '"Q"')).strip()
            if not a: continue
            if any(ch in re.sub(r"^&\s+", "", b) for ch in "|`><&(){}") or re.search(r"(?:^|\s)#", b): return None
            m = re.match(_AROS, a); k = "aros" if m else None
            if not m:
                m = re.match(rf"(?:cd|Set-Location)\s+{_ARG}$", a); k = "cd" if m else None
            if not m:
                m = re.match(r"(?:echo|Write-Output)\s|(?:date|Get-Date)$", a); k = "show" if m else None
            if not m: k = _keep_op(a)
            if not k: return None
            out.append((k, m))
        res.append(out)
    return res[0] if [k + (m.group(1) if k == "aros" else "") for k, m in res[0]] == [k + (m.group(1) if k == "aros" else "") for k, m in res[-1]] else None


def _is_val(prev, x):
    """x が引数名 prev（小文字）の値の語か．PowerShell は引数名を一意に決まる所まで略せる（-ErrorA・-It）ので前方一致で見る（監査 31-5）"""
    x = x.lower()
    if x in ("silentlycontinue", "stop", "continue", "ignore"):
        return prev in ("-ea", "-wa", "-infa") or any(prev.startswith(n[:-5]) and n.startswith(prev) for n in ("-erroraction", "-warningaction", "-informationaction"))
    return x in ("file", "directory") and (prev == "-type" or prev.startswith("-it") and "-itemtype".startswith(prev))


def _keep_op(a):
    """続行の印だけを相手にする文の種類：keep-rm（外す）・keep-set（置く）・show（見る）．印でないパスが 1 つでもあれば None"""
    m = re.match(r"(rm|del|Remove-Item|touch|mkdir|New-Item|Test-Path|ls)\s+(.*)$", a, re.S)
    if not m: return None
    ps = []; prev = ""
    for x in re.findall(_ARG, m.group(2)):
        opt = re.match(r"-[\w-]+(?::\$(?:true|false))?$", x)
        if not opt and not _is_val(prev, x): ps.append(x.strip("\"'"))  # 値の語は対応する引数名の直後だけ読み飛ばす（監査 30-7：rm -r Directory keep-running が印だけの削除として通った）
        prev = x.lower() if opt else ""
    v = m.group(1); f = r"(?:keep_running[/\\][\w-][\w.-]*|(?:^|[/\\])keep-running)$"; d = r"keep_running[/\\]?$"
    if not ps or any(re.search(r"[,*?\[\]$]", p) for p in ps): return None  # 変数は中身が分からない（旧版と同じく認めない）
    if v in ("rm", "del", "Remove-Item"): return "keep-rm" if all(re.search(f, p) for p in ps) else None
    if not all(re.search(f, p) or re.search(d, p) for p in ps): return None
    return "show" if v in ("Test-Path", "ls") else "keep-set"


def only_sh(tool, inp, *ok):
    """シェルの命令が only に合うか"""
    return tool in SHELLS and only(str(inp.get("command") or ""), *ok, tool=tool)


def only(cmd, *ok, tool=None):
    """命令が aros.py の ok の命令（空なら全て）と，続行の印の操作（ok に keep-rm・keep-set があるか空のとき）だけなら True"""
    ks = {m.group(1) if k == "aros" else k for k, m in _parts(cmd, tool) or [] if k not in ("cd", "show")}
    return bool(ks) and (not ok or ks <= set(ok))


def _jr(p):
    """JSON を読む．Windows は置き換えの最中の読み取りを PermissionError で拒否するので，約 0.5 秒まで読み直す（aros.py の jload と同じ．12/30 届け出 09ef8ce6）．拒否のまま既定の値へ倒すと，門が設定や会話の登録を無いものとして誤って判定する"""
    _imp()
    for i in range(11):
        try:
            with open(p, encoding="utf-8") as f: return json.load(f)
        except PermissionError:
            if i == 10 or os.path.isdir(p): raise
            time.sleep(0.05)


def cfg():
    _imp()
    try: return _jr(CFG_P)
    except Exception: return {}


def defs():
    """(目安, 上限) の既定．100 万の窓が標準のモデルは 40 万の手前で自動要約するので 18 万・22.5 万，200k の窓に戻した環境では従来の 13 万・16 万"""
    return W200 if str(os.environ.get("CLAUDE_CODE_DISABLE_1M_CONTEXT") or "").strip().lower() in ("1", "true", "yes", "on") else (DEF_SOFT, DEF_HARD)


def hard_of(soft):  # 上限の既定：目安が 16 万未満なら 4/3 倍で 16 万まで（200k の窓を守る）．16 万以上は 1.25 倍（18 万 → 22.5 万．16 万の所の段差は残す）
    return min(round(soft * 4 / 3), W200[1]) if soft < W200[1] else round(soft * 1.25)


def first_num(default, bad, **vs):
    """vs のうち最初の 1 以上の有限の数（aros.py の _first_num(…, 1, …) と同じ値）．真偽と，数でない値・1 未満の値は飛ばし，名と値を bad に足す：例外にすると，交代の催促と上限の拒否が全ての会話で止まる（監査 audit24-4）"""
    for k, v in vs.items():
        if not v: continue
        try: x = float("nan") if isinstance(v, bool) else float(v)
        except (TypeError, ValueError, OverflowError): x = float("nan")
        if 1 <= x < float("inf"): return x
        bad.append(f"{k}={str(v)[:40]!r}")
    return default


def limits(C=None, bad=None):
    """(目安, 上限)．全ての部品がこの値を使う（査読 C03）．bad：数でない設定を足す一覧"""
    C = cfg() if C is None else C; bad = [] if bad is None else bad
    soft = int(first_num(defs()[0], bad, AROS_ROTATE_TOKENS=os.environ.get("AROS_ROTATE_TOKENS"), rotate_tokens=C.get("rotate_tokens")))
    hard = int(first_num(hard_of(soft), bad, AROS_BLOCK_TOKENS=os.environ.get("AROS_BLOCK_TOKENS"), block_tokens=C.get("block_tokens")))
    if hard <= soft and not first_num(0, [], a=os.environ.get("AROS_ROTATE_TOKENS"), b=C.get("rotate_tokens")): soft = max(1, round(hard * 0.8))  # 上限だけを下げた設定：目安も下げる（監査 30-3：目安と上限が同じ値になり，交代の準備の余地が消えた）
    return soft, max(hard, soft)


SPANS = (262144, 4194304, 33554432)  # 記録の末尾を読む幅：長い 1 行（大きな出力）が末尾にあって応答が見つからない時だけ広げる（チャットの査読 A16-H06）


def ctx_of(tp):
    """記録の末尾から直近の主管の応答の文脈の大きさ（json で読む側．門の速い経路は ctx_fast）"""
    _imp(); size = os.path.getsize(tp)
    for span in SPANS:
        with open(tp, "rb") as f: f.seek(max(0, size - span)); lines = f.read().split(b"\n")  # splitlines は本文の中の U+2028 などでも切る
        for line in reversed(lines[1:] if size > span else lines):
            if b'"usage"' not in line: continue
            try: o = json.loads(line.decode("utf-8", "replace"))
            except Exception: continue
            u = (o.get("message") or {}).get("usage") if isinstance(o, dict) and o.get("type") == "assistant" and not o.get("isSidechain") else None
            v = sum(u.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")) if u else 0
            if v: return v  # 0 は API の誤りの代わりに置かれた応答：文脈の大きさではない（12/24 実測：直近の会話 25 本のうち 7 本が 0 を返した）
        if span >= size: return None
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
    try: return _jr(p)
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


def note_theme(j, cmd, tool=None):
    """aros.py を直接呼んだ命令なら，そのスクリプトのテーマを会話の作業テーマとして記録する"""
    try:
        _imp()
        cmd = _joined(cmd, tool)  # 判定と同じ読みで場所も探す（監査 32-3：スクリプトのパスより前の行継続で記録しなかった）
        if not AROS_CMD.search(cmd, tool): return  # 道具の読みで判定する（監査 31-6：引用の中の \\" を含む Bash の handoff で記録が更新されなかった）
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


def enforce_modes(C, bad=None):
    """(テーマ内の強制, テーマ外の強制)．block・warn・off 以外の値は既定に替え，名と値を bad に足す（監査 audit25：誤字の値は拒否も警告もしない門になり，写しも毎回作り直された）"""
    e = C.get("ctx_enforce"); bad = [] if bad is None else bad
    if e and not isinstance(e, (str, dict)): bad.append(f"ctx_enforce={str(e)[:40]!r}")
    if not e or not isinstance(e, (str, dict)): e = {}
    out = []
    for k, dflt in (("themes", "block"), ("other", "warn")):
        v = e if isinstance(e, str) else e.get(k, dflt)
        if not (isinstance(v, str) and v in ("block", "warn", "off")):
            m = f"ctx_enforce{'' if isinstance(e, str) else '.' + k}={str(v)[:40]!r}"
            if m not in bad: bad.append(m)
            v = dflt
        out.append(v)
    return out[0], out[1]


def enforce_mode(th, C): return enforce_modes(C)[0 if th else 1]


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


def allowed_when_blocked(tool, inp, takeover_only=False):
    _imp()
    cmd = str(inp.get("command") or "")
    if tool in SHELLS:
        return only_sh(tool, inp, "takeover", "issue", "keep-rm", "keep-set") if takeover_only else only_sh(tool, inp)  # 受領できない時の届け出を止めない
    if takeover_only: return tool in READ_TOOLS
    if tool in WRITE_TOOLS: return bool(re.search(r"handoff|HANDOFF|引継", str(inp.get("file_path") or "")))
    return tool == "ExitPlanMode" or tidy_tool(tool, inp)  # 交代の前に自分の背景の処理と定時の合図を止めるのは後片付け


TIDY = ("TaskStop", "CronDelete", "CronList")


def tidy_tool(tool, inp):
    """後片付けの道具か：背景の処理の停止，定時の合図の一覧と削除，それらの定義だけの読み込み，/loop の終了．
    2027-01-02：交代した会話が CronDelete を拒否され，30 分ごとの合図が届き続けて利用枠を使った（届け出 dba272ee・bfc86409）"""
    if tool == "ToolSearch":  # CronDelete などは定義を読み込むまで呼べない
        m = re.fullmatch(r"\s*select:([\w\s,]+)", str(inp.get("query") or "")); q = [x.strip() for x in m.group(1).split(",")] if m else []
        return bool(q) and all(x in TIDY + ("ScheduleWakeup",) for x in q)
    return tool in TIDY or tool == "ScheduleWakeup" and inp.get("stop") is True


_RAW = b""


def log_deny(msg):
    """拒否を 1 行ずつ残す（強すぎる制限を数で見つける．12/25）．命令・パスの中身は書かず，道具の名前と命令の形だけ．1 MB で 1 世代だけ残して替える"""
    try:
        if not _RAW: return
        _imp(); j = json.loads(_RAW.decode("utf-8", "replace")); c = str((j.get("tool_input") or {}).get("command") or ""); p = os.path.join(D, "deny.jsonl")
        m = re.match(r"\[AROS\s*([^\]]*)\]\s*(.{0,24})", msg, re.S); v = re.search(r"aros\.py[\"']?\s+(?:-p\s+\S+\s+)?([a-z-]+)", c)
        os.makedirs(D, exist_ok=True)
        try:
            if os.path.getsize(p) > 1_000_000: os.replace(p, p[:-6] + ".1.jsonl")
        except OSError: pass
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "sid": sid_of(j), "agent": bool(j.get("agent_id")), "kind": (m.group(1) or m.group(2)) if m else msg[:24], "tool": j.get("tool_name"),
                                "aros": v.group(1) if v else None, "form": "".join(x for x in ("&&", ";", "|", ">", "\n", "$") if x in c)}, ensure_ascii=False) + "\n")
    except Exception: pass


def deny(msg):
    log_deny(msg)
    if _PACE: msg = msg + "\n" + _PACE.pop()
    sys.stdout.flush(); sys.stdout.buffer.write((json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": msg}}, ensure_ascii=False) + "\n").encode("utf-8")); sys.stdout.buffer.flush()


_PACE = []  # 5 時間枠の配分の知らせ：同じ呼び出しの他の門の出力（拒否・知らせ）に添えるか，最後に単独で出す（監査 票23-中3：他の門の検査を飛ばさない）


def emit(event, msg):  # 呼び出し元の標準出力の文字コードに依らず UTF-8 で書く（Claude Code は UTF-8 で読む）
    if _PACE: msg = _PACE.pop() + "\n" + msg
    sys.stdout.flush(); sys.stdout.buffer.write((json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": msg}}, ensure_ascii=False) + "\n").encode("utf-8")); sys.stdout.buffer.flush()


def paused_q(th):
    """停止中のテーマか．在るのに読めない（置き換えの最中）時も True を返し，遅い経路で確かめる（12/30 監査：読めないと素通しになった）"""
    p = os.path.join(th, ".aros", "project.json"); b = rd(p, None)
    return os.path.exists(p) if b is None else b'"paused"' in b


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
    try: size = os.path.getsize(tp)
    except OSError: return None
    for span in SPANS:
        try:
            with open(tp, "rb") as f: f.seek(max(0, size - span)); lines = f.read().split(b"\n")
        except OSError: return None
        for line in reversed(lines[1:] if size > span else lines):  # 途中から読んだ最初の行は欠けている
            if b'"type":"assistant"' not in line or b'"isSidechain":true' in line: continue  # 文字列の中の引用符は \\" と書かれるので，行の構造としての型だけに当たる
            k = line.rfind(b'"usage":{')
            if k < 0: continue
            u = line[k:]; v = num_after(u, b'"input_tokens":') + num_after(u, b'"cache_read_input_tokens":') + num_after(u, b'"cache_creation_input_tokens":')
            if v: return v  # 0 は API の誤りの代わりに置かれた応答：文脈の大きさではない
        if span >= size: return None
    return None


def sid_b(s): return "".join(ch for ch in str(s or "x") if ch.isalnum() or ch == "-")[:80]


def limits_cached():  # (目安, 上限, テーマ内の強制, テーマ外の強制)．鍵（既定値・環境変数・設定の時刻と大きさ）が変わったときだけ json で読み直す
    # 鍵は門の時刻でなく既定値そのもの：同じ秒の更新を見落とさず，同じ既定の写しが複数あっても無効化し合わない（監査 694be1d の 4）
    try: s = os.stat(CFG_P); mt = f"{s.st_mtime_ns}-{s.st_size}"
    except OSError: mt = "0"
    # 鍵の版 k2 と設定のパス：同じ大きさ・時刻の別の設定（AROS_CONFIG の切り替え）で古い写しを返さない（監査 t27b の 1）
    # 空白を消すと「a b」と「ab」が同じ鍵になるので，可逆の符号（% → %25，空白類 → %XX）で写しの 1 語に収める（監査 t27c の 2）
    # 符号は UTF-8 の各バイトを %XX にする（ord の %02X では U+2000 が「%2000」となり，空白＋「00」と衝突する．監査 t27d の中 1）
    enc = lambda v: "".join("".join("%%%02X" % b for b in ch.encode("utf-8")) if ch == "%" or ch.isspace() else ch for ch in str(v))
    # 既定・設定が同じでも limits() の計算を変えたら，この版を上げる（監査 31-1：上げなかったので，旧版の写しが残る PC に直しが届かなかった）
    key = "|".join(enc(v) for v in ["k7", os.path.abspath(CFG_P), *defs(), os.environ.get("AROS_ROTATE_TOKENS") or "", os.environ.get("AROS_BLOCK_TOKENS") or "", mt])
    lp = os.path.join(D, "limits.txt")
    try:
        a, b, m1, m2, k = rd(lp, b"").decode("utf-8").split()
        if k == key and 0 < int(a) <= int(b) and {m1, m2} <= {"block", "warn", "off"}: return int(a), int(b), m1, m2
    except ValueError: pass  # 壊れた写し・旧い形は計算し直す（UnicodeDecodeError を含む）
    C = cfg(); bad = []; soft, hard = limits(C, bad); mt_, mo_ = enforce_modes(C, bad)
    t = lp + f".{os.getpid()}.tmp"
    try:
        wr(t, f"{soft} {hard} {mt_} {mo_} {key}".encode()); os.replace(t, lp)  # 途中の内容を他の門に読ませない
        if bad:  # 設定が変わった時に 1 回だけ残す（毎回ここへは来ない）．次の呼び出しで会話に知らせる
            with open(os.path.join(D, "errors.log"), "a", encoding="utf-8") as f: f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {BAD_SET}：{', '.join(bad)}\n")
    except OSError:  # 読み手が開いている間の置き換えの拒否：写しは速さのためだけなので，次の呼び出しに任せる
        try: os.remove(t)
        except OSError: pass
    return soft, hard, mt_, mo_


BAD_SET = "設定の値の誤りを飛ばして既定を使う"


def err_msg(sid):
    """前回の知らせより後の失敗の記録から，知らせる文を作る．設定の値の誤りだけなら強制は既定の値で効いているので，門の失敗と書かない"""
    _imp(); p = os.path.join(D, "errors.log"); e = os.path.join(D, sid + ".err")
    since = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(os.path.getmtime(e) if os.path.exists(e) else time.time() - 600))
    new = [x for x in rd(p, b"").decode("utf-8", "replace").splitlines()[-200:] if x[:19] >= since]
    if new and all(BAD_SET in x for x in new): return f"[AROS 警告] 設定の値の誤り（{new[-1][20:][:300]}）．既定の値で強制は効いている．~/.aros/config.json か環境変数の値を直す．"
    return f"[AROS 警告] 文脈と交代の門が失敗した（{p} の末尾を見て直す．失敗の間は強制が効かない）．"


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
        th = theme_of(field(raw, b"cwd"))
        return not (th and paused_q(th))  # 停止中のテーマでは内部エージェントの書き込みも遅い経路で拒否する（チャットの査読 A16-H04）
    try:
        if os.listdir(ROT_D): return False
    except OSError: pass
    sid = sid_b(field(raw, b"session_id")); th = theme_of(field(raw, b"cwd"))
    if th and paused_q(th): return False
    if err_new(sid): return False
    soft, hard, mt_, mo_ = limits_cached()
    np = os.path.join(D, sid + ".n"); n = int(rd(np, b"0") or 0) + 1; wr(np, str(n).encode())  # 回数（時刻は生存の記録）
    cp = os.path.join(D, sid + ".ctx"); ctx = int(rd(cp, b"0") or 0)
    tp = field(raw, b"transcript_path")  # 毎回測る（1 回 0.8 ms）：15 回に 1 回では，大きな読み込みが続くと目安を 2.8 万超えてから初めて知らせた（12/25 実測 158,217）
    if tp and "/subagents/" not in tp.replace("\\", "/"):
        c2 = ctx_fast(tp)
        if c2 and c2 != ctx: ctx = c2; wr(cp, str(ctx).encode())
    if ctx >= soft: return False  # 警告・拒否は遅い経路
    return True


def paused_why(th, tool, inp, mode):
    """停止中のテーマで拒否する道具なら理由，通すなら None（主管と内部エージェントで同じ判定を使う．チャットの査読 A16-H04）"""
    if not th or tool in READ_TOOLS or tidy_tool(tool, inp) or mode != "block": return None  # 後片付けは停止中も通す：止めたテーマへ定時の合図が届き続けた（監査 3-低4）
    try: pj = _jr(os.path.join(th, ".aros", "project.json"))
    except (FileNotFoundError, NotADirectoryError, ValueError): pj = {}  # 不在・書式の破損では，直す道具を締め出さない
    except Exception:  # 在るのに読めない時に通さない（票 56）
        return None if only_sh(tool, inp) else "[AROS] テーマの状態（.aros/project.json）を読めず，停止中かどうかを確かめられない．同じ道具をもう一度実行する．続くなら `aros.py status` で確かめる．"
    pj = pj if isinstance(pj, dict) else {}
    if pj.get("state") != "paused" or only_sh(tool, inp): return None
    return f"[AROS] テーマは停止中（{pj.get('paused_why', '')}）．ユーザーが再開を指示するまで書き込み・実行をしない（再開は aros.py resume）．"


def _proc_ctime(pid):
    """処理 pid の作成の時刻（FILETIME）．権限で開けない処理も，処理の一覧（NtQuerySystemInformation）から読む．分からなければ None．
    門は site-packages を読まない形（python -I -S）で動くので psutil は使えない（監査 0.5.18 の再監査の中1）"""
    import ctypes
    try:
        f = ctypes.WinDLL("ntdll").NtQuerySystemInformation; size = 1 << 20; got = ctypes.c_ulong()
        if ctypes.sizeof(ctypes.c_void_p) != 8: return None  # 下の位置は 64 ビット版の配置
        for _ in range(6):
            buf = ctypes.create_string_buffer(size); rc = f(5, buf, ctypes.c_ulong(size), ctypes.byref(got)) & 0xFFFFFFFF
            if rc != 0xC0000004: break  # 0xC0000004＝置き場が小さい
            size = max(size * 2, got.value + 65536)
        if rc: return None
        p = 0
        while p + 88 <= size:
            if int.from_bytes(buf[p + 80:p + 88], "little") == pid: return int.from_bytes(buf[p + 32:p + 40], "little") or None
            n = int.from_bytes(buf[p:p + 4], "little")
            if not n: return None
            p += n
    except Exception: pass
    return None


def _reused(o, ct, f):
    """登録 o（ファイル f）の番号を，作成の時刻 ct（FILETIME）の別の処理が使い回しているか．壊れた登録は，登録の更新より 120 秒を超えて後に作られた処理なら使い回しとする"""
    if o.get("bad"):
        try: return ct > (os.path.getmtime(f) + 11644473600 + 120) * 10 ** 7
        except OSError: return False
    return str(o.get("procStart") or "").isdigit() and abs(int(o["procStart"]) - ct) > 2 * 10 ** 7


def sess_live(sid, quiet=120):
    """会話 sid が動いているか．True：登録（~/.claude/sessions）の処理が生きているか，記録が quiet 秒以内に進んだ．False：どちらも無い．None：調べられない（動いているとみなす側に倒す）．
    PC の再起動で交代先が消えた後も受領済みの票だけを見て交代元を止め続け，テーマを進める会話が 0 本になった（12/29 届け出 6dbb1161）"""
    _imp(); import ctypes
    s = str(sid or "").lower(); home = os.path.expanduser("~"); d = os.environ.get("AROS_SESS_DIR") or os.path.join(home, ".claude", "sessions")
    try: names = os.listdir(d)
    except OSError: return None
    for n in names:
        if not n.endswith(".json"): continue
        try: o = _jr(os.path.join(d, n))
        except FileNotFoundError: continue
        except (ValueError, OSError): o = {"sessionId": s, "pid": n[:-5], "bad": 1}  # 空・書き換えの途中・読めない（票 56）：名前の番号の処理が無いか，登録より後に作られていれば飛ばし，他は判定しない（PC の停止で空の登録が残る）
        if not isinstance(o, dict) or str(o.get("sessionId") or "").lower() != s: continue
        try: pid = int(o.get("pid") or 0)
        except (TypeError, ValueError): return None
        if os.name != "nt":
            try: os.kill(pid, 0); return True
            except ProcessLookupError: continue
            except OSError: return True
        k = ctypes.WinDLL("kernel32", use_last_error=True); k.OpenProcess.restype = ctypes.c_void_p
        h = k.OpenProcess(0x1000, False, pid)
        if not h:
            if ctypes.get_last_error() == 87: continue  # その番号の処理は無い
            ct = _proc_ctime(pid)  # 権限で開けない処理：再起動の後に別の処理が番号を使うと，消えた会話が動いて見えた（監査 0.5.18 の中1）
            if ct and _reused(o, ct, os.path.join(d, n)): continue
            return None if o.get("bad") else True
        try:
            code = ctypes.c_ulong(); t = [ctypes.c_ulonglong() for _ in range(4)]; H = ctypes.c_void_p(h)
            if k.GetExitCodeProcess(H, ctypes.byref(code)) and code.value != 259: continue
            if k.GetProcessTimes(H, *(ctypes.byref(x) for x in t)) and _reused(o, t[0].value, os.path.join(d, n)): continue
            return None if o.get("bad") else True
        finally: k.CloseHandle(ctypes.c_void_p(h))
    root = os.environ.get("AROS_TRANSCRIPTS") or os.path.join(home, ".claude", "projects")
    for p in glob.glob(os.path.join(glob.escape(root), "*", glob.escape(s) + ".jsonl")):
        try:
            if time.time() - os.path.getmtime(p) < quiet: return True
        except OSError: return None
    return False


def pre(j):
    _imp()
    sid, tool, inp = sid_of(j), j.get("tool_name") or "", j.get("tool_input") or {}
    th = theme_of(j.get("cwd")); C = cfg(); mode = enforce_mode(th, C)
    if tool in SHELLS and "aros.py" in str(inp.get("command") or ""):  # 呼び出し元の記録（aros.py が所有者の照合に使う）
        js(os.path.join(CALL_D, sid + ".json"), {"sid": sid, "cmd": str(inp.get("command"))[:65536], "t": time.time(), "cwd": j.get("cwd")})
        note_theme(j, str(inp.get("command")), tool)
    if j.get("agent_id"):  # 内部エージェント：交代元の会話のものなら止める（監査 V06-03）．それ以外は主管の交代で止めない
        wr(os.path.join(D, sid + ".alive"), b"1")
        for p, r in rotations():
            if r.get("from") == sid and r.get("status") == "accepted": return deny(f"[AROS] 主管の会話は交代票 {r['tag']} で移った．内部エージェントも道具を使わない．")
        w = None if tool in ("SubagentHandback", "StructuredOutput") else paused_why(th, tool, inp, mode)  # 停止の時に動いていた内部エージェントの報告は通す（監査 fix18-5）
        return deny(w) if w else None
    st = jl(os.path.join(D, sid + ".json"), {}) or {}
    rots = sorted(rotations(), key=lambda x: -(x[1].get("accepted_t") or 0))  # この会話からの受領済みの票が複数あれば（取り戻しの途中で別の会話へ移った），最後に受領された票で案内する
    for p, r in rots:  # 交代票
        if r.get("from") == sid and r.get("status") == "accepted":
            ok = tidy_tool(tool, inp) or only_sh(tool, inp, "status", "now", "check", "report", "list", "issue", "keep-rm", "reclaim")
            if not ok:
                try:  # 案内を選ぶだけの判定：例外でも下の拒否まで必ず進む（監査 0.5.18 の低4）
                    nx = [q for _, q in rots if q.get("from") == r.get("to") and q.get("status") == "accepted"]; half = [q for q in nx if q.get("reclaim_of") == r["tag"]]
                    gone = bool(r.get("to")) and len(nx) == len(half) and (bool(half) or sess_live(r["to"]) is False)  # 交代先が更に交代していれば案内しない．取り戻しの途中で止まっていれば案内する
                except Exception: gone = False
                if gone:
                    return deny(f"[AROS] この会話の作業は交代票 {r['tag']} で会話 {str(r['to'])[:8]} へ移ったが，その会話の処理は動いていない（PC の再起動などで消えた）．ユーザーがこの会話に書いたのなら，`python -X utf8 \"{(r.get('aros') or 'aros.py')}\" reclaim {r['tag']}` を実行して担当を取り戻し，作業を続ける（別の命令をつながない）．常駐の監視の通知などで動いただけなら，何もせずに終える．")
                return deny(f"[AROS] この会話の作業は交代票 {r['tag']} で新しい会話へ移った（{time.strftime('%H:%M', time.localtime(r.get('accepted_t', r['t'])))}）．二重の実行を防ぐため，この会話では道具を使わない（続行の印は受領の処理が扱う）．一行で報告して応答を終える．定時の合図で動いたのなら，先に CronList と CronDelete（定義は ToolSearch の select:CronList,CronDelete で読む）でその合図を消す．続行の印の削除・背景の処理の停止・不具合の届け出（aros.py issue）だけは通す．")
        elif r.get("status") == "pending" and r.get("from") != sid and r["tag"] not in st.get("not_tags", []):
            tp = j.get("transcript_path") or ""
            if tag_in(tp, r["tag"]):
                if allowed_when_blocked(tool, inp, takeover_only=True): return
                return deny(f"[AROS] この会話は交代票 {r['tag']} の交代先．最初に `python -X utf8 \"{(r.get('aros') or 'aros.py')}\" takeover {r['tag']}` を実行して引継ぎを受領する（受領まで読み取り以外は拒否．続行の印は受領の処理が移す．置く必要があれば受領の出力が告げる．別の命令をつながない）．")
            st.setdefault("not_tags", []).append(r["tag"]); js(os.path.join(D, sid + ".json"), st)
    w = paused_why(th, tool, inp, mode)
    if w: return deny(w)
    soft, hard = limits(C)
    np = os.path.join(D, sid + ".n"); n = int(rd(np, b"0") or 0) + 1; wr(np, str(n).encode())
    cp = os.path.join(D, sid + ".ctx"); ctx = int(rd(cp, b"0") or 0); tp = j.get("transcript_path") or ""
    if tp and "/subagents/" not in tp.replace("\\", "/"):
        c2 = ctx_fast(tp)
        if c2: ctx = c2; wr(cp, str(ctx).encode())
    if ctx >= hard and mode == "block" and not allowed_when_blocked(tool, inp):
        rsv = [r for p, r in rotations() if r.get("from") == sid and r.get("status") == "reserved"]
        if rsv:  # 票 16：切断中の交代の予約がある会話は，予約の成立まで上限の拒否を猶予する（上限の 1.125 倍まで．超えたら交代の道具と引継ぎの書き込みだけ）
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
        msgs.append(err_msg(sid)); wr(os.path.join(D, sid + ".err"), b"")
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
        oa = (_jr(os.environ.get("AROS_CLAUDE_JSON") or os.path.join(HOME, ".claude.json")).get("oauthAccount") or {})
        return bool(oa.get("accountUuid")) and hashlib.md5(f"{oa['accountUuid']}|{oa.get('organizationUuid')}".encode()).hexdigest()[:8] != acct
    except Exception: return False


STOP_OK = ("handoff", "status", "now", "takeover", "issue", "pace-off", "keep-rm", "keep-set")  # 使用率の停止・配分の一時停止の間も通す命令
PACE_GRACE_S = 900  # 一時停止の印から区切りの引継ぎを書くまでの猶予．過ぎたら引継ぎの他を拒否する


ISSUE_HOW = "AROS の不具合は aros.py issue '<一重引用符で囲んだ文>' で届け出られる（停止中も通る）．"


def _handback(j): return bool(j.get("agent_id")) and j.get("tool_name") in ("SubagentHandback", "StructuredOutput")  # 内部エージェントの出来上がった報告：捨てると作り直しで使用量が増える（12/25：監査 2 件の報告が届かなかった）


def pace_block(raw):
    """票 23：常駐の監視が 5 時間枠の配分で置く，この会話の一時停止の印（~/.aros/pace_pause/<sid>.json）．
    段階 1（引継ぎの前・猶予の内）：道具は通し，区切りで aros.py handoff を書いて止まるよう知らせる（3 分に 1 回）．
    段階 2（引継ぎの後か猶予の後）：aros.py の handoff・status・now・takeover と keep-running の印の削除の他を拒否する．
    （12/18 ユーザー「意図的に抑えるセッションは，きれいに切れるように一旦停止する．ぶつ切りは引き継ぎ精度的にも良くない」）"""
    if b"PreToolUse" not in raw or not os.path.isdir(os.path.join(STATE, "pace_pause")): return False
    _imp(); j = json.loads(raw.decode("utf-8", "replace") or "{}")
    if j.get("hook_event_name") != "PreToolUse": return False
    if _handback(j): return False
    sid = str(j.get("session_id") or "").lower()
    if not re.fullmatch(r"[0-9a-f-]{36}", sid): return False
    p = os.path.join(STATE, "pace_pause", sid + ".json")
    if not os.path.exists(p): return False
    m = jl(p, {}); num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    if not (isinstance(m, dict) and num(m.get("until")) and num(m.get("t")) and isinstance(m.get("acct"), str)): return False  # 壊れた印は止めない（監視が退ける）
    tn = time.time()
    if tn >= m["until"] or _acct_other(m["acct"]): return False
    tool, inp = j.get("tool_name") or "", j.get("tool_input") or {}
    if only_sh(tool, inp, *STOP_OK): return False  # pace-off の権限は aros.py が確かめる（本体のフォルダの会話だけ）
    ex = jl(os.path.join(STATE, "pace_off.json"), {}); ex = ex.get(sid) if isinstance(ex, dict) else None
    if isinstance(ex, dict) and num(ex.get("until")) and tn < ex["until"]: return False  # 管理の会話が理由を記録して解除した
    hp = os.path.join(str(m.get("cwd") or j.get("cwd") or ""), "management", "HANDOFF.md")
    try: done = os.path.getmtime(hp) > m["t"]
    except OSError: done = False
    until = time.strftime("%H:%M", time.localtime(m["until"])); ag = re.sub(r"[^\w-]", "", str(j.get("agent_id") or ""))[:80]
    how = "ここまでの結果と残りを最後の報告にまとめて" if ag else ("aros.py handoff で済み・未解決・次の一手・判断を書き，keep-running の印を外して" if os.path.exists(hp)
           else "今の状態と次の一手を応答に短くまとめ，keep-running の印を外して")
    if done or tn - m["t"] > PACE_GRACE_S:
        if ag: deny(f"[AROS 5 時間枠の配分] 呼び出し元の会話は解除（{until}）まで一時停止中．内部エージェントは道具を使わず，ここまでの結果と残りを報告して終える（報告は通る）．"); return True
        deny(f"[AROS 5 時間枠の配分] この会話は解除（{until}）まで一時停止中．"
             + ("引継ぎは書けている．" if done else f"猶予を過ぎたので，{how}止まる．") + f"{until} の後に常駐の監視が「続き」を送る．" + ISSUE_HOW + "その旨をユーザーに一行で伝えて止まる．")
        return True
    told = p[:-5] + (f".{ag}" if ag else "") + ".told"  # 内部エージェントごとに知らせる（主管への知らせを消費しない）
    try:
        if tn - os.path.getmtime(told) < 180: return False
    except OSError: pass
    try: open(told, "w").close()
    except OSError: pass
    _PACE.append(f"[AROS 5 時間枠の配分] 5 時間枠を解除（{until}）の直前まで使い切るため，常駐の監視がこの会話を一時停止の対象にした（見込み {m.get('proj', '?')}%＞目標 {m.get('target', '?')}%）．"
         f"今の作業を小さな区切りまで進め（{int((PACE_GRACE_S - (tn - m['t'])) / 60)} 分以内），{how}" + ("終える．" if ag else f"止まる．{until} の後に常駐の監視が「続き」を送る．"))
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
    if j.get("hook_event_name") != "PreToolUse" or _handback(j): return False
    tool, inp = j.get("tool_name") or "", j.get("tool_input") or {}
    if only_sh(tool, inp, *STOP_OK): return False
    until = time.strftime("%m/%d %H:%M", time.localtime(q["until"])) if q.get("until") else "?"
    wk = "週" if q.get("kind") == "week" else "5 時間枠"
    if j.get("agent_id"): deny(f"[AROS {wk}の停止] このアカウントの{wk}の使用率が推定 {q.get('pct', '?')}% に達した．内部エージェントは道具を使わず，ここまでの結果と残りを報告して終える（報告は通る）．"); return True
    deny(f"[AROS {wk}の停止] このアカウントの{wk}の使用率が推定 {q.get('pct', '?')}% に達した（ユーザーの規則：アカウントごとの閾値で全スレッドの活動を止める）．"
         f"道具は aros.py の handoff・status・now・issue（不具合の届け出）と keep-running の印の削除だけを通す．枠の解放（{until} ごろ）か別のアカウントへの切り替えで常駐の監視が「続き」を送るので，その旨をユーザーに一行で伝えて止まる．")
    return True


MEM_BG = ("Monitor", "Workflow")  # 常に背景で処理を起動する道具（独立監査 1-重大1）
MEM_TOLD_S = 600  # 逼迫の知らせの間隔（設計値：1 回約 150 トークン）


def mem_gate(raw):
    """_mem_gate の失敗（記録を書けない等）で，後の門を飛ばさない（独立監査 1-中3）"""
    try: return _mem_gate(raw)
    except Exception: return False


def _mem_gate(raw):
    """票 58（12/31 の枯渇：全会話が手を引かず，背景の処理を起動し続けて PC が操作不能になった）．線はメモリの見張り（mem_guard.py）の警告の線．
    1. 余裕が線を下回る間，シェルの背景の実行（run_in_background）・Monitor（背景でシェルを動かす）・Workflow（内部エージェントを並べる）を拒否する．起動の直前に実測する．測れない時は通す．
    2. 監視の記録（mem.json．20 秒ごとに書かれる．3 分以内のもの）で余裕が線を下回れば，主管に 10 分に 1 回知らせ，線の 1.5 倍へ戻れば 1 回知らせる．拒否したら True"""
    if field(raw, b"hook_event_name") != "PreToolUse": return False  # 応答文の中の語で Stop に反応しない（独立監査 1-中2）
    tn = field(raw, b"tool_name")
    if tn in MEM_BG or b'"run_in_background"' in raw:
        _imp(); j = json.loads(raw.decode("utf-8", "replace") or "{}"); tool, inp = j.get("tool_name") or "", j.get("tool_input") or {}
        if tool in MEM_BG or tool in SHELLS and str(inp.get("run_in_background")).lower() == "true" and not only_sh(tool, inp, *STOP_OK):
            try:
                sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import mem_guard as g
                free, total = g.commit_free_gb(); lim = g.thresholds(total)[0]
            except Exception: free = lim = 0
            finally: sys.path.pop(0)
            if free < lim:
                deny(f"[メモリの見張り] コミットの余裕 {free:.1f} GB が {lim:g} GB 未満なので，背景の処理（{tool}）を起動しない．再試行を繰り返さない．自分が起動した背景の処理のうち要らないものを止め，読み書きなどの軽い作業を進める．"
                     f"使用量が読めない処理は，AROS の本体の env/memcap.py <上限 GB> <命令> の中で，前面で走らせる．待つだけなら前面の sleep 100 を使う．この門が開くのは {lim:g} GB だが，すぐ逼迫へ戻らないよう，{lim * 1.5:g} GB 以上に戻ってから 1 つだけ起動する．")
                return True
    if b'"agent_id"' in raw: return False
    import time
    p = os.path.join(STATE, "mem.json"); told = os.path.join(D, sid_b(field(raw, b"session_id")) + ".mem"); b = rd(p, b"")
    try:
        num = lambda k: float(b.split(b'"' + k + b'":', 1)[1].split(b",", 1)[0].split(b"}", 1)[0])
        if not 0 <= time.time() - os.path.getmtime(p) < 180: return False
        free, lim = num(b"commit_free_gb"), 2 * num(b"min_commit_gb")
    except (OSError, ValueError, IndexError): return False  # 監視が書いていない・null
    try: t = os.path.getmtime(told)
    except OSError: t = None
    s = b.split(b'"search": "', 1)[1].split(b'"', 1)[0] if b'"search": "' in b else b""
    pids = lambda x: {y.split("（".encode(), 1)[0].strip() for y in x.split(b"PID ")[1:]}
    old = pids(rd(told, b"")) if t is not None and time.time() - t < MEM_TOLD_S else set()
    if free < lim and (t is None or time.time() - t >= MEM_TOLD_S or pids(s) - old):  # 知らせの後に載った検索は 10 分を待たない（載るまで 2 分以上かかる．0.5.25 の監査 中1）
        wr(told, b"1" + b"".join(b" PID " + x for x in sorted(pids(s) | old)))
        m = (f"[メモリ逼迫] コミットの余裕 {free:.1f} GB（{lim:g} GB 未満）．重い処理（内部エージェント・Codex の査読・試験・背景の処理・大きい Python）を新しく起動せず，自分が起動したものを止める．"
             + ("いまは軽い読み書きだけにする．" if free < lim * 0.625 else "") + f"{lim * 1.5:g} GB 以上に戻ったら 1 つずつ再開する．")
        if s: m += f"大きなメモリを持つ検索が残っている：{s.decode('utf-8', 'replace')}．自分が起動したものなら止める．ほかの会話のものは持ち主へ知らせる．"
    elif t is not None and free >= lim * 1.5:
        try: os.remove(told)
        except OSError: return False
        m = f"[メモリ] コミットの余裕が {free:.1f} GB に戻った．重い処理は，起動の直前ごとに余裕を測り，1 つずつ再開する．"
    else: return False
    if _PACE: _PACE[-1] += "\n" + m  # 1 回の出力に 1 つだけ添えられる
    else: _PACE.append(m)
    return False


def main():
    try: _main()
    finally:
        if _PACE: emit("PreToolUse", _PACE.pop())


def _main():
    global _RAW
    raw = _RAW = sys.stdin.buffer.read()
    if quota_block(raw): return
    if pace_block(raw): return
    if mem_gate(raw): return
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
