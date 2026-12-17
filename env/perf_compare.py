"""票 20 R09：旧方式（人が 1 つのスレッドを手で進めた 12/13 まで）と AROS（12/16 以降）の実測の比較（決定論的．LLM を使わない）．
使い方：python -X utf8 perf_compare.py [--root <記録のフォルダ>]... [--repos <git のフォルダ>]... [--out <報告.md>] [--json]
（12/17 ユーザー「実際にどれだけ性能を以前の完全人力，単一スレッドより発揮できているか，トークンコスパがどれだけ良くなっているかなどの計測もできていますね？」）
測るもの（日ごと → 期間ごと．主管の会話と内部エージェントを分ける）：
- 人の介入＝ユーザーの発言の数．常駐の監視・交代が自動で送った発言（交代票・「続きをお願いします．（…自動で送った」）は除く
- 自律の作業量＝道具の呼び出しの数，応答の数．介入 1 回あたりの道具の呼び出し（自律度）
- 重み付きトークン（入力 1・キャッシュ書き 1.25・キャッシュ読み 0.1・出力 5 の価格比．Sonnet 0.6・Haiku 0.2）
- 成果の代理＝テーマの git の commit の数．commit あたりの重み付きトークン（トークンの費用対効果），介入あたりの commit
期間：旧方式 ～12/13，移行 12/14～12/15（AROS の構築中），AROS 12/16～．日付は日本時間．
ファイルごとの日ごとの集計は（大きさ，時刻）が同じなら使い回す（UD-053）．処理の優先度を下げて動く（UD-040）．"""
import argparse, datetime, glob, json, os, re, subprocess, sys, time

W = {"input": 1.0, "cache_write": 1.25, "cache_read": 0.1, "output": 5.0}
JST = datetime.timezone(datetime.timedelta(hours=9))
PERIODS = (("旧方式（人力・単一スレッド）", None, "2026-12-13"), ("移行（AROS の構築中）", "2026-12-14", "2026-12-15"), ("AROS", "2026-12-16", None))
AUTO = re.compile(r"^\s*(AROS テーマ「|続きをお願いします．（利用制限の解除を常駐の監視|<(command|local-command|task-notification)|Another Claude session sent|This session is being continued)")  # 機械が送る固定の書き出しだけ（監査 V-21-1：本文中の語で人の発言を外していた）
VER = 4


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
    """1 つの記録の項目ごとの値 {鍵: [日, 人, 自動, 応答, 道具, 書き込み, 重み]}．
    鍵は応答なら応答 ID（同じ応答の分割行は道具を足し，重みは最後の値），発言なら uuid（無ければ時刻と本文）．
    記録をまたいで同じ鍵（会話の複製・再開で写された履歴）は compare で 1 回だけ数える（監査 V-21-3：直近 7 日で重みの 15% が重複）"""
    ev = {}
    with open(path, "rb") as f:
        for raw in f:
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
            tu = [c.get("name") for c in m.get("content") or [] if isinstance(c, dict) and c.get("type") == "tool_use"]
            k = "a:" + str(m.get("id") or o.get("requestId") or o.get("uuid"))
            E = ev.get(k)
            if E is None: E = ev[k] = [d, 0, 0, 1, 0, 0, 0.0]
            E[4] += len(tu); E[5] += sum(1 for n in tu if n in ("Write", "Edit", "MultiEdit", "NotebookEdit"))
            if isinstance(u, dict):
                E[0] = d; E[6] = _model_w(m.get("model")) * (W["input"] * (u.get("input_tokens") or 0) + W["output"] * (u.get("output_tokens") or 0)
                                                        + W["cache_write"] * (u.get("cache_creation_input_tokens") or 0) + W["cache_read"] * (u.get("cache_read_input_tokens") or 0))
    return ev


def scan(roots, cache_path):
    cache = {}
    if cache_path and os.path.exists(cache_path):
        try: cache = json.load(open(cache_path, encoding="utf-8"))
        except Exception: cache = {}
    if cache.get("_v") != VER: cache = {"_v": VER}
    out, seen = [], set()
    for r in roots:
        for p in glob.glob(os.path.join(r, "**", "*.jsonl"), recursive=True):
            rp = os.path.normcase(os.path.realpath(p))
            if rp in seen: continue
            seen.add(rp)
            try: sz, mt = os.path.getsize(p), os.path.getmtime(p)
            except OSError: continue
            c = cache.get(rp)
            if not (c and c["sz"] == sz and c["mt"] == mt): c = cache[rp] = {"sz": sz, "mt": mt, "ev": scan_file(p)}
            out.append((("/subagents/" in p.replace("\\", "/")), c["ev"]))
    if cache_path:
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        tmp = cache_path + ".tmp"; json.dump(cache, open(tmp, "w", encoding="utf-8")); os.replace(tmp, cache_path)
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
    seen = set()
    for sub, ev in files:
        for k, (d, pr, au, tn, to, wr, wt) in ev.items():
            if k in seen: continue  # 別の記録に写された同じ発言・応答（会話の複製・再開）
            seen.add(k)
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
    L += ["", "注：人の介入＝ユーザーの発言（常駐の監視・交代が自動で送った発言を除く）．重み付き＝入力 1・キャッシュ書き 1.25・キャッシュ読み 0.1・出力 5（Sonnet 0.6・Haiku 0.2）の価格比．",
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
