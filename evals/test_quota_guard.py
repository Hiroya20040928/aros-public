"""票 18 の試験（12/17 ユーザー「このアカウントでは絶対に 5h 上限 80% を超過しないように．80% に達したら問答無用で全スレッドの活動を止め，
5h 上限が解放されるか別アカウントに切り替えられるかで開始」）：
(a) 応答の分割行を 1 回に数え，モデルの重みを掛ける．(b) 対象のアカウントで 80% に達したら停止の印を置く．(c) 対象外のアカウントでは置かない．
(d) 門は停止中に道具を拒否し，handoff と keep-running の印の削除は通す．(e) Stop フックは停止中に止まることを許す．
(f) アカウントが替わると即座に印を外す．(g) 枠の終わりを過ぎると印を外し，止めた会話を再開の列へ入れ，列は送り終えるまで消えない．
(h) 本物の 5 時間枠の上限到達で 100% の値を較正し直す．"""
import importlib.util, json, os, subprocess, sys, tempfile, time, datetime
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ok = True


def chk(name, cond):
    global ok
    print(("合格 " if cond else "不合格 ") + name); ok &= bool(cond)


def iso(t): return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).isoformat().replace("+00:00", "Z")


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
    cj = os.path.join(d, "claude.json"); tr = os.path.join(d, "projects"); sd = os.path.join(d, "state")
    os.makedirs(sd); os.makedirs(os.path.join(tr, "p"))
    os.environ.update(AROS_STATE_DIR=sd, AROS_SHARED=os.path.join(d, "shared"), AROS_CLAUDE_JSON=cj, AROS_TRANSCRIPTS=tr, AROS_QUOTA_S="0")
    sp = importlib.util.spec_from_file_location("aros_q", os.path.join(ROOT, "aros.py")); A = importlib.util.module_from_spec(sp); sp.loader.exec_module(A)
    acct = lambda u: json.dump({"oauthAccount": {"accountUuid": u, "organizationUuid": "o"}}, open(cj, "w", encoding="utf-8"))
    work = os.path.join(d, "work"); os.makedirs(work)
    sid = "11111111-2222-3333-4444-555555555555"; jp = os.path.join(tr, "p", sid + ".jsonl")
    tnow = time.time()

    def line(t, mid, out, model="claude-opus-5-5"):
        return json.dumps({"type": "assistant", "timestamp": iso(t), "requestId": "r" + mid, "cwd": work, "sessionId": sid,
                           "message": {"id": mid, "model": model, "usage": {"input_tokens": 0, "output_tokens": out}}}) + "\n"
    with open(jp, "w", encoding="utf-8") as f:
        f.write(line(tnow - 600, "m1", 100) + line(tnow - 600, "m1", 100) + line(tnow - 500, "m2", 100, "claude-sonnet-5-5"))
    ev = A._quota_events(tnow - 3600)
    chk("(a) 分割行は 1 回，Sonnet は 0.6 倍", sorted(round(w) for _, w in ev) == [300, 500])
    A.CFG.pop("quota_override", None); A.CFG["quota_stop"] = {"aaaaaaaa": 0.80}  # 擬似のアカウント（本物の設定に頼らない）
    A.QUOTA_FULL0 = 1010  # 800 は 79.2%，820 は 81.2%
    acct("aaaaaaaa-aaaa-bbbb-cccc-000000000000"); st, log = {}, []
    A._quota_tick(st, log); chk("(b0) 80% 未満では止めない", not os.path.exists(A.QUOTA_STOP))
    with open(jp, "a", encoding="utf-8") as f: f.write(line(tnow - 60, "m3", 4))  # +20 → 820
    A._quota_tick(st, log); s = json.load(open(A.QUOTA_STOP, encoding="utf-8")) if os.path.exists(A.QUOTA_STOP) else {}
    chk("(b) 対象のアカウントで 80% に達したら停止の印を置く", s.get("pct", 0) >= 80 and abs(s.get("until", 0) - ((tnow - 600) // 600 * 600 + 5 * 3600)) < 2 and s.get("sids") and s["sids"][0]["sid"] == sid)

    gate = os.path.join(ROOT, "env", "ctx_guard.py")
    def run_gate(tool, inp):
        r = subprocess.run([sys.executable, "-I", "-S", gate], input=json.dumps({"hook_event_name": "PreToolUse", "session_id": "x", "cwd": work, "tool_name": tool, "tool_input": inp}).encode(),
                           capture_output=True, env=dict(os.environ))
        return r.stdout.decode("utf-8", "replace")
    chk("(d1) 門は停止中に道具を拒否する", "5 時間枠の停止" in run_gate("Read", {"file_path": "x"}))
    chk("(d2) handoff は通す", "5 時間枠の停止" not in run_gate("Bash", {"command": 'python -X utf8 "E:/x/aros.py" handoff "a" "b" "c"', "description": "引継ぎ"}))  # 擬似パス
    kr = os.path.expanduser("~/.claude/hooks/keep-running.js"); os.makedirs(os.path.join(work, ".claude")); open(os.path.join(work, ".claude", "keep-running"), "w").write("")
    if os.path.exists(kr):
        r = subprocess.run(["node", kr], input=json.dumps({"session_id": "x", "cwd": work}).encode(), capture_output=True, env=dict(os.environ))
        chk("(e) Stop フックは停止中に止まることを許す", b"block" not in r.stdout)
    else: print("（keep-running.js が無い：(e) を省く）")

    acct("99999999-aaaa-bbbb-cccc-000000000000"); A._quota_tick(st, log)
    chk("(f) アカウントが替わると印を外す", not os.path.exists(A.QUOTA_STOP))
    acct("aaaaaaaa-aaaa-bbbb-cccc-000000000000"); cur = A.acct_now()
    json.dump(dict(s, acct=cur, until=time.time() - 1), open(A.QUOTA_STOP, "w", encoding="utf-8")); st["quota_t"] = time.time() + 999
    A._quota_tick(st, log); L = st.get("limits", {})
    chk("(g1) 枠の終わりを過ぎると印を外し，止めた会話を再開の列へ入れる", not os.path.exists(A.QUOTA_STOP) and L.get(sid, {}).get("quota"))
    A.limit_targets = lambda: []; A.screen_usable = lambda: False; A.gui_busy = lambda: None; st["limit_scan_t"] = 0
    A._limit_tick(st, log); chk("(g2) 再開の列は送り終えるまで消えない", sid in st.get("limits", {}))

    st2 = {"limits": {"z": {"acct": cur, "kind": "five_hour", "reset": time.time() + 3600}}, "quota_t": 0}
    A._quota_tick(st2, log); q = json.load(open(A.QUOTA_F, encoding="utf-8"))
    cb = (q.get("calib_by") or {}).get(cur) or []
    chk("(h) 本物の上限到達で今のアカウントの 100% の値を較正し直す（共通の既定は変えない．監査 670b375-3）", cb and abs(q["full_by"][cur] - cb[-1]) < 1 and "full" not in q)
print("全て合格" if ok else "不合格あり"); raise SystemExit(0 if ok else 1)
