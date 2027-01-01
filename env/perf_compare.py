"""票 20 R09：旧方式（人が 1 つのスレッドを手で進めた 12/13 まで）と AROS（12/16 以降）の実測の比較（決定論的．LLM を使わない）．
使い方：python -X utf8 perf_compare.py [--root <記録のフォルダ>]... [--repos <git のフォルダ>]... [--out <報告.md>] [--json]
（12/17 ユーザー「実際にどれだけ性能を以前の完全人力，単一スレッドより発揮できているか，トークンコスパがどれだけ良くなっているかなどの計測もできていますね？」）
測るもの（日ごと → 期間ごと．主管の会話と内部エージェントを分ける）：
- 人の介入＝ユーザーの発言の数．常駐の監視・交代が自動で送った発言（交代票・「続きをお願いします．（…自動で送った」）は除く
- 自律の作業量＝道具の呼び出しの数，応答の数．介入 1 回あたりの道具の呼び出し（自律度）
- 重み付きトークン（入力 1・キャッシュ書き 5 分 1.25／1 時間 2.0・キャッシュ読み 0.1（Opus・Sonnet 5.5/5.6 は 0.05，Fable・Mythos 5.1/5.2 は 0.025）・出力 5 の価格比．Sonnet 0.6・Haiku 0.2）
- 成果の代理＝テーマの git の commit の数．commit あたりの重み付きトークン（トークンの費用対効果），介入あたりの commit
期間：旧方式 ～12/13，移行 12/14～12/15（AROS の構築中），AROS 12/16～．日付は日本時間．
ファイルごとの日ごとの集計は（大きさ，時刻）が同じなら使い回す（UD-053）．処理の優先度を下げて動く（UD-040）．"""
import argparse, datetime, glob, hashlib, json, os, re, subprocess, sys, time

W = {"input": 1.0, "cache_write": 1.25, "cache_write_1h": 2.0, "cache_read": 0.1, "output": 5.0}
JST = datetime.timezone(datetime.timedelta(hours=9))
PERIODS = (("旧方式（人力・単一スレッド）", None, "2026-12-13"), ("移行（AROS の構築中）", "2026-12-14", "2026-12-15"), ("AROS", "2026-12-16", None))
AUTO = re.compile(r"^\s*(?:<(ide_opened_file|ide_selection)>(?:(?!</?(?:ide_opened_file|ide_selection)>).)*</\1>\s*)*"  # IDE の塊は対応する閉じタグまでで止め，人の本文を飛び越えない（監査 t27e の中 1）
                  r"(AROS テーマ「[^」\n]+」(?:（[^）\n]+）)?の続き[．。]|続きをお願いします[．。]（(?:利用制限(?:が解けたので自動で|の解除を常駐の監視が検知))|続きをお願いします[．。]（常駐の監視の自動送信：このテーマには作業票が残っているのに[，、]会話が \d+ 分動いていない[．。](?:交代したと判断して止まった場合も[，、]交代先の記録がこのフォルダに無ければ交代は未成立：keep-running の印を置き直し[，、])?次の作業票から確認を挟まず再開する[．。]O[0-9a-f]{8}）$|<(command|local-command|task-notification)|Another Claude session sent|This session is being continued"
                  r"|（交代票 (?P<rt>[RA][0-9a-f]{8})）`python -X utf8 (?:\.aros/aros\.py|\"[^\"`\n]*aros\.py\") takeover (?P=rt)`|前の会話は文脈が大きくなったため交代した[．。]|前の会話（[0-9a-f]{8}）は ?(Claude Code のアカウントの切り替えで続けられなくなった|利用制限で止まり[，、]|利用制限で止まったため[，、]解除の後に新しい会話で引き継ぐ[．。]|作業票が残っているのに止まっていた（交代したと判断して止まった場合も[，、]交代先の記録がこのフォルダに無ければ交代は未成立）ため[，、]新しい会話で引き継ぐ[．。]keep-running の印を置き直す[．。]最初に `python -X utf8 \"[^\"`\n]*aros\.py\" takeover (?P<ot>A[0-9a-f]{8})` を実行して受領する[．。].*（交代票 (?P=ot)）\s*$))", re.S)
# 固定の文の構造（題・場所・句点まで）で照合し，同じ書き出しを引用した人の質問を人と数える（監査 t27e の重大 3）
# 機械が送る固定の書き出しだけ（監査 V-21-1：本文中の語で人の発言を外していた）．VS Code が先頭に付ける IDE の文脈の塊は飛ばす．
# アカウントの切り替え・利用制限の引継ぎ（aros.py の _rotation），旧い交代文，旧い自動再開（all_autoresume.py）も機械の文（AT18 の再調査 12/21：AROS 後の「介入」359 件のうち約 150 件がこれらだった）
# 孤立の再開の旧い自動送信（O＋8 桁）は固定の文の全体で照合する（再監査 R2-07：書き出しと末尾のタグの間を任意にすると，タグを引用した人の質問を機械と数えた）．
# 限界：本文だけの判定なので，固定の文をそのまま写して送った人の発言は機械と数える（送信の記録との照合は記録が残る 12/22 以降の課題）
VER = 14  # 14：道具の値をビット（1＝Write・Edit，2＝シェル経由の書き込み）にし，読みを一律 0.1 倍にした重みを足した（票 49）．13：キャッシュの読みの重みをモデル別に（公式の料金表）．12：ID の無い応答を行の位置で区別（旧いキャッシュを使わない．監査 fix18-3）．11：孤立の再開の現行の引継ぎ文も全体（交代票の一致まで）で照合（監査 codex_t29re3-中2）．10：孤立の再開の文を全体で照合，引継ぎの新しい書き出し（孤立・利用制限の解除）を機械の文に，ID の無い道具のブロックを行の uuid と行内の位置で区別（R2-07・R2-08）． 9：孤立したテーマの再開（票 29）の自動送信も機械の文と数える．8：応答の道具をブロックの ID の集合で持ち，記録をまたいで和集合で統合する（票 28）


# シェルの命令文がファイルへ書くか（票 49）：Write・Edit だけの数え方は，書き込みを heredoc・python・sed -i で行う期間を過少に数える．
# 推定の限界：1 回の道具で複数のファイルへ書いても 1 件．一時ファイルへの書き込みを含む．実行の出力の転送（python x.py > log，git show > f）・複写と移動・既存のスクリプトの実行が中で書いた分は数えない．
# commit の文や表示する文字列の中の語，StringIO への write は書き込みと誤る．引用符の無い 400 字超・引用符の中 4,000 字超の echo の転送は見落とす．
# 続行の印（keep_running・.claude/keep-running）への書き込みは AROS の側だけに多い運用の書き込みなので，書き込み先で見分けて数えない（監査 49-3・codex_t49-4．印のフォルダへ cd してからの書き込みと，with open(印) as f の f.write，Join-Path で作った印の経路は見分けず数える．印の語がある同じ行の .write は印とみなす）．
# 繰り返しの上限と行内の空白だけの照合は，長い命令文で時間が長さの 2 乗に伸びるのを防ぐ（監査 49-7）．
_SH_ARGS = r"\b(?:cat|echo|printf)\b(?:'[^']{0,4000}'|\"[^\"]{0,4000}\"|[^'\"\n|;&>]|2>(?:&1|/dev/null)){0,400}"
SHELL_W = re.compile(
    _SH_ARGS + r"(?:(?<![\d\-=&])>>?(?!\s{0,9}(?:[&=]|['\"]?(?:/dev/|\$null\b|nul\b)))[ \t]{0,9}[^\s>]|\|[ \t]{0,9}tee[ \t]+(?:-a[ \t]+)?(?!['\"]?/dev/)[^\s|])"  # cat・echo・printf の転送と tee（標準エラー・捨て先・比較の >= を除く）
    r"|['\"]@[ \t]{0,9}>>?[ \t]{0,9}[^\s>&]"  # PowerShell の複数行の文字列の転送
    r"|(?<!stdout)(?<!stderr)(?<!buffer)\.write(?:_text|_bytes|lines)?\("  # python の書き込み（標準出力を除く）
    r"|\bopen\((?:[^()\n]|\([^()\n]{0,300}\)){1,300}?,[ \t]{0,9}(?:mode[ \t]{0,9}=[ \t]{0,9})?['\"][wax][bt+]{0,2}['\"]"  # 書くための open（作成・切り詰めも）
    r"|\bjson\.dump\((?![^\n]{0,400}sys\.std)|\bwriteFile(?:Sync)?\(|\b(?:Write|Append)All(?:Text|Lines|Bytes)\("
    r"|(?:^|[\n;&])[ \t]*(?:sudo[ \t]+)?tee[ \t]+(?:-a[ \t]+)?(?!['\"]?/dev/)[^\s|<][^\n;|&<]{0,400}<<"  # tee へのヒアドキュメント
    r"|\bsed[ \t]+(?:'[^'\n]{0,4000}'|\"[^\"\n]{0,4000}\")[ \t]+-i\b"
    r"|\bsed[ \t]+(?:(?:-[nErsuz]+|-e[ \t]+(?:'[^'\n]{0,4000}'|\"[^\"\n]{0,4000}\"))[ \t]+){0,20}(?:-[nErsuz]*i|--in-place)|\bperl[ \t]+(?:-[pnlwe0-9]+[ \t]+){0,9}-[pnlw0-9]*i"
    r"|(?:^|[|;{(\n&])[ \t]*(?:Set-Content|Add-Content|Out-File)\b|\bgit[ \t]+apply\b(?![^\n;|&]{0,400}--(?:check|stat|numstat|summary))|\bapply_patch\b", re.I)
ASSIGN = re.compile(r"(?<![\w-])\$?(\w{1,40})[ \t]{0,9}=(?!=)[ \t]{0,9}((?:\"[^\"\n]{0,300}\"|'[^'\n]{0,300}'|[^\s;&|'\"]){1,300})")


KEEP_MARK = re.compile(r"(?<![\w-])keep[_-]running(?![\w.-])", re.I)  # 経路の 1 区切りとしての印（report_keep_running.md・keep-running.js は印でない）
GREP = re.compile(r"(?:^|[;&|(])[ \t]*(?:(?:timeout[ \t]+\S+|xargs(?:[ \t]+-\S+){0,9}|sudo)[ \t]+){0,3}(?:git[ \t]+grep|e?grep|rg|findstr|Select-String|sls)\b(?:'[^']*'|\"[^\"]*\"|[^'\"|;&])*(?:'[^']*|\"[^\"]*)?$", re.I)  # 検索の語の中の write(・sed -i などを書き込みと数えない（パイプの先は別の命令）
_TOK = r"((?:\"[^\"]*\"|'[^']*'|[^\s'\"])+(?:\"[^\"]*|'[^']*)?|\"[^\"]*|'[^']*)"  # 引用と地の文が続く 1 語（"$D"/a．入れ子の繰り返しを作らない）


def _target(cmd, m, t):
    """見分けた書き込みの書き込み先を含む文字列（長い命令文で全体を写さないよう前後 400 字まで）"""
    a, b = m.start(), m.end()
    if t.startswith(("set-content", "add-content", "out-file")):
        s = re.split(r"[\n;|&]", cmd[b:b + 400], maxsplit=1)[0]; x = re.search(r"-(?:LiteralPath|Path|FilePath)[ \t:]+" + _TOK, s, re.I)
        if x: return x.group(1)
        x = re.match(r"(?:[ \t]+-(?:NoNewline|Force|Append|PassThru|NoClobber|AsByteStream|Confirm|WhatIf)\b|[ \t]+-\w+[ \t]+" + _TOK + r")*[ \t]+" + _TOK, s, re.I)
        return x.group(2) if x else ""
    if t.startswith(("cat", "echo", "printf", "'@", '"@')): return (re.match(_TOK, cmd[b - 1:b + 400]) or [""])[0]
    if t.startswith(("tee", "sudo")): return m.group(0)
    if t.startswith(("sed", "perl")):  # 式の後の最後の語がファイル（命令の区切りまで）
        w = ""
        for x in re.findall(r"\"[^\"]*\"?|'[^']*'?|[\n;&|]|[^\s;&|'\"]+", cmd[b:b + 400]):
            if x in ("\n", ";", "&", "|"): break
            w = x
        return w
    if t.startswith("open("): return m.group(0)
    if t.startswith(".write"): return re.split(r"[\n;]", cmd[max(0, a - 400):a])[-1]
    if t.startswith(("json.dump", "writefile", "writeall", "appendall")): return re.split(r"[\n;]", cmd[b:b + 400], maxsplit=1)[0] if t.startswith("json") else re.split(r"[\n;,]", cmd[b:b + 400], maxsplit=1)[0]
    return ""


def _keep_vars(cmd):
    """続行の印の経路だけを代入された変数の名前（別の変数を経た代入も追う．別の値も代入された変数は含めない）"""
    s = {}
    for v, x in ASSIGN.findall(cmd): s[v] = s.get(v, True) and bool(KEEP_MARK.search(x) or any(s.get(y) for y in re.findall(r"\$\{?(\w+)", x)))
    return {v for v, k in s.items() if k}


def shell_write(cmd):
    if not isinstance(cmd, str): return False
    names = _keep_vars(cmd) if KEEP_MARK.search(cmd) else None
    for m in SHELL_W.finditer(cmd):
        t = m.group(0).lstrip("|;{(&\n \t").lower()
        at = m.end() - len(m.group(0).lstrip("|;{(&\n \t"))  # 命令の名前の位置
        if GREP.search(cmd[max(0, at - 400):at].rsplit("\n", 1)[-1]): continue
        if names is None: return True
        g = _target(cmd, m, t)
        if not (KEEP_MARK.search(g) or any(v in names for v in re.findall(r"\w+" if t.startswith((".write", "open(", "json.dump")) else r"\$\{?(\w+)", g))): return True  # 書き込み先が印でない
    return False


def _tool_bits(c):
    """道具のブロックの値：1＝Write・Edit などの書き込み，2＝シェル経由の書き込み，0＝その他"""
    n = c.get("name")
    if n in ("Write", "Edit", "MultiEdit", "NotebookEdit"): return 1
    return 2 if n in ("Bash", "PowerShell") and isinstance(c.get("input"), dict) and shell_write(c["input"].get("command")) else 0


def _writes(ids): return sum(v & 1 for v in ids.values())


def _low_priority():
    if os.name == "nt":
        try: import ctypes; ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)  # BELOW_NORMAL
        except Exception: pass
    else:
        try: os.nice(10)
        except Exception: pass


def _archive_roots():
    """会話の記録の退避先（設定 archive_roots か環境変数 AROS_ARCHIVE_ROOTS（; 区切り））．公開版に個人のパスを載せない"""
    e = os.environ.get("AROS_ARCHIVE_ROOTS")
    if e: return [x for x in e.split(";") if x]
    try: c = json.load(open(os.environ.get("AROS_CONFIG") or os.path.join(os.path.expanduser("~"), ".aros", "config.json"), encoding="utf-8"))
    except Exception: return []
    r = (c.get("archive_roots") if isinstance(c, dict) else None) or []
    return [r] if isinstance(r, str) else [x for x in r if isinstance(x, str)]


def _model_w(mo):
    mo = str(mo or "").lower()
    return 0.6 if "sonnet" in mo else 0.2 if "haiku" in mo else 0.0 if "synthetic" in mo else 1.0


def read_w(mo):
    """キャッシュの読みの重み（通常の入力の単価との比）．公式の料金表（platform.claude.com/docs/en/about-claude/pricing.md，2026-12-26 取得）：Fable・Mythos 5.1/5.2 は 0.025，Opus・Sonnet 5.5/5.6 は 0.05，他は 0.1（12/26 まで全モデル 0.1 で，Opus 5.6 の文脈を持ち続ける費用を 2 倍に数えた）"""
    mo = str(mo or "").lower()
    return 0.025 if re.search(r"(?:fable|mythos)-5-[12](?!\d)", mo) else 0.05 if re.search(r"(?:opus|sonnet)-5-[56](?!\d)", mo) else W["cache_read"]


def cache_write_w(u):
    """キャッシュ書きの重み：usage の内訳で 1 時間（2.0）と 5 分（1.25）を分ける．内訳が無い記録は 5 分とみなす（票 13：1.25 の一律は 1 時間の書き込みを過小に数えた）"""
    w = u.get("cache_creation_input_tokens") or 0; b = u.get("cache_creation"); h = min(w, (b.get("ephemeral_1h_input_tokens") or 0) if isinstance(b, dict) else 0)
    return W["cache_write_1h"] * h + W["cache_write"] * (w - h)


def prompt_text(o):
    """ユーザーの発言なら本文，そうでなければ None（perf_audit.is_prompt と同じ定義）"""
    if o.get("type") != "user" or o.get("isSidechain") or o.get("isMeta") or o.get("isCompactSummary"): return None
    m = (o.get("message") or {}).get("content")
    if isinstance(m, str): return m
    if isinstance(m, list) and not any(isinstance(x, dict) and x.get("type") == "tool_result" for x in m):
        t = [x.get("text", "") for x in m if isinstance(x, dict) and x.get("type") == "text"]
        return "\n".join(t) if t else None
    return None


def day_of(ts):
    try: return datetime.datetime.fromisoformat(str(ts).replace("Z", "+00:00")).astimezone(JST).strftime("%Y-%m-%d")
    except Exception: return None


def scan_file(path):
    """1 つの記録の項目ごとの値 {鍵: [日, 人, 自動, 応答, 道具, 書き込み, 重み, {道具のブロックの ID: _tool_bits の値}, 読みを一律 0.1 倍にした重み]}（発言は重みまで）．
    鍵は応答なら応答 ID（同じ応答の分割行は道具を足し，重みは最後の値），発言なら uuid（無ければ時刻と本文）．
    道具は ID の集合でも持ち，compare が記録をまたいで和集合をとる（部分記録と完全記録の読む順で値を変えない．監査 t27e の中 6）．
    記録をまたいで同じ鍵（会話の複製・再開で写された履歴）は compare で 1 回だけ数える（監査 V-21-3：直近 7 日で重みの 15% が重複）"""
    ev = {}
    with open(path, "rb") as f:
        for ln, raw in enumerate(f):
            if b'"type"' not in raw: continue
            if b'"user"' not in raw and b'"usage"' not in raw: continue
            try: o = json.loads(raw.decode("utf-8", "replace"))
            except Exception: continue
            d = day_of(o.get("timestamp"))
            if not d: continue
            t = prompt_text(o)
            if t is not None:
                k = "u:" + (o.get("uuid") or f"{o.get('timestamp')}:{t[:80]}")
                if k not in ev: ev[k] = [d, 0, 1, 0, 0, 0, 0.0] if AUTO.search(t.strip()) else [d, 1, 0, 0, 0, 0, 0.0]
                continue
            if o.get("type") != "assistant": continue
            m = o.get("message") or {}; u = m.get("usage")
            tu = [c for c in m.get("content") or [] if isinstance(c, dict) and c.get("type") == "tool_use"]
            k = "a:" + str(m.get("id") or o.get("requestId") or o.get("uuid") or f"{path}:{ln}")  # ID が全て無い応答は行の位置で区別する（1 つにまとめると過少になる．A16-H10）
            E = ev.get(k)
            if E is None: E = ev[k] = [d, 0, 0, 1, 0, 0, 0.0, {}, 0.0]
            for i, c in enumerate(tu):  # ID の無いブロックは行の uuid と行内の位置で区別する（同じ行の再読みで重ねない．累積の件数を使うと同じ行が別の鍵になった：再監査 R2-08）
                bid = str(c.get("id") or f"{o.get('uuid') or o.get('timestamp') or ln}#{i}")
                E[7][bid] = max(E[7].get(bid, 0), _tool_bits(c))  # 入力が空の部分記録と完全な記録の順で値を変えない（監査 49-2）
            E[4] = len(E[7]); E[5] = _writes(E[7])
            if isinstance(u, dict):
                mw, rd = _model_w(m.get("model")), u.get("cache_read_input_tokens") or 0
                base = W["input"] * (u.get("input_tokens") or 0) + W["output"] * (u.get("output_tokens") or 0) + cache_write_w(u)
                E[0] = d; E[6] = mw * (base + read_w(m.get("model")) * rd); E[8] = mw * (base + W["cache_read"] * rd)
    return ev


def cache_ver():  # キャッシュの鍵：版と，人と機械の判定の規則（AUTO）・シェルの書き込みの規則（SHELL_W・ASSIGN・KEEP_MARK・GREP．関数の中の手順を変えた時は VER を上げる）・費用の重み．規則を直したら古い分類を返さない（t27c の自分の発見）
    return f"{VER}-" + hashlib.sha1((AUTO.pattern + str(int(AUTO.flags)) + "".join(r.pattern + str(int(r.flags)) for r in (SHELL_W, ASSIGN, KEEP_MARK, GREP)) + json.dumps(W, sort_keys=True)).encode("utf-8")).hexdigest()[:12]


def scan(roots, cache_path):
    cache = {}
    if cache_path and os.path.exists(cache_path):
        try: cache = json.load(open(cache_path, encoding="utf-8"))
        except Exception: cache = {}
    v = cache_ver()
    if not isinstance(cache, dict) or cache.get("_v") != v: cache = {"_v": v}  # 型の壊れたキャッシュは捨てて計算し直す（監査 t27e の中 7）
    out, seen, t_save = [], set(), time.time()

    def save():  # 相対のファイル名だけでも保存でき，同時の実行で一時ファイルを取り合わない（監査 t27e の中 5・中 7）
        tmp = f"{cache_path}.{os.getpid()}.tmp"
        try:
            if os.path.dirname(cache_path): os.makedirs(os.path.dirname(cache_path), exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as fh: json.dump(cache, fh)
            os.replace(tmp, cache_path)
        except OSError as e:  # 保存先が使用中でも集計は止めない（監査 49-1）
            print(f"キャッシュを保存できない（集計は続ける）：{e}", file=sys.stderr)
        finally:  # 中断でも一時ファイルを残さない（置き換えた後は無い）
            try: os.remove(tmp)
            except OSError: pass

    for r in roots:
        for p in glob.glob(os.path.join(r, "**", "*.jsonl"), recursive=True):
            rp = os.path.normcase(os.path.realpath(p))
            if rp in seen: continue
            seen.add(rp)
            try: sz, mt = os.path.getsize(p), os.path.getmtime(p)
            except OSError: continue
            c = cache.get(rp)
            if not (isinstance(c, dict) and c.get("sz") == sz and c.get("mt") == mt and isinstance(c.get("ev"), dict)): c = cache[rp] = {"sz": sz, "mt": mt, "ev": scan_file(p)}
            if cache_path and time.time() - t_save > 120: save(); t_save = time.time()  # 全件の読み直しは長い（約 10 GB）ので，途中で止まっても読んだ分を残す
            out.append((("/subagents/" in p.replace("\\", "/")), c["ev"]))
    if cache_path: save()
    return out


def commits_by_day(repos):
    c, seen = {}, set()
    for r in repos:
        if not os.path.isdir(os.path.join(r, ".git")): continue
        p = subprocess.run(["git", "-C", r, "log", "--all", "--format=%H %cI"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        for ln in p.stdout.splitlines():
            h, _, t = ln.partition(" ")
            if h in seen: continue
            seen.add(h); d = day_of(t)
            if d: c[d] = c.get(d, 0) + 1
    return c


def period_of(d):
    for name, a, b in PERIODS:
        if (a is None or d >= a) and (b is None or d <= b): return name
    return None


def compare(files, commits):
    P = {n: {"days": set(), "prompts": 0, "auto": 0, "turns": 0, "tools": 0, "writes": 0, "shell": 0, "wtok": 0.0, "wtok_u": 0.0, "sub_wtok": 0.0, "sub_turns": 0, "commits": 0} for n, _, _ in PERIODS}
    M = {}  # 別の記録に写された同じ発言・応答（会話の複製・再開・部分記録）は 1 回だけ数え，道具は ID の和集合，重みは最大（＝最後の値）をとる
    for sub, ev in files:
        for k, e in ev.items():
            d, pr, au, tn, to, wr, wt = e[:7]; ids = e[7] if len(e) > 7 and isinstance(e[7], dict) else None; wu = e[8] if len(e) > 8 else wt
            X = M.get(k)
            if X is None: M[k] = [d, pr, au, tn, dict(ids) if ids is not None else None, to, wr, wt, sub, wu]; continue
            if ids is not None and X[4] is not None: X[4].update({b: max(v, X[4].get(b, 0)) for b, v in ids.items()})
            elif ids is not None or to > X[5]: X[4], X[5], X[6] = (dict(ids) if ids is not None else None), to, wr
            if wt > X[7] or (wt == X[7] and (d < X[0] or (d == X[0] and wu > X[9]))): X[0], X[7], X[9] = d, wt, wu  # 日は最後の値の行の日（同値は早い日：読む順で変えない）．一律の重みも同じ写しから採る（監査 codex_t49-3）
            X[8] = X[8] and sub  # 主管の記録にあれば主管として数える
    for k, (d, pr, au, tn, ids, to, wr, wt, sub, wu) in M.items():
        if ids is not None: to, wr = len(ids), _writes(ids)
        n = period_of(d)
        if not n: continue
        X = P[n]
        X["writes"] += wr; X["tools"] += to; X["wtok_u"] += wu; X["shell"] += sum(v >> 1 for v in (ids or {}).values())
        if sub: X["sub_wtok"] += wt; X["sub_turns"] += tn; continue
        X["prompts"] += pr; X["auto"] += au; X["turns"] += tn; X["wtok"] += wt
        if tn or pr: X["days"].add(d)
    for d, k in commits.items():
        n = period_of(d)
        if n: P[n]["commits"] += k
    res = {}
    for n, X in P.items():
        nd = len(X["days"]); wt = X["wtok"] + X["sub_wtok"]; aw = X["writes"] + X["shell"]
        res[n] = {"稼働日": nd, "人の介入": X["prompts"], "自動の送信": X["auto"], "応答（主管）": X["turns"], "応答（内部エージェント）": X["sub_turns"],
                  "道具の呼び出し": X["tools"], "重み付きトークン（百万）": round(wt / 1e6, 2), "ファイルの書き込み": X["writes"], "commit": X["commits"],
                  "介入/日": round(X["prompts"] / nd, 1) if nd else None,
                  "道具/介入（自律度）": round(X["tools"] / X["prompts"], 1) if X["prompts"] else None,
                  "書き込み/介入": round(X["writes"] / X["prompts"], 1) if X["prompts"] else None,
                  "重み付きトークン/書き込み（万）": round(wt / X["writes"] / 1e4, 2) if X["writes"] else None,
                  "commit/介入": round(X["commits"] / X["prompts"], 2) if X["prompts"] else None,
                  "重み付きトークン/commit（万）": round(wt / X["commits"] / 1e4, 1) if X["commits"] else None,
                  "重み付きトークン/道具（千）": round(wt / X["tools"] / 1e3, 2) if X["tools"] else None,
                  "シェル経由の書き込み（推定）": X["shell"],
                  "重み付きトークン/書き込み（シェル経由を含む．万）": round(wt / aw / 1e4, 2) if aw else None,
                  "重み付きトークン（読みを一律 0.1．百万）": round(X["wtok_u"] / 1e6, 2),
                  "重み付きトークン/書き込み（シェル経由を含む・読みを一律 0.1．万）": round(X["wtok_u"] / aw / 1e4, 2) if aw else None}
    return res


def render(res):
    keys = list(next(iter(res.values())).keys())
    L = ["# 旧方式（人力・単一スレッド）と AROS の実測の比較", f"作成：{datetime.datetime.now(JST).strftime('%Y-%m-%d %H:%M')}（env/perf_compare.py．決定論的）", "",
         "| 指標 | " + " | ".join(res) + " |", "|---|" + "---|" * len(res)]
    for k in keys: L.append(f"| {k} | " + " | ".join("—" if v[k] is None else f"{v[k]:,}" if isinstance(v[k], (int, float)) else str(v[k]) for v in res.values()) + " |")
    L += ["", "注：人の介入＝ユーザーの発言（常駐の監視・交代が自動で送った発言を除く）．重み付き＝入力 1・キャッシュ書き 5 分 1.25／1 時間 2.0・キャッシュ読み 0.1（Opus・Sonnet 5.5/5.6 は 0.05，Fable・Mythos 5.1/5.2 は 0.025）・出力 5（Sonnet 0.6・Haiku 0.2）の価格比．",
          "成果の代理：ファイルの書き込み（Write・Edit の呼び出し）は期間で揃う．commit はテーマの git だけを数えるので旧方式（テーマの git の外で作業）では過小で，AROS どうしの比較にだけ使う．テーマの数・課題の難しさも期間で異なるので，比は傾向として読む．",
          "シェル経由の書き込み（推定）：Bash・PowerShell の命令文の語（cat・echo の転送，python の write，sed -i，Set-Content など）で数える．1 回の道具で 1 件とし，一時ファイルを含み，既存のスクリプトの実行が書いた分・実行の出力の転送・続行の印（keep_running）は含まない．従来の「ファイルの書き込み」はこの分を含まない．",
          "読みを一律 0.1 にした行：キャッシュの読みの単価の倍率を全モデルで 0.1 に揃え，モデルの替わりによる読みの値下げの影響を除いた値．モデル別の重みの行との差がその影響．モデルの性能の違いと，入力の単価そのものの違いは除かない．",
          "他のハーネス（OpenHands・SWE-agent など）との直接の性能比較は，同じ課題を両方で解く対照実験が要り，この実測には含まない．"]
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", action="append"); ap.add_argument("--repos", action="append"); ap.add_argument("--out"); ap.add_argument("--json", action="store_true")
    ap.add_argument("--cache", default=os.path.join(os.path.expanduser("~"), ".aros", "perf_compare_cache.json"))
    a = ap.parse_args(); _low_priority()
    for x in (a.out, a.cache):  # 会話の記録（原本）を上書きしない（監査 codex_t49-2）
        if x and os.path.realpath(x).lower().endswith(".jsonl"): ap.error(f"会話の記録（.jsonl）は保存先にできない：{x}")
    roots = a.root or [os.path.join(os.path.expanduser("~"), ".claude", "projects")] + [r for r in _archive_roots() if os.path.isdir(r)]
    if not a.root and len(roots) == 1: print("警告：会話の記録の退避先（設定 archive_roots）が無い．退避した旧方式の記録が欠け，旧方式の値が過小になる", file=sys.stderr)  # 監査 88b3cfe-4
    repos = a.repos
    if repos is None:  # 登録済みの全テーマ（本体の共通の台帳）
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); repos = [here]
        try:
            import importlib.util; sp = importlib.util.spec_from_file_location("aros_body", os.path.join(here, "aros.py")); A = importlib.util.module_from_spec(sp); sp.loader.exec_module(A)
            repos += [t["path"] for t in A.sdb().execute("select path from themes")]
        except Exception as e: print(f"テーマの一覧を読めない（本体だけを数える）：{e}", file=sys.stderr)
    t0 = time.time(); res = compare(scan(roots, a.cache if a.cache != "-" else None), commits_by_day(repos))
    txt = json.dumps(res, ensure_ascii=False, indent=1) if a.json else render(res) + f"\n\n処理時間 {time.time() - t0:.1f} 秒"
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f: f.write(txt + "\n")
    print(txt)


if __name__ == "__main__":
    main()
