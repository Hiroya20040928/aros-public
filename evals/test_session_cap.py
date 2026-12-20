"""票 22 の試験：利用制限の解除の後の再開で，同時に動く会話を上限（設定 max_active）までに抑える．
(a) 空きは上限から直近に動いた会話の数を引いた値．(b) 上限が未設定・誤った値なら上限なし（票 23．12/18 ユーザー「同時に動くのを抑える必要はない」）．
(c) 空きが 1 なら 3 件の止まった会話のうち 1 件だけ再開し，早く止まった会話を先にする．残りは次の周期に回す（消さない）．
(d) 空きが 0 なら 1 件も送らず，待ちの理由を 1 回だけ記録する．"""
import importlib.util, json, os, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ok = True


def chk(name, cond):
    global ok
    print(("合格 " if cond else "不合格 ") + name); ok &= bool(cond)


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
    tr = os.path.join(d, "projects"); sd = os.path.join(d, "state"); os.makedirs(sd); os.makedirs(os.path.join(tr, "p"))
    os.environ.update(AROS_RESUME_GAP_S="0", AROS_STATE_DIR=sd, AROS_SHARED=os.path.join(d, "shared"), AROS_CLAUDE_JSON=os.path.join(d, "cj.json"), AROS_TRANSCRIPTS=tr, AROS_LIMIT_SCAN_S="0", AROS_LIMIT_GRACE_S="0")
    sp = importlib.util.spec_from_file_location("aros_cap", os.path.join(ROOT, "aros.py")); A = importlib.util.module_from_spec(sp); sp.loader.exec_module(A)
    for i in range(2):  # 直近に動いた会話 2 件（フォルダは別）
        w = os.path.join(d, f"w{i}"); os.makedirs(w); sid = f"{i}{i}{i}{i}{i}{i}{i}{i}-0000-4000-8000-00000000000{i}"
        open(os.path.join(tr, "p", sid + ".jsonl"), "w", encoding="utf-8").write(json.dumps({"type": "user", "cwd": w, "sessionId": sid}) + "\n")
    A.CFG["max_active"] = 3; chk("(a) 空き＝上限 3 − 動いている 2", A._resume_slots() == 1)
    A.CFG["max_active"] = "x"; chk("(b) 上限の誤りは上限なし", A._resume_slots() >= 10 ** 5)
    A.CFG["max_active"] = 0; chk("(b2) 0 も上限なし", A._resume_slots() >= 10 ** 5)
    A.CFG.pop("max_active"); chk("(b3) 未設定は上限なし（既定）", A._resume_slots() >= 10 ** 5)
    for j in range(2):  # (a2) 同じフォルダで同時に動く 2 本も 2 と数える（監査 wip22b-中）
        sid = f"aaaaaaa{j}-0000-4000-8000-00000000000{j}"
        open(os.path.join(tr, "p", sid + ".jsonl"), "w", encoding="utf-8").write(json.dumps({"type": "user", "cwd": os.path.join(d, "w0"), "sessionId": sid}) + "\n")
    A.CFG["max_active"] = 5; chk("(a2) 同じフォルダの同時の 2 本も別に数える（4 本で空き 1）", A._resume_slots() == 1 and len(A._active_latest(600)) == 2)
    os.environ["AROS_ACTIVE_S"] = "x"; chk("(a3) AROS_ACTIVE_S の誤りは既定 600 秒で落ちない", A._resume_slots() == 1); os.environ.pop("AROS_ACTIVE_S")
    for j in range(2): os.remove(os.path.join(tr, "p", f"aaaaaaa{j}-0000-4000-8000-00000000000{j}.jsonl"))

    sent = []
    tg = [{"sid": f"s{k}", "jsonl": "x", "cwd": d, "reset": time.time() - 100 * (3 - k), "kind": "five_hour"} for k in range(3)]  # s0 が最も早く止まった
    A.limit_targets = lambda *a, **k: [dict(x) for x in tg]; A.limit_resume = lambda o: (sent.append(o["sid"]), f"{o['sid']}：再開した")[1]
    A.gui_busy = lambda: None; A.screen_usable = lambda: True; A.acct_now = lambda: "acct"; A._accepted_from = A._pending_from = lambda s: None
    A.gui_release = lambda: None
    A.CFG["max_active"] = 3; A._active_all = lambda within_s=3600: [1, 2]
    st, log = {}, []; A._limit_tick(st, log); log1 = list(log)
    chk("(c) 空き 1：1 件だけ再開し，早く止まった s0 から", sent == ["s0"])
    chk("(c2) 残りの 2 件は次の周期のために残る", set(k for k, o in st["limits"].items() if o.get("n", 0) < 5) == {"s1", "s2"})
    A._active_all = lambda within_s=3600: [1, 2, 3]; sent.clear(); log.clear()
    A._limit_tick(st, log); A._limit_tick(st, log)
    chk("(d) 空き 0：送らない", sent == [])
    chk("(d2) 待ちの理由は会話ごとに 1 回だけ記録（1 回目の周期で 2 件，以後は重ねない）", sum("上限" in m for m in log1) == 2 and sum("上限" in m for m in log) == 0)
    A._active_all = lambda within_s=3600: []; A._limit_tick(st, log)
    chk("(e) 空きが戻れば残りを再開", sorted(sent) == ["s1", "s2"])

    # (g) 飢餓の防止：上限で 30 分以上待った会話は，周期あたり 1 件だけ上限を越えて通す（監査 V-wip22b-1）
    tg[:] = [{"sid": f"g{k}", "jsonl": "x", "cwd": d, "reset": time.time() - 100 * (3 - k), "kind": "five_hour"} for k in range(3)]
    A._active_all = lambda within_s=3600: [1, 2, 3]; st, log = {}, []; sent.clear()
    A._limit_tick(st, log); chk("(g1) 待ち始め：送らない", sent == [])
    for o in st["limits"].values(): o["cap_t"] -= 1801
    A._limit_tick(st, log); chk("(g2) 30 分を過ぎたら 1 件だけ（早く止まった g0）", sent == ["g0"])
    A._limit_tick(st, log); chk("(g3) 次の周期も 1 件だけ", sent == ["g0", "g1"])

    # (h) 解除の後に記録が進んだ 5 時間枠の停止は外し，「続き」を再送しない（監査 V-wip22b-1）
    jl = os.path.join(d, "h.jsonl"); open(jl, "w").close()
    st = {"limits": {"h0": {"sid": "h0", "jsonl": jl, "cwd": d, "reset": time.time() - 600, "quota": True, "n": 1}}}
    tg.clear(); A._limit_tick(st, [])
    chk("(h1) 解除の後に記録が進んだ会話は外す", "h0" not in st["limits"])
    os.utime(jl, (time.time() - 3600,) * 2); st["limits"]["h0"] = {"sid": "h0", "jsonl": jl, "cwd": d, "reset": time.time() - 600, "quota": True, "n": 1}
    A._limit_tick(st, []); chk("(h2) 進んでいなければ送り終えるまで残す", "h0" in st["limits"])

    chk("(h3) 項の作成の直後の書き込みでは外さない（再監査-3）", (st["limits"].__setitem__("h1", {"sid": "h1", "jsonl": jl, "cwd": d, "reset": time.time() - 600, "found_t": time.time(), "quota": True, "n": 1}), os.utime(jl, None), A._limit_tick(st, []), "h1" in st["limits"])[-1])
    st["limits"]["h1"]["found_t"] = time.time() - 90000; os.utime(jl, (time.time() - 99999,) * 2); A._limit_tick(st, [])
    chk("(h4) 24 時間を過ぎた 5 時間枠の停止の項は外す", "h1" not in st["limits"])

    # (g4)-(g6) 再監査-1,2：cap_t は空きのある周期で消す．画面が使用中の間は上限を越える枠を使わない
    A.limit_resume = lambda o: (sent.append(o["sid"]), f"{o['sid']}：再開した")[1]
    tg[:] = [{"sid": f"c{k}", "jsonl": "x", "cwd": d, "reset": time.time() - 100 * (3 - k), "kind": "five_hour"} for k in range(2)]
    A._active_all = lambda within_s=3600: [1, 2, 3]; st, sent[:] = {}, []
    A._limit_tick(st, []); st["limits"]["c0"]["cap_t"] -= 1801; st["limits"]["c1"]["cap_t"] -= 1801
    A._active_all = lambda within_s=3600: [1, 2]; A.gui_busy = lambda: "他"; A._limit_tick(st, [])
    chk("(g4) 空きのある周期で cap_t を消す", all("cap_t" not in o for o in st["limits"].values()) and sent == [])
    A._active_all = lambda within_s=3600: [1, 2, 3]; A.gui_busy = lambda: None; A._limit_tick(st, [])
    chk("(g5) 古い cap_t で即座に上限を越えない", sent == [])
    for o in st["limits"].values(): o["cap_t"] -= 1801
    A.gui_busy = lambda: "他"; lg = []; A._limit_tick(st, []); A._limit_tick(st, lg)
    chk("(g6) 画面が使用中なら越えず，越える旨の記録も出さない", sent == [] and not any("越えて" in m for m in lg))
    A.gui_busy = lambda: None

    # (i) 引き継ぎが未成立なら枠を使わない（監査 V-wip22b-3）
    tg[:] = [{"sid": f"i{k}", "jsonl": "x", "cwd": d, "reset": time.time() - 100 * (3 - k), "kind": "five_hour"} for k in range(2)]
    A._active_all = lambda within_s=3600: [1, 2]; sent.clear()
    A.limit_resume = lambda o: (sent.append(o["sid"]), f"{o['sid']}：届かず新しい会話へ引き継ぐ → {o['sid']}：未成立（試験）")[1]
    A._limit_tick({}, []); chk("(i1) 未成立の引き継ぎは枠を使わず次の会話へ進む", sent == ["i0", "i1"])
    A.limit_resume = lambda o: (sent.append(o["sid"]), f"{o['sid']}：届かず新しい会話へ引き継ぐ → {o['sid']}：60 秒以内に受領なし（票は pending のまま）")[1]
    sent.clear(); A._limit_tick({}, []); chk("(i2) 受領待ちの引き継ぎは枠を 1 つ使う", sent == ["i0"])

    # (f) 門の失敗の警告：知らせた記録の無い新しい会話（交代先）に，会話の前の古い失敗を知らせない（12/17 交代の直後の誤警告）
    gp = importlib.util.spec_from_file_location("gate_cap", os.path.join(ROOT, "env", "ctx_guard.py")); G = importlib.util.module_from_spec(gp); gp.loader.exec_module(G)
    G.D = os.path.join(d, "cg"); os.makedirs(G.D); el = os.path.join(G.D, "errors.log"); open(el, "w").write("x\n")
    os.utime(el, (time.time() - 1800,) * 2); chk("(f1) 30 分前の失敗は新しい会話に知らせない", not G.err_new("new1"))
    os.utime(el, (time.time() - 60,) * 2); chk("(f2) 1 分前の失敗は新しい会話にも知らせる", G.err_new("new2"))
    open(os.path.join(G.D, "old.err"), "w").close(); os.utime(os.path.join(G.D, "old.err"), (time.time() - 30,) * 2)
    chk("(f3) 知らせた後に増えていなければ知らせない", not G.err_new("old"))
    os.utime(el, None); chk("(f4) 知らせた後に増えたら知らせる", G.err_new("old"))
print("全て合格" if ok else "不合格あり"); raise SystemExit(0 if ok else 1)
