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
                  r"|前の会話は文脈が大きくなったため交代した[．。]|前の会話（[0-9a-f]{8}）は ?(Claude Code のアカウントの切り替えで続けられなくなった|利用制限で止まり[，、]|利用制限で止まったため[，、]解除の後に新しい会話で引き継ぐ[．。]|作業票が残っているのに止まっていた（交代したと判断して止まった場合も[，、]交代先の記録がこのフォルダに無ければ交代は未成立）ため[，、]新しい会話で引き継ぐ[．。]keep-running の印を置き直す[．。]最初に `python -X utf8 \"[^\"`\n]*aros\.py\" takeover (?P<ot>A[0-9a-f]{8})` を実行して受領する[．。].*（交代票 (?P=ot)）\s*$))", re.S)
# 固定の文の構造（題・場所・句点まで）で照合し，同じ書き出しを引用した人の質問を人と数える（監査 t27e の重大 3）
# 機械が送る固定の書き出しだけ（監査 V-21-1：本文中の語で人の発言を外していた）．VS Code が先頭に付ける IDE の文脈の塊は飛ばす．
# アカウントの切り替え・利用制限の引継ぎ（aros.py の _rotation），旧い交代文，旧い自動再開（all_autoresume.py）も機械の文（AT18 の再調査 12/21：AROS 後の「介入」359 件のうち約 150 件がこれらだった）
# 孤立の再開の旧い自動送信（O＋8 桁）は固定の文の全体で照合する（再監査 R2-07：書き出しと末尾のタグの間を任意にすると，タグを引用した人の質問を機械と数えた）．
# 限界：本文だけの判定なので，固定の文をそのまま写して送った人の発言は機械と数える（送信の記録との照合は記録が残る 12/22 以降の課題）
VER = 13  # 13：キャッシュの読みの重みをモデル別に（公式の料金表）．12：ID の無い応答を行の位置で区別（旧いキャッシュを使わない．監査 fix18-3）．11：孤立の再開の現行の引継ぎ文も全体（交代票の一致まで）で照合（監査 codex_t29re3-中2）．10：孤立の再開の文を全体で照合，引継ぎの新しい書き出し（孤立・利用制限の解除）を機械の文に，ID の無い道具のブロックを行の uuid と行内の位置で区別（R2-07・R2-08）． 9：孤立したテーマの再開（票 29）の自動送信も機械の文と数える．8：応答の道具をブロックの ID の集合で持ち，記録をまたいで和集合で統合する（票 28）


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
    """1 つの記録の項目ごとの値 {鍵: [日, 人, 自動, 応答, 道具, 書き込み, 重み, {道具のブロックの ID: 書き込みか}]}．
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
            if E is None: E = ev[k] = [d, 0, 0, 1, 0, 0, 0.0, {}]
            for i, c in enumerate(tu):  # ID の無いブロックは行の uuid と行内の位置で区別する（同じ行の再読みで重ねない．累積の件数を使うと同じ行が別の鍵になった：再監査 R2-08）
                bid = str(c.get("id") or f"{o.get('uuid') or o.get('timestamp') or ln}#{i}")
                if bid not in E[7]: E[7][bid] = 1 if c.get("name") in ("Write", "Edit", "MultiEdit", "NotebookEdit") else 0
            E[4] = len(E[7]); E[5] = sum(E[7].values())
            if isinstance(u, dict):
                E[0] = d; E[6] = _model_w(m.get("model")) * (W["input"] * (u.get("input_tokens") or 0) + W["output"] * (u.get("output_tokens") or 0)
                                                        + cache_write_w(u) + read_w(m.get("model")) * (u.get("cache_read_input_tokens") or 0))
    return ev


def cache_ver():  # キャッシュの鍵：版と，人と機械の判定の規則（AUTO）・費用の重み．規則を直したら古い分類を返さない（t27c の自分の発見）
    return f"{VER}-" + hashlib.sha1((AUTO.pattern + str(int(AUTO.flags)) + json.dumps(W, sort_keys=True)).encode("utf-8")).hexdigest()[:12]


def scan(roots, cache_path):
    cache = {}
    if cache_path and os.path.exists(cache_path):
        try: cache = json.load(open(cache_path, encoding="utf-8"))
        except Exception: cache = {}
    v = cache_ver()
    if not isinstance(cache, dict) or cache.get("_v") != v: cache = {"_v": v}  # 型の壊れたキャッシュは捨てて計算し直す（監査 t27e の中 7）
    out, seen = [], set()
    for r in roots:
        for p in glob.glob(os.path.join(r, "**", "*.jsonl"), recursive=True):
            rp = os.path.normcase(os.path.realpath(p))
            if rp in seen: continue
            seen.add(rp)
            try: sz, mt = os.path.getsize(p), os.path.getmtime(p)
            except OSError: continue
            c = cache.get(rp)
            if not (isinstance(c, dict) and c.get("sz") == sz and c.get("mt") == mt and "ev" in c): c = cache[rp] = {"sz": sz, "mt": mt, "ev": scan_file(p)}
            out.append((("/subagents/" in p.replace("\\", "/")), c["ev"]))
    if cache_path:  # 相対のファイル名だけでも保存でき，同時の実行で一時ファイルを取り合わない（監査 t27e の中 5・中 7）
        if os.path.dirname(cache_path): os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        tmp = f"{cache_path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh: json.dump(cache, fh)
        os.replace(tmp, cache_path)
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
    P = {n: {"days": set(), "prompts": 0, "auto": 0, "turns": 0, "tools": 0, "writes": 0, "wtok": 0.0, "sub_wtok": 0.0, "sub_turns": 0, "commits": 0} for n, _, _ in PERIODS}
    M = {}  # 別の記録に写された同じ発言・応答（会話の複製・再開・部分記録）は 1 回だけ数え，道具は ID の和集合，重みは最大（＝最後の値）をとる
    for sub, ev in files:
        for k, e in ev.items():
            d, pr, au, tn, to, wr, wt = e[:7]; ids = e[7] if len(e) > 7 and isinstance(e[7], dict) else None
            X = M.get(k)
            if X is None: M[k] = [d, pr, au, tn, dict(ids) if ids is not None else None, to, wr, wt, sub]; continue
            if ids is not None and X[4] is not None: X[4].update(ids)
            elif ids is not None or to > X[5]: X[4], X[5], X[6] = (dict(ids) if ids is not None else None), to, wr
            if wt > X[7] or (wt == X[7] and d < X[0]): X[0], X[7] = d, wt  # 日は最後の値の行の日（同値は早い日：読む順で変えない）
            X[8] = X[8] and sub  # 主管の記録にあれば主管として数える
    for k, (d, pr, au, tn, ids, to, wr, wt, sub) in M.items():
        if ids is not None: to, wr = len(ids), sum(ids.values())
        n = period_of(d)
        if not n: continue
        X = P[n]
        X["writes"] += wr; X["tools"] += to
        if sub: X["sub_wtok"] += wt; X["sub_turns"] += tn; continue
        X["prompts"] += pr; X["auto"] += au; X["turns"] += tn; X["wtok"] += wt
        if tn or pr: X["days"].add(d)
    for d, k in commits.items():
        n = period_of(d)
        if n: P[n]["commits"] += k
    res = {}
    for n, X in P.items():
        nd = len(X["days"]); wt = X["wtok"] + X["sub_wtok"]
        res[n] = {"稼働日": nd, "人の介入": X["prompts"], "自動の送信": X["auto"], "応答（主管）": X["turns"], "応答（内部エージェント）": X["sub_turns"],
                  "道具の呼び出し": X["tools"], "重み付きトークン（百万）": round(wt / 1e6, 2), "ファイルの書き込み": X["writes"], "commit": X["commits"],
                  "介入/日": round(X["prompts"] / nd, 1) if nd else None,
                  "道具/介入（自律度）": round(X["tools"] / X["prompts"], 1) if X["prompts"] else None,
                  "書き込み/介入": round(X["writes"] / X["prompts"], 1) if X["prompts"] else None,
                  "重み付きトークン/書き込み（万）": round(wt / X["writes"] / 1e4, 2) if X["writes"] else None,
                  "commit/介入": round(X["commits"] / X["prompts"], 2) if X["prompts"] else None,
                  "重み付きトークン/commit（万）": round(wt / X["commits"] / 1e4, 1) if X["commits"] else None,
                  "重み付きトークン/道具（千）": round(wt / X["tools"] / 1e3, 2) if X["tools"] else None}
    return res


def render(res):
    keys = list(next(iter(res.values())).keys())
    L = ["# 旧方式（人力・単一スレッド）と AROS の実測の比較", f"作成：{datetime.datetime.now(JST).strftime('%Y-%m-%d %H:%M')}（env/perf_compare.py．決定論的）", "",
         "| 指標 | " + " | ".join(res) + " |", "|---|" + "---|" * len(res)]
    for k in keys: L.append(f"| {k} | " + " | ".join("—" if v[k] is None else f"{v[k]:,}" if isinstance(v[k], (int, float)) else str(v[k]) for v in res.values()) + " |")
    L += ["", "注：人の介入＝ユーザーの発言（常駐の監視・交代が自動で送った発言を除く）．重み付き＝入力 1・キャッシュ書き 5 分 1.25／1 時間 2.0・キャッシュ読み 0.1（Opus・Sonnet 5.5/5.6 は 0.05，Fable・Mythos 5.1/5.2 は 0.025）・出力 5（Sonnet 0.6・Haiku 0.2）の価格比．",
          "成果の代理：ファイルの書き込み（Write・Edit の呼び出し）は期間で揃う．commit はテーマの git だけを数えるので旧方式（テーマの git の外で作業）では過小で，AROS どうしの比較にだけ使う．テーマの数・課題の難しさも期間で異なるので，比は傾向として読む．",
          "他のハーネス（OpenHands・SWE-agent など）との直接の性能比較は，同じ課題を両方で解く対照実験が要り，この実測には含まない．"]
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", action="append"); ap.add_argument("--repos", action="append"); ap.add_argument("--out"); ap.add_argument("--json", action="store_true")
    ap.add_argument("--cache", default=os.path.join(os.path.expanduser("~"), ".aros", "perf_compare_cache.json"))
    a = ap.parse_args(); _low_priority()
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
