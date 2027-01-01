"""票 23 の試験：5 時間枠の配分（解除の時刻にちょうど目標へ着くよう会話を区切りで一時停止し，解除の直後に再開する）．
(a)(b) 見込みの計算と止める・外す本数．(c) 目標の値．(d)-(g) 監視の周期での印の置き外しと再開の列．
(h)-(l) 門の 2 段階（引継ぎの前は知らせて通す，引継ぎの後・猶予の後は拒否）．(m) Stop フックは印のある会話の停止を許す．
(n) 内部エージェントの記録の消費は親の会話に数える．"""
import hashlib, importlib.util, json, os, shutil, subprocess, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ok = True


def chk(name, cond):
    global ok
    print(("合格 " if cond else "不合格 ") + name); ok &= bool(cond)


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
    tr = os.path.join(d, "projects"); sd = os.path.join(d, "state"); os.makedirs(sd); os.makedirs(os.path.join(tr, "p"))
    cj = os.path.join(d, "cj.json")
    json.dump({"oauthAccount": {"accountUuid": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "organizationUuid": "o"}}, open(cj, "w"))
    acct = hashlib.md5(b"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa|o").hexdigest()[:8]
    os.environ.update(AROS_STATE_DIR=sd, AROS_SHARED=os.path.join(d, "shared"), AROS_CLAUDE_JSON=cj, AROS_TRANSCRIPTS=tr, AROS_PACE_S="0", KEEP_RUNNING_LOG=os.path.join(d, "stop_hook.log"))
    sp = importlib.util.spec_from_file_location("aros_pace", os.path.join(ROOT, "aros.py")); A = importlib.util.module_from_spec(sp); sp.loader.exec_module(A)
    A.CFG.pop("quota_stop", None); A.CFG.pop("pace_target", None); A.CFG.pop("rc_off", None); A.CFG.pop("quota_override", None)  # 本物の設定の期限つき特例を試験へ持ち込まない

    # (a)(b) 見込みの計算
    pa, rl, pj = A._pace_plan(0.5, 1000, 3600, {"a": 0.1, "b": 0.05, "c": 0.02}, {}, 0.99)
    chk("(a1) 見込み＝0.5＋0.17×3600/1000＝1.112", abs(pj - 1.112) < 1e-9)
    chk("(a2) 速い a だけ止めれば 0.752 に収まる", pa == ["a"] and rl == [])
    pa, rl, pj = A._pace_plan(0.5, 1000, 3600, {"a": 0.1, "b": 0.05, "c": 0.02}, {}, 0.6)
    chk("(a3) 目標が低くても 1 周期に止めるのは 1 本", pa == ["a"])
    pa, rl, pj = A._pace_plan(0.5, 1000, 3600, {"a": 0.5}, {}, 0.6); chk("(a4) 動いている最後の 1 本は止めない", pa == [] and pj > 0.6)
    pa, rl, pj = A._pace_plan(0.5, 1000, 3600, {"a": 0.5, "z": 0.0}, {}, 0.6); chk("(a5) 消費の無い会話は本数に数えない", pa == [])
    pa, rl, pj = A._pace_plan(0.5, 1000, 3600, {"a": 0.5, "b": 0.1}, {}, 0.6, prio={"a"}); chk("(a6) 優先の会話は速くても最後まで残す", pa == ["b"])
    pa, rl, pj = A._pace_plan(0.5, 1000, 3600, {"a": 0.5, "b": 0.1}, {}, 0.6, prio={"a", "b"}); chk("(a7) 優先だけが複数なら速い方を止める", pa == ["a"])
    pa, rl, pj = A._pace_plan(0.5, 1000, 1000, {"b": 0.05}, {"a": 0.1, "c": 0.02}, 0.99, prio={"a"}); chk("(b4) 優先の会話から先に戻す", rl == ["a"])
    pa, rl, pj = A._pace_plan(0.5, 1000, 3600, {}, {"a": 0.9, "c": 0.8}, 0.6, prio={"a"}); chk("(b5) 動く会話が無ければ収まらなくても優先の 1 本を戻す", rl == ["a"])
    pa, rl, pj = A._pace_plan(0.7, 1000, 3600, {}, {"a": 0.9}, 0.68); chk("(b6) 目標に達していれば戻さない", rl == [])
    pa, rl, pj = A._pace_plan(0.5, 1000, 3600, {"b": 0.05, "c": 0.02}, {"a": 0.1}, 0.99)
    chk("(b1) 戻すと 1.112＞0.89 なので外さない", pa == [] and rl == [])
    pa, rl, pj = A._pace_plan(0.5, 1000, 1000, {"b": 0.05, "c": 0.02}, {"a": 0.1}, 0.99)
    chk("(b2) 残りが短くなり戻しても 0.67≦0.89 なら外す", pa == [] and rl == ["a"])
    pa, rl, pj = A._pace_plan(0.5, 1000, 1000, {"b": 0.05}, {"a": 0.1, "c": 0.4}, 0.99)
    chk("(b3) 遅い順に収まる分だけ外す（a は外し c は残す）", rl == ["a"])

    # (c) 目標
    A.acct_uuid8 = lambda: "aaaaaaaa"
    chk("(c1) 既定は 99%", A._pace_target("aaaaaaaa") == 0.99)
    A.CFG["quota_stop"] = {"aaaaaaaa": 0.8}; chk("(c2) 閾値 80% のアカウントは 78%", abs(A._pace_target("aaaaaaaa") - 0.78) < 1e-9)
    A.CFG.pop("quota_stop"); A.CFG["pace_target"] = 0.9; chk("(c3) 設定 pace_target", A._pace_target("x") == 0.9)
    A.CFG["pace_target"] = "x"; chk("(c4) 誤りは 99%", A._pace_target("x") == 0.99); A.CFG.pop("pace_target")

    # (d)-(g) 監視の周期
    w = os.path.join(d, "w"); os.makedirs(os.path.join(w, "management"))
    S1, S2 = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
    tn = time.time()
    A.quota_usage = lambda st, cur, t=None: (0.5, 0, tn - 3600, tn + 3600)
    A._active_all = lambda within_s=600: [{"sid": S1, "jsonl": os.path.join(tr, "p", S1 + ".jsonl"), "cwd": w}, {"sid": S2, "jsonl": "x2", "cwd": w}]
    A._active_latest = lambda within_s=3600, where="": [{"sid": S1}]  # S1 はフォルダの最新
    full = A.QUOTA_FULL0; dt = A.PACE_WIN_S
    A._quota_by_sid = lambda t_from: {S1: 0.3 * full / 3600 * (tn - t_from), S2: 0.05 * full / 3600 * (tn - t_from)}  # 1 時間で S1 は 30%，S2 は 5%
    st, log = {}, []; A._pace_tick(st, log)
    m1 = os.path.join(A.PACE_DIR, S1 + ".json")
    chk("(d1) 見込み 85%（0.5+0.35）は目標 99% 以下：止めない", not os.path.exists(m1) and st["pace"]["proj"] == 85.0)
    A._quota_by_sid = lambda t_from: {S1: 0.6 * full / 3600 * (tn - t_from), S2: 0.1 * full / 3600 * (tn - t_from)}
    st["pace_t"] = 0; A._pace_tick(st, log); o = json.load(open(m1, encoding="utf-8")) if os.path.exists(m1) else {}
    chk("(d2) 見込み 120%：速い S1 だけ印を置く（until＝枠の終わり）", o.get("until") == tn + 3600 and o.get("acct") == acct and not os.path.exists(os.path.join(A.PACE_DIR, S2 + ".json")))
    chk("(d3) 記録と状態", any("一時停止" in x for x in log) and st["pace"]["paused"] == [S1])
    st["pace_t"] = 0; A._pace_tick(st, log)
    chk("(d4) 止めた会話の消費は数えず，同じ印を重ねない", st["pace"]["paused"] == [S1] and sum("一時停止する" in x for x in log) == 1)
    import datetime as _dt
    A.CFG["quota_override"] = {"until": (_dt.datetime.now() + _dt.timedelta(hours=1)).isoformat(timespec="minutes"), "names": ["quota_stop", "quota_week_stop"], "quote": "試験"}
    st["pace_t"] = 0; lg = []; A._pace_tick(st, lg)
    chk("(d5) 期限つきの特例の間は止めた会話を外し「続き」の列へ，新たに止めない（12/22 ユーザー「上限とか今週は完全に無視」）",
        not os.path.exists(m1) and not os.path.exists(os.path.join(A.PACE_DIR, S2 + ".json")) and S1 in st.get("limits", {}) and st["pace"].get("override") and any("特例" in x for x in lg))
    A.CFG["quota_override"]["until"] = (_dt.datetime.now() - _dt.timedelta(minutes=1)).isoformat(timespec="minutes")
    st = {}; A._pace_tick(st, []); chk("(d6) 特例の期限を過ぎれば元の配分に戻る（見込み 120% で S1 を止める）", os.path.exists(m1))
    A.CFG.pop("quota_override"); st = {}; A.jsave(m1, o)
    A.quota_usage = lambda st, cur, t=None: (0.5, 0, tn - 3600, tn + 600)  # 残り 10 分：戻しても 0.5+0.7×600/3600≒0.62≦0.89
    st["pace_t"] = 0; A._pace_tick(st, log)
    chk("(e1) 見込みが目標より十分に下回れば早めに外し，「続き」の列へ入れる", not os.path.exists(m1) and st["limits"][S1]["kind"] == "pace" and st["limits"][S1]["quota"])
    st = {}; A.jsave(m1, dict(o, until=time.time() - 5)); A._pace_tick(st, [])
    chk("(e2) 枠の終わりで外し，「続き」の列へ（解除の時刻＝枠の終わり）", not os.path.exists(m1) and abs(st["limits"][S1]["reset"] - (time.time() - 5)) < 3)
    st = {}; A.jsave(m1, {"sid": S1, "jsonl": "x", "cwd": w, "until": "壊れ"}); A._pace_tick(st, [])
    chk("(e6) 壊れた印も sid・jsonl・cwd が読めれば外して「続き」の列へ（監査 票23-低6）", not os.path.exists(m1) and S1 in st.get("limits", {}))
    A._active_latest = lambda within_s=3600, where="": []; st = {}; A.jsave(m1, dict(o, until=time.time() - 5)); A._pace_tick(st, [])
    chk("(e3) フォルダの最新でない会話（同じフォルダの別の会話・アーカイブ済み）は外すだけで再開しない（監査 票23-中1）", not os.path.exists(m1) and S1 not in st.get("limits", {}))
    A._active_latest = lambda within_s=3600, where="": [{"sid": S1}]
    _an = A.acct_now; A.acct_now = lambda: None; st = {}; A.jsave(m1, dict(o, until=time.time() - 5)); A._pace_tick(st, [])
    chk("(e7) アカウントが一時的に読めない周回は印を外さない（監査 票23再-中1）", os.path.exists(m1) and S1 not in st.get("limits", {}))
    A.acct_now = _an
    _al = A._active_latest; A._active_latest = lambda within_s=3600, where="": (_ for _ in ()).throw(OSError("試験の例外")); st, lg = {}, []; A._pace_tick(st, lg)
    chk("(e8) 外しの途中の例外では印を残して次の周回で再試行（監査 票23再-中2）", os.path.exists(m1) and any("再試行" in x for x in lg))
    A._active_latest = _al; st = {}; A._pace_tick(st, [])
    chk("(e8b) 次の周回で外して「続き」の列へ（保存の後に印を消す）", not os.path.exists(m1) and S1 in A.jload(A.ACCT_F).get("limits", {}))
    A._active_latest = lambda within_s=3600, where="": [{"sid": S1, "jsonl": "x", "cwd": w}]; open(m1, "w", encoding="utf-8").write('{"sid": "' + S1 + '", "jso')
    st = {}; A._pace_tick(st, [])
    chk("(e9) JSON として壊れた印もファイル名の sid から記録を引いて「続き」の列へ（監査 票23再-低3）", not os.path.exists(m1) and S1 in st.get("limits", {}))
    A._active_latest = lambda within_s=3600, where="": [{"sid": S1}]
    A.quota_usage = lambda st, cur, t=None: (0.95, 0, tn - 3600, tn + 600); A._quota_by_sid = lambda t_from: {S1: 9 * full / 3600 * (tn - t_from), S2: full / 3600 * (tn - t_from)}
    st = {}; A._pace_tick(st, []); chk("(e4) 残り 30 分未満は新たに止めない（監査 票23-中2）", not os.path.exists(m1))
    A.quota_usage = lambda st, cur, t=None: (0.5, 0, tn - 3600, tn + 5 * 3600); st = {}; A._pace_tick(st, [])
    chk("(e5) 錨の無い推定（終わり＝今＋5 時間）では配分しない（監査 票23-低7）", not os.path.exists(m1) and "pace" not in st)
    A._quota_by_sid = lambda t_from: {S1: 0.6 * full / 3600 * (tn - t_from), S2: 0.1 * full / 3600 * (tn - t_from)}
    st = {}; A.jsave(m1, dict(o, acct="ffffffff")); st["pace_t"] = time.time(); A._pace_tick(st, [])
    chk("(f) アカウントが替われば即座に外し，再開の列には入れない（引き継ぎは切り替えの見張り）", not os.path.exists(m1) and S1 not in st.get("limits", {}))
    A.quota_usage = lambda st, cur, t=None: (0.5, 0, tn - 3600, tn + 3600)
    A.jsave(A.QUOTA_STOP, {"acct": acct, "until": tn + 3600, "sids": []}); st = {}; A._pace_tick(st, [])
    chk("(g1) 強制停止の間は配分しない", not os.path.exists(m1)); os.remove(A.QUOTA_STOP)
    A.quota_usage = lambda st, cur, t=None: (0.5, 0, tn - 120, tn + 5 * 3600 - 120); st = {}; A._pace_tick(st, [])
    chk("(g2) 枠の始めの 5 分は速さが定まらないので配分しない", not os.path.exists(m1) and "pace" not in st)

    A.quota_usage = lambda st, cur, t=None: (0.1, 0, tn - 840, tn + 5 * 3600 - 840); st = {}; A._pace_tick(st, [])
    chk("(g3) 枠の開始 14 分でも配分しない", "pace" not in st)
    # (o) 再開の直後の一時的な多消費：直近 20 分は速いが 1 時間では遅い → 遅い方で見込む
    A.quota_usage = lambda st, cur, t=None: (0.5, 0, tn - 3600, tn + 3600)
    A._quota_by_sid = lambda t_from: {S1: 0.3 * full, S2: 0.05 * full}  # 全て直近 20 分の消費
    st = {}; A._pace_tick(st, []); chk("(o) 見込みは 0.5+0.35＝85%（20 分の速さなら 155%）で止めない", st["pace"]["proj"] == 85.0 and not os.path.exists(m1))

    # (p) 優先のテーマ
    pw = os.path.join(d, "研究"); os.makedirs(os.path.join(pw, ".aros")); json.dump({"thread_name": "研究"}, open(os.path.join(pw, ".aros", "project.json"), "w", encoding="utf-8"), ensure_ascii=False)
    A.CFG["priority_themes"] = ["研究"]
    chk("(p1) 会話の名前で優先を判定", A._prio(pw) and not A._prio(w)); A.CFG["priority_themes"] = "研究"; chk("(p2) 型の誤りは優先なし", not A._prio(pw)); A.CFG["priority_themes"] = ["研究"]
    _aa = A._active_all; A._active_all = lambda within_s=600: [{"sid": S1, "jsonl": "x1", "cwd": pw}, {"sid": S2, "jsonl": "x2", "cwd": w}]
    A._quota_by_sid = lambda t_from: {S1: 0.6 * full / 3600 * (tn - t_from), S2: 0.1 * full / 3600 * (tn - t_from)}
    m2 = os.path.join(A.PACE_DIR, S2 + ".json"); st = {}; A._pace_tick(st, [])
    chk("(p3) 速くても研究は残し，他の会話を止める", not os.path.exists(m1) and os.path.exists(m2))
    st["pace_t"] = 0; A._pace_tick(st, []); chk("(p4) 次の周期でも最後の研究は止めない", not os.path.exists(m1) and st["pace"]["run"] == 1)

    # (q) 管理の会話による解除
    home = os.path.join(d, "home"); hd = os.path.join(tr, A.re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(home))); os.makedirs(hd); A.CFG["home"] = home
    S9 = "99999999-9999-9999-9999-999999999999"; open(os.path.join(hd, S9 + ".jsonl"), "w").close()
    def refuse(*a):
        try: A.pace_off(*a); return False
        except A.Refuse: return True
    import io; _si = sys.stdin; sys.stdin = io.StringIO()  # 切り離した窓で走らせると標準入力が端末になり，不明な呼び出し元が利用者の端末とみなされる（12/28 の release-check の不合格）．端末の側は q9〜q11 が見る
    try: chk("(q1) 本体のフォルダ以外の会話・不明な呼び出し元は拒否", refuse(S2[:8], "見込みの計算が誤っている", S1) and refuse(S2[:8], "見込みの計算が誤っている", None))
    finally: sys.stdin = _si
    chk("(q2) 理由が無い・短いと拒否", refuse(S2[:8], "", S9) and refuse(S2[:8], "誤り", S9))
    chk("(q3) 該当の印が無いと拒否", refuse("abcdef12", "見込みの計算が誤っている", S9))
    A.pace_off(S2[:8], "見込みの計算が誤っている", S9)
    chk("(q4) 理由を記録に残す", "見込みの計算が誤っている" in open(os.path.join(sd, "pace_off.log"), encoding="utf-8").read())
    gq = importlib.util.spec_from_file_location("gate_q", os.path.join(ROOT, "env", "ctx_guard.py")); Q = importlib.util.module_from_spec(gq); gq.loader.exec_module(Q); dn = []; Q.deny = lambda m: dn.append(m)
    ev = lambda cmd: json.dumps({"hook_event_name": "PreToolUse", "session_id": S2, "cwd": w, "tool_name": "Bash", "tool_input": {"command": cmd}}).encode()
    A.jsave(m2, dict(json.load(open(m2, encoding="utf-8")), t=time.time() - 1000))
    chk("(q5) 解除した会話は門が直ちに通す", not Q.pace_block(ev("ls")) and not dn)
    off = open(A.PACE_OFF, encoding="utf-8").read(); os.remove(A.PACE_OFF)
    chk("(q6) 解除が無ければ止め，pace-off の命令だけ通す", Q.pace_block(ev("ls")) and not Q.pace_block(ev('python -X utf8 "E:/x/aros.py" pace-off all 理由')))  # 擬似パス
    open(A.PACE_OFF, "w", encoding="utf-8").write(off); A._active_latest = lambda within_s=3600, where="": [{"sid": S2}]
    st["pace_t"] = 0; lg = []; A._pace_tick(st, lg)
    chk("(q7) 監視が印を外して「続き」の列へ入れ，同じ枠では再び止めない", not os.path.exists(m2) and S2 in st.get("limits", {}) and any("管理の会話の解除" in x for x in lg))
    json.dump({"acct": acct, "until": time.time() + 3600, "pct": 70}, open(os.path.join(sd, "quota_stop.json"), "w")); dn.clear()
    P_ = 'python -X utf8 "E:/x/aros.py" '  # 擬似パス
    chk("(q8) 5 時間枠の停止の間も緊急の経路（pace-off・status・issue）は通す", not any(Q.quota_block(ev(P_ + c)) for c in ("pace-off all 理由", "status", 'issue "門が誤って止める"')) and not dn)
    chk("(q8b) 他の道具・他の命令・つないだ命令は止めたまま", all(Q.quota_block(ev(c)) for c in ("ls", P_ + "rotate", P_ + "issue x && ls")) and os.path.exists(A.QUOTA_STOP)); os.remove(A.QUOTA_STOP)
    cc = os.environ.pop("CLAUDECODE", None); si = sys.stdin
    class Tty:
        def isatty(self): return True
    A.jsave(m2, {"sid": S2, "acct": acct, "until": time.time() + 3600, "t": time.time(), "r": 1, "jsonl": "x2", "cwd": w}); A.sys.stdin = Tty()
    os.environ["CLAUDECODE"] = "1"; chk("(q9) 会話の道具からは，呼び出し元が不明なら端末とみなさない", refuse(S2[:8], "見込みの計算が誤っている", None))
    os.environ.pop("CLAUDECODE"); chk("(q10) 会話の外の端末は通し，端末と記録する", not refuse(S2[:8], "見込みの計算が誤っている", None) and '"by": "端末"' in open(os.path.join(sd, "pace_off.log"), encoding="utf-8").read())
    chk("(q11) 端末でも，身元の分かる他テーマの会話は拒否", refuse(S2[:8], "見込みの計算が誤っている", S1)); A.sys.stdin = si
    if cc is not None: os.environ["CLAUDECODE"] = cc
    os.remove(m2)
    A.issue_add("門が引継ぎの命令を誤って拒否する", S2, w); i_ = A.issues_open()
    A.issue_done(i_[0]["id"], "書式を直した"); chk("(r) 届け出は処置するまで残り，処置で消える", len(i_) == 1 and i_[0]["sid"] == S2 and A.issues_open() == [])

    # (s) 週の残りも見込みに入れる
    A.CFG["quota_week_stop"] = {"aaaaaaaa": 0.8}; wf = A._week_full({}, acct, full)
    T1, k1 = A._pace_week({"quota": {"acct": acct, "week_pct": 77.0}}, acct, 0.99, 0.5, full)
    chk("(s1) 週の残り 1% を 5 時間枠に直した分だけ目標を下げる", k1 and abs(T1 - (0.5 + 0.01 * wf / full)) < 1e-9)
    chk("(s2) 週に余裕があれば 5 時間枠の目標のまま", A._pace_week({"quota": {"acct": acct, "week_pct": 10.0}}, acct, 0.99, 0.5, full) == (0.99, False))
    chk("(s3) 別のアカウントの週の値は使わない", A._pace_week({"quota": {"acct": "ffffffff", "week_pct": 79.0}}, acct, 0.99, 0.5, full) == (0.99, False)); A.CFG.pop("quota_week_stop")

    # (t) 再開は 1 本ずつ，研究から
    snt = []; keep_ = {k: getattr(A, k) for k in ("limit_targets", "limit_resume", "gui_busy", "screen_usable", "_resume_slots")}
    A.limit_targets = lambda: []; A.gui_busy = lambda: None; A.screen_usable = lambda: True; A._resume_slots = lambda: 99
    A.limit_resume = lambda o: snt.append(o["sid"]) or f"{o['sid'][:8]}：" + res_
    L_ = lambda: {s: {"sid": s, "jsonl": "無い", "cwd": c, "reset": time.time() - 200, "kind": "pace", "acct": acct, "n": 0, "found_t": time.time(), "quota": True} for s, c in ((S2, w), (S1, pw))}
    res_ = "再開した"; st = {"limits": L_()}; A._limit_tick(st, []); chk("(t1) 1 周で再開するのは優先の 1 本だけ", snt == [S1])
    st["limit_scan_t"] = 0; A._limit_tick(st, []); chk("(t2) 間隔の内は次を送らない", snt == [S1])
    st["limit_scan_t"] = 0; st["resume_t"] -= 121; A._limit_tick(st, []); chk("(t3) 間隔の後に次の 1 本", snt == [S1, S2])
    snt.clear(); res_ = "失敗"; st = {"limits": L_()}; A._limit_tick(st, []); chk("(t4) 失敗は次の会話を待たせない", snt == [S1, S2])
    for k, v in keep_.items(): setattr(A, k, v)
    os.remove(A.PACE_OFF); A._active_all = _aa; A._active_latest = lambda within_s=3600, where="": [{"sid": S1}]; A.CFG.pop("priority_themes"); A.CFG.pop("home")

    # (n) 内部エージェントの記録は親の会話に数える
    sv = A._QCACHE.copy(); A._QCACHE.clear()
    A._QCACHE[os.path.join(tr, "p", S1 + ".jsonl")] = [0, {"k1": (tn, 10.0), "k0": (tn - 9999, 99.0)}]
    A._QCACHE[os.path.join(tr, "p", S1, "subagents", "agent-x.jsonl")] = [0, {"k2": (tn, 5.0)}]
    A._QCACHE[os.path.join(tr, "p", S2 + ".jsonl")] = [0, {"k3": (tn, 1.0)}]
    sp2 = importlib.util.spec_from_file_location("aros_pace2", os.path.join(ROOT, "aros.py")); B = importlib.util.module_from_spec(sp2); sp2.loader.exec_module(B)
    B._QCACHE.update(A._QCACHE)
    chk("(n) 親 15・子 S2 1，古い応答は数えない", B._quota_by_sid(tn - 100) == {S1: 15.0, S2: 1.0})

    # (h)-(l) 門
    gp = importlib.util.spec_from_file_location("gate_pace", os.path.join(ROOT, "env", "ctx_guard.py")); G = importlib.util.module_from_spec(gp); gp.loader.exec_module(G)
    out = []
    G.deny = lambda msg: out.append(("deny", msg)); G.emit = lambda ev, msg: out.append(("emit", msg))
    hp = os.path.join(w, "management", "HANDOFF.md"); open(hp, "w").close(); os.utime(hp, (time.time() - 100,) * 2)
    os.makedirs(A.PACE_DIR, exist_ok=True)
    A.jsave(m1, {"sid": S1, "acct": acct, "until": time.time() + 3600, "t": time.time() - 10, "r": 1, "jsonl": "x", "cwd": w, "proj": 120, "target": 99})
    def call(cmd, sid=S1, tool="Bash"):
        out.clear(); G._PACE.clear(); r = G.pace_block(json.dumps({"hook_event_name": "PreToolUse", "session_id": sid, "cwd": w, "tool_name": tool, "tool_input": {"command": cmd}}).encode())
        return r, list(out)
    r, o1 = call("ls")
    chk("(h1) 引継ぎの前：通しつつ区切りで handoff を書いて止まるよう知らせる（知らせは _PACE に溜め他の門の出力に添える．監査 票23-中3）", not r and not o1 and G._PACE and "handoff" in G._PACE[-1])
    r, o2 = call("ls"); chk("(h2) 3 分以内は重ねて知らせない（通す）", not r and not o2)
    r, o3 = call("ls", sid="33333333-3333-3333-3333-333333333333"); chk("(h3) 印の無い会話は通す", not r and not o3)
    os.utime(hp, None)
    r, o4 = call("ls"); chk("(i1) 引継ぎの後は拒否する", r and o4 and o4[0][0] == "deny")
    r, o5 = call('python -X utf8 "E:/x/aros.py" handoff a b c d'); chk("(i2) aros.py handoff は通す", not r and not o5)  # 擬似パス
    r, o6 = call("rm E:/x/.claude/keep-running"); chk("(i3) keep-running の印の削除は通す", not r and not o6)  # 擬似パス
    os.utime(hp, (time.time() - 2000,) * 2); A.jsave(m1, dict(json.load(open(m1, encoding="utf-8")), t=time.time() - 1000))
    r, o7 = call("ls"); chk("(j) 引継ぎが無くても猶予（15 分）を過ぎたら拒否", r and o7[0][0] == "deny" and "猶予" in o7[0][1])
    A.jsave(m1, dict(json.load(open(m1, encoding="utf-8")), acct="ffffffff"))
    r, o8 = call("ls"); chk("(k) 別のアカウントの印は通す", not r and not o8)
    A.jsave(m1, dict(json.load(open(m1, encoding="utf-8")), acct=acct, until=time.time() - 1))
    r, o9 = call("ls"); chk("(l) 期限切れの印は通す", not r and not o9)

    # (m) Stop フック
    kr = os.path.join(os.path.expanduser("~"), ".claude", "hooks", "keep-running.js")
    if shutil.which("node") and os.path.exists(kr):
        os.makedirs(os.path.join(w, ".claude"), exist_ok=True); open(os.path.join(w, ".claude", "keep-running"), "w").write(f"owner: {S1}\n")
        def stop():
            return subprocess.run(["node", kr], input=json.dumps({"session_id": S1, "cwd": w}), capture_output=True, text=True, encoding="utf-8", env=dict(os.environ), timeout=1800).stdout  # 過負荷で node の起動が 30 秒を越えた（12/20）
        os.utime(hp, (time.time() - 2000,) * 2); A.jsave(m1, dict(json.load(open(m1, encoding="utf-8")), until=time.time() + 3600, t=time.time() - 10))
        chk("(m0) 引継ぎの前・猶予の内は止まれない（区切りで止める．監査 票23-低4）", '"block"' in stop())
        os.utime(hp, None); chk("(m1) 引継ぎの後は keep-running の印があっても止まれる", '"block"' not in stop())
        os.utime(hp, (time.time() - 2000,) * 2); A.jsave(m1, dict(json.load(open(m1, encoding="utf-8")), t=time.time() - 1000))
        chk("(m1b) 猶予の後は引継ぎが無くても止まれる", '"block"' not in stop())
        A.jsave(m1, dict(json.load(open(m1, encoding="utf-8")), acct="ffffffff"))
        chk("(m3) 別のアカウントの印では止まれない（監査 票23再-低1）", '"block"' in stop())
        os.remove(m1); chk("(m2) 一時停止の印が無ければ keep-running の印どおり停止を拒否する", '"block"' in stop())
        chk("(m4) 試験は実環境の停止のログを汚さない（監査 票23再-低7）", os.path.exists(os.path.join(d, "stop_hook.log")))
    else: chk("(m) node か Stop フックが無い", False)
print("全て合格" if ok else "不合格あり"); raise SystemExit(0 if ok else 1)
