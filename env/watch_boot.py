"""常駐の監視の起動台本：回帰試験に合格した指紋の aros.py だけを動かす（票 63・LESSON-031）．
配布前検査に合格した時だけ ~/.aros/env へ写る．本体の aros.py は，合格を確かめる前に 1 行も実行しない．
読んだ内容の指紋を確かめ，その内容をそのまま実行する（確認と実行の間の差し替えが効かない）．標準の部品だけを使う．
使い方：watch_boot.py account-watch [--once]"""
import hashlib, json, os, sys, threading, time


def _cfg():
    try: d = json.loads(_read(os.environ.get("AROS_CONFIG") or os.path.join(os.path.expanduser("~"), ".aros", "config.json")))
    except (OSError, ValueError): d = {}
    return d if isinstance(d, dict) else {}


def _read(p):
    """置き換えの最中の一時的な拒否は，約 2 秒まで読み直す"""
    for i in range(11):
        try:
            with open(p, "rb") as f: return f.read()
        except FileNotFoundError: raise
        except OSError:
            if i == 10 or os.path.isdir(p): raise
            time.sleep(0.2)


def places():
    """(本体, 共通の台帳, 状態) のフォルダ．aros.py と同じ優先順"""
    c, h = _cfg(), os.path.expanduser("~")
    return (os.environ.get("AROS_HOME") or c.get("home"), os.environ.get("AROS_SHARED") or c.get("shared") or os.path.join(h, ".aros", "shared"),
            os.environ.get("AROS_STATE_DIR") or os.path.join(h, ".aros"))


def sha(b): return hashlib.sha256(b.replace(b"\r\n", b"\n")).hexdigest()


def _json(p):
    try: d = json.loads(_read(p))
    except (OSError, ValueError): d = None
    return d if isinstance(d, dict) else {}


def approved(shared):
    """合格した指紋の集合：版ごとの記録（releases.json）と，消えない一覧（approved.json）．版ごとの記録は，同じ版の再検査で上書きされる"""
    r = {v.get("sha") for v in _json(os.path.join(shared, "releases.json")).values() if isinstance(v, dict) and v.get("ok") is True and isinstance(v.get("sha"), str)}
    return {x for x in r | set(_json(os.path.join(shared, "approved.json"))) if len(x) == 64}


_SYN = {}  # 中身の指紋 → 構文が正しいか


def pick(home, shared, state):
    """動かす版．{"file": 読んだファイル, "as": __file__ として名乗る場所, "data": 中身, "sha": 指紋, "why": 許可|合格|なし}．読めるものが 1 つも無ければ None．
    順：(1) 理由を記録して許した本体（watch-allow．指紋が一致する間だけ） (2) 配った写し (3) 本体 (4) 前に動かした合格版の控え．
    どれも合格していない時だけ，監視を 0 本にしないため，写し，本体，控えの順に，合格を確かめずに使う（why＝なし．必ず知らせる）．合格の記録そのものが読めない時は，置いた時に合格を確かめた控えを先にする．
    動かして例外で落ちた版（watch_skip.json）は，許可なら使わず，合格なら 6 時間は後に回し，なしなら後に回す"""
    body, copy, keep = os.path.join(home, "aros.py"), os.path.join(home, ".aros", "aros.py"), os.path.join(state, "watch_good.py"); got = {}
    for p in (copy, body, keep):
        try:
            b = _read(p); got[p] = {"file": p, "as": p if p != keep else copy if os.path.isdir(os.path.dirname(copy)) else body, "data": b, "sha": sha(b)}
        except OSError: pass
    def use(p, why):  # 構文の確認は選ぶ物だけに行う（監視が周回ごとに呼ぶので，全部を確かめると CPU を使い続ける）．同じ中身は 1 回だけ
        if p not in got: return None
        if got[p]["sha"] not in _SYN:
            try: compile(got[p]["data"], p, "exec"); _SYN[got[p]["sha"]] = True
            except (SyntaxError, ValueError): _SYN[got[p]["sha"]] = False
        return dict(got[p], why=why) if _SYN[got[p]["sha"]] else None
    a = _json(os.path.join(shared, "watch_allow.json")); al = a.get("sha"); skip = _json(os.path.join(state, "watch_skip.json"))
    good = approved(shared); ok = [(body, "許可")] if body in got and al and al == got[body]["sha"] and _skip(skip, al)[0] != _allow_id(a) else []
    ok += sorted(((p, "合格") for p in (copy, body, keep) if p in got and got[p]["sha"] in good), key=lambda x: time.time() - _skip(skip, got[x[0]]["sha"])[1] < 21600) + sorted(((p, "なし") for p in ((copy, body, keep) if good else (keep, copy, body)) if p in got), key=lambda x: got[x[0]]["sha"] in skip)
    return next((r for r in (use(p, w) for p, w in ok) if r), None)


def _allow_id(a): return str(a.get("t") or "許可")


def _skip(skip, h):
    """落ちた版 h の (許可の印, 落ちた時刻)．無い・壊れていれば (None, 0)"""
    v = skip.get(h); return (v[0], v[1]) if isinstance(v, list) and len(v) == 2 and isinstance(v[1], (int, float)) and v[1] <= time.time() + 60 else (None, 0)


def keep_good(state, t, every=60.0, need=5):
    """監視の権利証（account_watch.pid）を自分の名で持ったまま need 回続けて動いていれば，控え watch_good.py を今の版に替える．
    実行の前に替えると，起動で落ちる版が良い控えを消す（監査 3-中2）"""
    k = os.path.join(state, "watch_good.py"); n = 0
    while n < need:
        time.sleep(every)
        try: n = n + 1 if int(_read(os.path.join(state, "account_watch.pid"))) == os.getpid() else 0
        except (OSError, ValueError): n = 0
    try:
        if not os.path.exists(k) or sha(_read(k)) != t["sha"]:
            with open(f"{k}.{os.getpid()}", "wb") as f: f.write(t["data"])
            os.replace(f"{k}.{os.getpid()}", k)
    except OSError as e: print(f"合格版の控えを置けない：{type(e).__name__}: {e}", file=sys.stderr)


def _failed(shared, state, t, say):
    """動かした版が例外で落ちた：覚えておき，次の起動（タスクの周期）で他の版を選ぶ．許し直せば（watch-allow）また使う"""
    import traceback
    say(f"{t['why']}の版 {t['file']}（指紋 {t['sha'][:12]}）が落ちた．次の起動では他の版を先に選ぶ：\n{traceback.format_exc()[-3000:]}")
    p = os.path.join(state, "watch_skip.json"); a = _json(os.path.join(shared, "watch_allow.json")) if t["why"] == "許可" else {}
    try:
        with open(f"{p}.{os.getpid()}", "w", encoding="utf-8") as f: json.dump(dict(list(_json(p).items())[-20:], **{t["sha"]: [_allow_id(a), time.time()]}), f)
        os.replace(f"{p}.{os.getpid()}", p)
    except OSError as e: say(f"落ちた版を覚えられない：{type(e).__name__}: {e}")


def main():
    home, shared, state = places(); os.makedirs(state, exist_ok=True)
    if sys.stderr is None or sys.stdout is None:  # pythonw では出力先が無い．account_watch の中で開くより前の知らせを失わない
        lp = os.path.join(state, "account_watch.log")
        try:  # 1 MB を超えた記録は .old へ移す．この後は aros.py の側（_watch_log）が開く機会が無いので，ここで行う．動いている監視が開いている間は拒否されるので，続きに書く
            if os.path.getsize(lp) > 1_000_000: os.replace(lp, lp + ".old")
        except OSError: pass
        f = open(lp, "a", encoding="utf-8", buffering=1); sys.stdout = sys.stdout or f; sys.stderr = sys.stderr or f
        print(time.strftime("%Y-%m-%dT%H:%M:%S"), f"起動 pid {os.getpid()}", file=f)
    say = lambda m: print(time.strftime("%Y-%m-%dT%H:%M:%S"), m, file=sys.stderr)
    t = pick(home, shared, state) if home else None
    if not t: say(f"監視を始められない：本体 {home} に読める aros.py が無い"); return 1
    if t["why"] == "なし": say(f"合格した版の aros.py が無い：監視を 0 本にしないため，合格を確かめずに {t['file']} で動く（指紋 {t['sha'][:12]}）")
    elif t["why"] == "許可": say(f"緊急の許可（watch-allow）により，検査の前の {t['file']} で動く（指紋 {t['sha'][:12]}）")
    elif not t["file"].endswith("watch_good.py"):
        threading.Thread(target=keep_good, args=(state, t), daemon=True, name="aros-keep-good").start()
    else: say("写しも本体も合格した版でない：前に動かした合格版の控えで動く")
    g = sys.modules["__main__"].__dict__; d = t["as"]; code = compile(t["data"], d, "exec")
    sys.argv[0] = d; sys.path[0] = os.path.dirname(d); g.update(__file__=d, __doc__=None, AROS_BOOT_SHA=t["sha"])
    try: exec(code, g)
    except Exception:
        _failed(shared, state, t, say); return 1
    return 0


if __name__ == "__main__": sys.exit(main())
