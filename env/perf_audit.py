"""AROS の性能監査（決定論的．LLM を使わない）．Claude Code の会話の記録（~/.claude/projects）から実測する．
使い方：python -X utf8 perf_audit.py [--days 1] [--root <記録のフォルダ>] [--out <出力フォルダ>] [--theme <テーマのフォルダ>] [--json]
測るもの（12/14 ユーザーの指示 1〜10 に対応）：
- 主管（ユーザーが開いた会話）と内部エージェント（subagents/）を分けた入力・キャッシュ読み・キャッシュ書き・出力のトークン
- 使用枠への重み付きの量（入力 1，キャッシュ書き 5 分 1.25・1 時間 2，キャッシュ読み 0.1（Opus・Sonnet 5.5/5.6 は 0.05，Fable・Mythos 5.1/5.2 は 0.025），出力 5．Anthropic の価格比．perf_compare と同じ）
- 文脈の大きさの推移（1 応答ごとの入力系の合計），交代の目安（既定 180k．ctx_guard.limits）を超えた応答の数，要約（compact）の回数
- キャッシュの効き（読み／入力系），作り直し（2 応答目以降でキャッシュ書きが 50k 超）の回数と直前の空き時間
- 同じファイルの読み直し，内部エージェントの起動（役割・モデル），同時に動いた内部エージェントの最大数
- 応答の間の 5 分を超える空き（待ち）と実働時間
ファイルごとの集計は，読み終えた所までが前回と同じ中身（指紋）なら使い回し，増えた分だけ読む（UD-053）．"""
import argparse, datetime, glob, hashlib, json, os, sys, time
from collections import Counter, defaultdict

W = {"input": 1.0, "cache_write": 1.25, "cache_read": 0.1, "output": 5.0}
W_1H = 2.0  # 1 時間のキャッシュ書き（usage の内訳で分ける．内訳の無い記録は 5 分とみなす．perf_compare の票 13 と同じ．A16-M08）
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ctx_guard import limits  # 交代の目安は全部品で 1 か所（査読 C03）
from perf_compare import read_w  # キャッシュの読みの重みは全部品で 1 か所
ROT = int(os.environ.get("AROS_PERF_ROTATE_TOKENS") or limits()[0])
VER = f"7-{ROT}"  # 7：キャッシュの読みの重みをモデル別に．目安を変えたら超過の回数を数え直す（A16-M09）．6：同じ応答の再出現で全ての指標を更新・行の位置の鍵・1 時間の書き込み．5：時刻の区切りを 1 時間に，同じ応答は最後の値，ID の欠けは requestId・uuid（査読 M01・M04・M05）


def is_prompt(o):  # ユーザーの発言の定義（aros.py の usage_of と同じ．査読 M11）
    if o.get("type") != "user" or o.get("isSidechain") or o.get("isMeta") or o.get("isCompactSummary"): return False
    m = (o.get("message") or {}).get("content")
    return isinstance(m, str) or (isinstance(m, list) and any(isinstance(x, dict) and x.get("type") == "text" for x in m) and not any(isinstance(x, dict) and x.get("type") == "tool_result" for x in m))


def rid(o, pos):  # 応答の ID（欠けたら requestId・uuid・行の位置．査読 M05・A16-H10）
    m = o.get("message") or {}
    return m.get("id") or o.get("requestId") or o.get("uuid") or f"@{pos}"


def ts(t):
    try: return datetime.datetime.fromisoformat(str(t).replace("Z", "+00:00")).timestamp()
    except Exception: return None


TOK = ("input", "cache_read", "cache_write", "output", "cache_write_1h", "cache_read_w")
KEYS = ("turns", *TOK, "over_rot", "compacts", "cache_breaks", "reads", "reread", "user_prompts", "busy_s", "idle_s")


def _day(t): return str(int(t // 3600)) if t else "不明"  # 区切りは 1 時間（UTC の時刻の時）．名前は互換のため _day のまま


def summarize(path, st=None):
    """前回の続き（st["offset"]）から読み，日ごとの集計（st["days"]）に足す．記録は追記だけなので増えた分だけ読めばよい"""
    st = st or {"path": path.replace("\\", "/"), "sub": "/subagents/" in path.replace("\\", "/"), "offset": 0, "seen": {}, "files": {}, "tools": [],
                "last_t": None, "turn_no": 0, "cwd": None, "days": {}, "t0": None, "t1": None}
    seen, files, tools = dict(st["seen"]), Counter(st["files"]), dict.fromkeys(st["tools"])
    with open(path, "rb") as f:
        f.seek(st["offset"])
        for raw in f:
            if not raw.endswith(b"\n"): break  # 書きかけの行は次回に読む
            pos = st["offset"]; st["offset"] += len(raw)
            if b'"type"' not in raw: continue
            try: o = json.loads(raw.decode("utf-8", "replace"))
            except Exception: continue
            if o.get("cwd") and not st["cwd"]: st["cwd"] = o["cwd"]
            t = ts(o.get("timestamp"))
            if t: st["t0"] = t if st["t0"] is None else min(st["t0"], t); st["t1"] = t if st["t1"] is None else max(st["t1"], t)
            D = st["days"].setdefault(_day(t or st["last_t"]), {k: 0 for k in KEYS} | {"ctx_max": 0, "models": {}, "agents": {}, "agent_models": {}, "tools": {}, "break_gaps": [], "ctx_series": []})
            if o.get("isCompactSummary"): D["compacts"] += 1
            ty = o.get("type"); m = o.get("message") or {}
            if is_prompt(o): D["user_prompts"] += 1
            if ty != "assistant": continue
            for c in m.get("content") or []:
                if isinstance(c, dict) and c.get("type") == "tool_use":
                    if c.get("id"):
                        if c["id"] in tools: continue  # 同じ道具の呼び出しの再出現は 1 回（A16-H11）
                        tools[c["id"]] = None
                    n = c.get("name", ""); D["tools"][n] = D["tools"].get(n, 0) + 1; inp = c.get("input") or {}
                    if n == "Read":
                        D["reads"] += 1; fp = str(inp.get("file_path", "")) + "|" + str(inp.get("offset", "")); files[fp] += 1
                        if files[fp] > 1: D["reread"] += 1
                    if n in ("Agent", "Task"):
                        a = inp.get("subagent_type") or "general-purpose"; D["agents"][a] = D["agents"].get(a, 0) + 1
                        mm = inp.get("model") or "既定"; D["agent_models"][mm] = D["agent_models"].get(mm, 0) + 1
            u = m.get("usage"); mid = rid(o, pos)
            if not u: continue
            i, cr, cw, out = (u.get("input_tokens") or 0), (u.get("cache_read_input_tokens") or 0), (u.get("cache_creation_input_tokens") or 0), (u.get("output_tokens") or 0)
            b = u.get("cache_creation"); c1 = min(cw, (b.get("ephemeral_1h_input_tokens") or 0) if isinstance(b, dict) else 0)
            ctx = i + cr + cw; val = [i, cr, cw, out, c1, cr * read_w(m.get("model"))]
            if mid in seen:  # 同じ応答の行が重ねて出たら最後の値を採る（前の値を引いて足し直す．aros.py の usage_of と同じ．査読 M04）
                hk, pv, no, ix = seen[mid]; P = st["days"][hk]; old = sum(pv[:3])  # 文脈の最大・超過・作り直しも同じ応答の最後の値へ（A16-H11）
                for k, a, z in zip(TOK, pv, val): P[k] += z - a
                P["over_rot"] += (ctx > ROT) - (old > ROT)
                if no > 1: P["cache_breaks"] += (cw > 50000) - (pv[2] > 50000)
                if ix is not None: P["ctx_series"][ix][1] = ctx
                seen[mid] = [hk, val, no, ix]
                if ctx >= P["ctx_max"]: P["ctx_max"] = ctx
                elif old == P["ctx_max"]: P["ctx_max"] = max(sum(s[1][:3]) for s in seen.values() if s[0] == hk)
                continue
            st["turn_no"] += 1; hk = _day(t or st["last_t"]); ix = len(D["ctx_series"]) if st["turn_no"] % 3 == 1 and len(D["ctx_series"]) < 600 else None
            seen[mid] = [hk, val, st["turn_no"], ix]
            D["turns"] += 1; mo = m.get("model", "?"); D["models"][mo] = D["models"].get(mo, 0) + 1
            D["input"] += i; D["cache_read"] += cr; D["cache_write"] += cw; D["output"] += out; D["cache_write_1h"] += c1; D["cache_read_w"] += val[5]
            if t: D["t0"] = t if not D.get("t0") else min(D["t0"], t); D["t1"] = t if not D.get("t1") else max(D.get("t1") or t, t)
            D["ctx_max"] = max(D["ctx_max"], ctx)
            if ctx > ROT: D["over_rot"] += 1
            if st["turn_no"] > 1 and cw > 50000:
                D["cache_breaks"] += 1
                if st["last_t"] and t and len(D["break_gaps"]) < 50: D["break_gaps"].append(round(t - st["last_t"]))
            if t:
                if st["last_t"]:
                    g = max(0, t - st["last_t"]); D["busy_s" if g <= 300 else "idle_s"] += g  # 時刻の逆転した記録は間隔 0（A16-M07）
                st["last_t"] = max(t, st["last_t"] or t)
            if ix is not None: D["ctx_series"].append([round(t) if t else None, ctx])
    if len(seen) > 20000: seen = dict(list(seen.items())[-20000:])
    st["seen"] = seen; st["files"] = dict(files); st["tools"] = list(tools)[-20000:]
    return st


def stamp(path, n):
    """記録の先頭から n バイトまでの指紋：等間隔の 16 か所（先頭と末尾を含む）の 4 KB ずつ．修復・復元・置き換えを見つけて数え直す（A16-H12）"""
    h = hashlib.sha1(str(n).encode())
    with open(path, "rb") as f:
        for p in sorted({max(0, n - 4096) * k // 15 for k in range(16)}): f.seek(p); h.update(f.read(min(4096, n - p)))
    return h.hexdigest()


def fresh(c, path):
    """キャッシュの続きから読めるか：版が同じで，読み終えた所までの中身が同じ．大きさが同じで時刻だけ違うものは中の書き換えとみなして数え直す"""
    try:
        s = os.stat(path); n = c["st"]["offset"]
        return c.get("_v") == VER and n <= s.st_size and not (s.st_size == c["sz"] and s.st_mtime_ns != c["mt"]) and c["fp"] == stamp(path, n)
    except (KeyError, TypeError, AttributeError, OSError): return False


def window(st, days_set):
    """日ごとの集計から，対象の日だけを合わせた 1 本の要約を作る"""
    s = {k: 0 for k in KEYS} | {"path": st["path"], "sub": st["sub"], "cwd": st["cwd"], "ctx_max": 0, "models": Counter(), "agents": Counter(),
                                 "agent_models": Counter(), "tools": Counter(), "break_gaps": [], "ctx_series": [], "t0": None, "t1": None}
    for d, D in st["days"].items():
        if d not in days_set: continue
        for k in KEYS: s[k] += D[k]
        s["ctx_max"] = max(s["ctx_max"], D["ctx_max"]); s["break_gaps"] += D["break_gaps"]; s["ctx_series"] += D["ctx_series"]
        for k in ("models", "agents", "agent_models", "tools"): s[k].update(D[k])
        if D.get("t0"): s["t0"] = D["t0"] if s["t0"] is None else min(s["t0"], D["t0"])  # 対象の時間の中の最初と最後（H05）
        if D.get("t1"): s["t1"] = D["t1"] if s["t1"] is None else max(s["t1"], D["t1"])
    return s if s["turns"] or s["user_prompts"] else None


def weighted(s): return sum(W[k] * s[k] for k in W if k != "cache_read") + s["cache_read_w"] + (W_1H - W["cache_write"]) * s["cache_write_1h"]


def max_parallel(subs):
    ev = sorted(e for x in subs if x["t0"] and x["t1"] for e in ((x["t0"], 1), (max(x["t1"], x["t0"] + 0.001), -1)))  # 記録の時刻が 1 つだけのものも 1 本（時刻の刻みは 1 ミリ秒．A16-M06）
    cur = best = 0
    for _, d in ev: cur += d; best = max(best, cur)
    return best


def audit(root, days, cache_path=None, theme=None):
    lim = time.time() - days * 86400
    days_set = {str(h) for h in range(int(lim // 3600) + 1, int(time.time() // 3600) + 1)}  # 直近 days×24 時間（1 時間の区切り．端の 1 時間未満は含めない．査読 M01）
    fs = [f for f in glob.glob(os.path.join(root, "*", "*.jsonl")) + glob.glob(os.path.join(root, "*", "*", "subagents", "*.jsonl")) if os.path.getmtime(f) >= lim]
    cache = {}
    if cache_path and os.path.exists(cache_path):
        try: cache = json.load(open(cache_path, encoding="utf-8"))
        except Exception: cache = {}
    S, t_start, hit = [], time.time(), 0
    for f in fs:
        c = cache.get(f); s0 = os.stat(f)  # 時刻は読む前のもの：読む間の追記は次回に続きとして読む
        if c and fresh(c, f): hit += 1; stt = summarize(f, c["st"])
        else: stt = summarize(f)
        cache[f] = {"_v": VER, "sz": s0.st_size, "mt": s0.st_mtime_ns, "fp": stamp(f, stt["offset"]), "st": stt}
        w = window(stt, days_set)
        if w: S.append(w)
    if cache_path:
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        tmp = cache_path + ".tmp"; json.dump(cache, open(tmp, "w", encoding="utf-8"), ensure_ascii=False); os.replace(tmp, cache_path)
    if theme:
        tn = os.path.normcase(os.path.abspath(theme)); S = [s for s in S if s["cwd"] and (os.path.normcase(os.path.abspath(s["cwd"])) + os.sep).startswith(tn + os.sep)]
    main = [s for s in S if not s["sub"]]; subs = [s for s in S if s["sub"]]
    def tot(L):
        d = {k: sum(x[k] for x in L) for k in (*TOK, "turns", "reads", "reread", "cache_breaks", "over_rot", "compacts", "user_prompts")}
        d["weighted"] = round(sum(weighted(x) for x in L)); ins = d["input"] + d["cache_read"] + d["cache_write"]
        d["cache_hit"] = round(d["cache_read"] / ins, 3) if ins else None; d["sessions"] = len(L)
        d["busy_h"] = round(sum(x["busy_s"] for x in L) / 3600, 2); d["idle_h"] = round(sum(x["idle_s"] for x in L) / 3600, 2)
        return d
    TM, TS = tot(main), tot(subs)
    models = defaultdict(lambda: [0, 0]); role_model = Counter(); agents = Counter()
    for x in S:
        for m, n in x["models"].items(): models[m][1 if x["sub"] else 0] += n
        for a, n in x["agents"].items(): agents[a] += n
        for m, n in x["agent_models"].items(): role_model[m] += n
    top = sorted(main, key=weighted, reverse=True)[:8]
    flags = []
    for x in main:
        name = os.path.basename(x["path"])[:8] + "（" + (os.path.basename(x["cwd"] or "") or "?") + "）"
        if x["over_rot"] >= 20: flags.append(f"主管の肥大化：{name} が交代の目安 {ROT:,} を超えた応答 {x['over_rot']} 回，最大 {x['ctx_max']:,}，要約 {x['compacts']} 回．交代（aros.py rotate）で新しい会話へ移る")
        ins = x["input"] + x["cache_read"] + x["cache_write"]
        if x["turns"] >= 50 and ins and x["cache_read"] / ins < 0.8: flags.append(f"キャッシュの効きが低い：{name} {x['cache_read'] / ins:.0%}（作り直し {x['cache_breaks']} 回．空き時間 5 分超で失効が主因か：{sorted(x['break_gaps'])[-3:]} 秒）")
        if x["reads"] >= 20 and x["reread"] / x["reads"] > 0.25: flags.append(f"重複読み込み：{name} 読み {x['reads']} 回のうち再読 {x['reread']} 回")
    mp = max_parallel(subs)
    if mp > 4: flags.append(f"内部エージェントの同時実行が最大 {mp}（推奨の上限 4 を超える）")
    if TS["weighted"] and TM["weighted"] and TS["weighted"] > 1.5 * TM["weighted"]: flags.append(f"内部エージェントの消費が主管の {TS['weighted'] / TM['weighted']:.1f} 倍：役割ごとのモデルの選択（Haiku・Sonnet で足りる調査）を見直す")
    return {"generated": datetime.datetime.now().isoformat(timespec="seconds"), "days": days, "files": len(fs), "cache_reused": hit,
            "elapsed_s": round(time.time() - t_start, 1), "rotate_tokens": ROT, "main": TM, "sub": TS,
            "sub_share_weighted": round(TS["weighted"] / (TS["weighted"] + TM["weighted"]), 3) if (TS["weighted"] + TM["weighted"]) else None,
            "models": {k: {"主管": v[0], "内部": v[1]} for k, v in models.items()}, "agents_by_role": dict(agents), "agent_model_param": dict(role_model),
            "max_parallel_subagents": mp, "hours_counted": len(days_set), "window": [datetime.datetime.fromtimestamp(int(min(days_set, key=int)) * 3600).isoformat(timespec="minutes"), datetime.datetime.now().isoformat(timespec="minutes")] if days_set else None, "flags": flags,
            "top_main": [{"session": os.path.basename(x["path"])[:-6], "cwd": x["cwd"], "turns": x["turns"], "weighted": round(weighted(x)), "ctx_max": x["ctx_max"], "tools": dict(Counter(x["tools"]).most_common(6)),
                          "over_rot": x["over_rot"], "compacts": x["compacts"], "cache_hit": round(x["cache_read"] / max(1, x["input"] + x["cache_read"] + x["cache_write"]), 3),
                          "cache_breaks": x["cache_breaks"], "reread": x["reread"], "busy_h": round(x["busy_s"] / 3600, 2), "ctx_series": x["ctx_series"]} for x in top]}


def to_md(r):
    f = lambda n: f"{n:,}" if isinstance(n, int) else str(n)
    L = [f"# 性能監査（対象 {r['window'][0] if r.get('window') else '?'}〜{r['window'][1] if r.get('window') else '?'}，{r['generated']}，記録 {r['files']} 本，使い回し {r['cache_reused']}，{r['elapsed_s']} s）", "",
         "## 1. 主管と内部エージェント", "| | 会話 | 応答 | 入力 | キャッシュ読み | キャッシュ書き | 出力 | 重み付き | キャッシュの効き | 実働 h | 待ち h |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for k, n in (("main", "主管"), ("sub", "内部")):
        x = r[k]; L.append(f"| {n} | {x['sessions']} | {f(x['turns'])} | {f(x['input'])} | {f(x['cache_read'])} | {f(x['cache_write'])} | {f(x['output'])} | {f(x['weighted'])} | {x['cache_hit']} | {x['busy_h']} | {x['idle_h']} |")
    L += ["", f"内部エージェントの重み付きの割合：{r['sub_share_weighted']}．同時実行の最大：{r['max_parallel_subagents']}．", "",
          "## 2. 警告（自動の判定）"] + (["- " + x for x in r["flags"]] or ["- なし"]) + \
         ["", "## 3. 重い主管の会話（重み付きの上位）", "| 会話 | 場所 | 応答 | 重み付き | 文脈の最大 | 目安超え | 要約 | キャッシュの効き | 作り直し | 再読 | 実働 h |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for x in r["top_main"]:
        L.append(f"| {x['session'][:8]} | {os.path.basename(x['cwd'] or '')} | {x['turns']} | {f(x['weighted'])} | {f(x['ctx_max'])} | {x['over_rot']} | {x['compacts']} | {x['cache_hit']} | {x['cache_breaks']} | {x['reread']} | {x['busy_h']} |")
    L += ["", "## 4. モデル（応答の数）", "| モデル | 主管 | 内部 |", "|---|---|---|"] + [f"| {k} | {v['主管']} | {v['内部']} |" for k, v in r["models"].items()]
    L += ["", f"内部エージェントの役割：{r['agents_by_role']}．起動時に指定したモデル：{r['agent_model_param']}．",
          "", "注：重み付き＝入力 1，キャッシュ書き 1.25（1 時間の書き込みは 2），キャッシュ読み 0.1（Opus・Sonnet 5.5/5.6 は 0.05，Fable・Mythos 5.1/5.2 は 0.025），出力 5 の価格比による換算（使用枠の消費の目安）．検証済みの成果あたりの効率は aros.py report の完了票と合わせて見る．"]
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--days", type=float, default=1); ap.add_argument("--root", default=os.environ.get("AROS_TRANSCRIPTS") or os.path.expanduser("~/.claude/projects"))
    ap.add_argument("--out"); ap.add_argument("--theme"); ap.add_argument("--json", action="store_true"); ap.add_argument("--cache")
    a = ap.parse_args()
    r = audit(a.root, a.days, a.cache, a.theme)
    if a.out:
        os.makedirs(a.out, exist_ok=True); stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M")
        json.dump(r, open(os.path.join(a.out, f"perf_{stamp}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        open(os.path.join(a.out, "perf_latest.md"), "w", encoding="utf-8").write(to_md(r))
        json.dump(r, open(os.path.join(a.out, "perf_latest.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    sys.stdout.write(json.dumps(r, ensure_ascii=False) if a.json else to_md(r))


if __name__ == "__main__":
    main()
