"""票 18 の監査（低 7・低 9・V-21-3）の回帰試験：
(i) quota.json が壊れていても監視は落ちず，.bad へ退ける．(j) 停止の印が壊れていたら退けてその回で測り直し，閾値以上なら印を置き直す．
(k) 枠の起点：前の枠（7 時間前に始まり 2 時間前に終わる）の応答を今の枠に数えない．(l) 記録をまたぐ同じ応答（会話の複製）は 1 回に数える．"""
import importlib.util, json, os, sys, tempfile, time, datetime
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
    sp = importlib.util.spec_from_file_location("aros_qw", os.path.join(ROOT, "aros.py")); A = importlib.util.module_from_spec(sp); sp.loader.exec_module(A)
    json.dump({"oauthAccount": {"accountUuid": "aaaaaaaa-aaaa-bbbb-cccc-000000000000", "organizationUuid": "o"}}, open(cj, "w", encoding="utf-8"))
    A.CFG.pop("quota_override", None); A.CFG["quota_stop"] = {"aaaaaaaa": 0.80}  # 擬似のアカウント（本物の設定に頼らない）
    work = os.path.join(d, "work"); os.makedirs(work); tnow = time.time()
    sid = "11111111-2222-3333-4444-555555555555"; jp = os.path.join(tr, "p", sid + ".jsonl")

    def line(t, mid, out):
        return json.dumps({"type": "assistant", "timestamp": iso(t), "requestId": "r" + mid, "cwd": work, "sessionId": sid,
                           "message": {"id": mid, "model": "claude-opus-5-5", "usage": {"input_tokens": 0, "output_tokens": out}}}) + "\n"
    with open(jp, "w", encoding="utf-8") as f:  # 各 500
        f.write(line(tnow - 7 * 3600, "a1", 100) + line(tnow - 4.5 * 3600, "a2", 100) + line(tnow - 3600, "b1", 100))
    os.utime(jp, None)
    # (l) 別の記録（複製）に同じ応答 b1 を写す
    jp2 = os.path.join(tr, "p", "22222222-2222-3333-4444-555555555555.jsonl")
    with open(jp2, "w", encoding="utf-8") as f: f.write(line(tnow - 3600, "b1", 100))
    pct, used, ws, we = A.quota_usage({}, A.acct_now(), tnow)
    chk("(k) 枠は 1 時間前の応答（10 分単位に切り捨て）から始まり，前の枠の応答を数えない", ws and ws == (tnow - 3600) // 600 * 600 and round(used) == 500)
    chk("(l) 記録をまたぐ同じ応答は 1 回", round(used) == 500)

    open(A.QUOTA_F, "w", encoding="utf-8").write("{壊れ")
    st, log = {}, []
    try: A._quota_tick(st, log); crashed = False
    except Exception as e: crashed = True; print("例外", e)
    chk("(i) quota.json が壊れていても監視は落ちず .bad へ退ける", not crashed and os.path.exists(A.QUOTA_F + ".bad"))

    A.QUOTA_FULL0 = 520  # 500/520 = 96% ≥ 80%
    open(A.QUOTA_STOP, "w", encoding="utf-8").write("{壊れ")
    st, log = {"quota_t": time.time() + 999}, []
    try: A._quota_tick(st, log); crashed = False
    except Exception as e: crashed = True; print("例外", e)
    s = json.load(open(A.QUOTA_STOP, encoding="utf-8")) if os.path.exists(A.QUOTA_STOP) else {}
    chk("(j) 壊れた停止の印は退けて測り直し，閾値以上なら置き直す", not crashed and os.path.exists(A.QUOTA_STOP + ".bad") and s.get("pct", 0) >= 80)
    # (m) 型の誤った quota.json（{"win": 5}）でも落ちず退ける（監査 bef3463-2）
    for x in (A.QUOTA_F + ".bad",): os.path.exists(x) and os.remove(x)
    json.dump({"win": 5}, open(A.QUOTA_F, "w", encoding="utf-8"))
    try: A.quota_usage({}, A.acct_now(), time.time()); crashed = False
    except Exception as e: crashed = True; print("例外", e)
    chk("(m) 型の誤った quota.json でも落ちず .bad へ退ける", not crashed and os.path.exists(A.QUOTA_F + ".bad"))
    # (n) 空の {} の停止の印は壊れた物として退け，測り直す（監査 bef3463-3）
    os.path.exists(A.QUOTA_STOP + ".bad") and os.remove(A.QUOTA_STOP + ".bad")
    json.dump({}, open(A.QUOTA_STOP, "w", encoding="utf-8")); st, log = {"quota_t": time.time() + 999}, []
    A._quota_tick(st, log); s = json.load(open(A.QUOTA_STOP, encoding="utf-8")) if os.path.exists(A.QUOTA_STOP) else {}
    chk("(n) 空の停止の印は退けて測り直す", os.path.exists(A.QUOTA_STOP + ".bad") and s.get("acct") and s.get("pct", 0) >= 80)

    # (o) 枠のずれ（監査 bef3463-1）：本物の枠 W1=[-12,-7]・W2=[-6.5,-1.5]・今の枠 [-1,+4]．空白 ≥5h が無く起点を錨にできる
    sd2 = os.path.join(d, "state2"); os.makedirs(sd2); tr2 = os.path.join(d, "projects2"); os.makedirs(os.path.join(tr2, "p"))
    A.QUOTA_F = os.path.join(sd2, "quota.json"); A.transcripts_root = lambda: tr2; A._QCACHE.clear()
    jq = os.path.join(tr2, "p", sid + ".jsonl"); H = 3600
    with open(jq, "w", encoding="utf-8") as f:
        f.write(line(tnow - 17 * H, "z0", 100) + line(tnow - 12 * H, "w1a", 100) + line(tnow - 8 * H, "w1b", 100) + line(tnow - 6.5 * H, "w2a", 100)
                + line(tnow - 4.8 * H, "w2b", 100) + line(tnow - 2 * H, "w2c", 100) + line(tnow - 1 * H, "w3a", 100))
    _, used, ws, we = A.quota_usage({}, A.acct_now(), tnow)
    chk("(o1) 5 時間以上の空白（-17h→-12h）を錨に枠を連ね，今の枠は -1h から（前の枠の応答を数えない）", ws and ws == (tnow - H) // 600 * 600 and round(used) == 500)
    # (o2) 錨が無い（遡った 24 時間ずっと 5 時間未満の間隔）：直近 5 時間の全てを数え，解除は今から 5 時間後（安全側）
    A._QCACHE.clear(); os.path.exists(A.QUOTA_F) and os.remove(A.QUOTA_F)
    with open(jq, "w", encoding="utf-8") as f: f.write("".join(line(tnow - k * H, f"c{k}", 100) for k in range(24, 0, -4)))  # -24,-20,...,-4
    _, used, ws, we = A.quota_usage({}, A.acct_now(), tnow)
    chk("(o2) 錨が無い時は直近 5 時間の全てを数え，解除を今から 5 時間後とする", round(used) == 500 and abs(we - (tnow + 5 * H)) < 2 and not os.path.exists(A.QUOTA_F))

    # (p) 門：別のアカウントの印は通す．壊れた印は 10 分以内は止め，10 分を過ぎたら通す
    import subprocess
    gate = os.path.join(ROOT, "env", "ctx_guard.py")
    def run_gate():
        r = subprocess.run([sys.executable, "-I", "-S", gate], input=json.dumps({"hook_event_name": "PreToolUse", "session_id": "x", "cwd": work, "tool_name": "Read", "tool_input": {"file_path": "x"}}).encode(),
                           capture_output=True, env=dict(os.environ))
        return "5 時間枠の停止" in r.stdout.decode("utf-8", "replace")
    json.dump({"acct": A.acct_now(), "until": time.time() + 3600, "pct": 81, "sids": []}, open(A.QUOTA_STOP, "w", encoding="utf-8"))
    chk("(p1) 門は今のアカウントの印で拒否する", run_gate())
    json.dump({"acct": "ffffffff", "until": time.time() + 3600, "pct": 81, "sids": []}, open(A.QUOTA_STOP, "w", encoding="utf-8"))
    chk("(p2) 門は別のアカウントの印を通す", not run_gate())
    json.dump({}, open(A.QUOTA_STOP, "w", encoding="utf-8"))
    chk("(p3) 壊れた印は 10 分以内なら止める", run_gate())
    os.utime(A.QUOTA_STOP, (time.time() - 700, time.time() - 700))
    chk("(p4) 壊れた印が 10 分を過ぎても残れば通す（監視が死んでも永久に止めない）", not run_gate())
    # (q) 閾値の設定の誤りは黙って無効にせず警告を出す（監査 88b3cfe-1）
    A.CFG["quota_stop"] = {"aaaaaaaa": 80}; chk("(q1) 80（百分率の誤記）は警告", A._quota_thr("aaaaaaaa")[0] is None and "0.8" in A._quota_thr("aaaaaaaa")[1])
    A.CFG["quota_stop"] = {"aaaaaaaa": "0.8"}; chk("(q2) 文字列は警告", A._quota_thr("aaaaaaaa")[0] is None and A._quota_thr("aaaaaaaa")[1])
    A.CFG["quota_stop"] = ["aaaaaaaa"]; chk("(q3) 型の誤りは警告", A._quota_thr("aaaaaaaa")[0] is None and A._quota_thr("aaaaaaaa")[1])
    A.CFG["quota_stop"] = {"aaaaaaaa": 0.8}; chk("(q4) 正しい値はそのまま，対象外のアカウントは警告なし", A._quota_thr("aaaaaaaa") == (0.8, "") and A._quota_thr("bbbbbbbb") == (None, ""))
    # (r) 公開の走査：Windows の標準パスだけを通し，似た個人のパスと設定のアカウントの先頭 8 字は止める（監査 88b3cfe-5）
    import subprocess as _sp
    pd = os.path.join(d, "pub"); os.makedirs(pd); cfgp = os.path.join(d, "cfg.json"); json.dump({"quota_stop": {"abcd1234": 0.8}}, open(cfgp, "w", encoding="utf-8"))
    PUB = os.path.join(ROOT, "env", "publish.py")
    code = "import sys,runpy;sys.argv=['publish.py','--public'];g=runpy.run_path(r'%s',run_name='x');print(len(g['scan'](['a.py'])))" % PUB

    def hits(s):
        open(os.path.join(pd, "a.py"), "w", encoding="utf-8").write(s)
        return _sp.run([sys.executable, "-X", "utf8", "-c", code], capture_output=True, text=True, encoding="utf-8", env=dict(os.environ, AROS_DIST=pd, AROS_CONFIG=cfgp)).stdout.strip()
    chk("(r1) C:\\Windows\\System32 は通す", hits(r"x = r'C:\Windows\System32'") == "0")  # 擬似パス
    chk("(r5) 引用符で終わる C:\\Windows は通す", hits('x = r"C:\\Windows"') == "0")  # 擬似パス
    chk("(r2) C:\\Windows.old の個人のパスは止める", hits(r"x = r'C:\Windows.old\Users\taro'") != "0")  # 擬似パス
    chk("(r3) 他のドライブの Windows は止める", hits("x = 'E:/Windows/x'") != "0")  # 擬似パス
    chk("(r4) 設定のアカウントの先頭 8 字は止める", hits("u = 'abcd1234-aaaa'") != "0")
    # (s) 監査 8a31c5b の回帰：項が無い・大文字の鍵・鍵の形式・警告の要対処への表示・ログの重複・公開の設定の読み損ね
    A.CFG.pop("quota_stop", None); chk("(s1b) 個人の規則の無いアカウントは項が無くても警告なし", A._quota_thr("aaaaaaaa") == (None, ""))
    A.CFG["rc_off"] = {"aaaaaaaa": ["x"]}; _w = A._quota_thr("aaaaaaaa"); chk("(s1) quota_stop の項が無ければ警告（黙って停止を失わない）", _w[0] is None and "quota_stop" in _w[1])
    A.CFG["quota_stop"] = {}; chk("(s2) {} の明示は警告なし", A._quota_thr("aaaaaaaa") == (None, ""))
    A.CFG["quota_stop"] = {"AAAAAAAA": 0.8}; chk("(s3) 大文字の鍵も当たる", A._quota_thr("aaaaaaaa") == (0.8, ""))
    A.CFG["quota_stop"] = {"aaaa": 0.5, "aaaaaaaa": 0.8}; chk("(s4) 誤った鍵は警告し，正しい鍵の停止は保つ", A._quota_thr("aaaaaaaa")[0] == 0.8 and A._quota_thr("bbbbbbbb")[0] is None and "鍵" in A._quota_thr("bbbbbbbb")[1])
    json.dump({"quota": {"warn": "擬似の警告"}, "rc_warn": "擬似の rc 警告"}, open(A.ACCT_F, "w", encoding="utf-8"))
    _cw = A.cfg_warnings(); chk("(s5) 監視の警告は check の要対処に出る", any("擬似の警告" in x for x in _cw) and any("擬似の rc 警告" in x for x in _cw))
    os.remove(A.ACCT_F); chk("(s6) 状態が無ければ要対処なし", A.cfg_warnings() == [])
    _badc = os.path.join(d, "bad.json"); open(_badc, "w", encoding="utf-8").write("{壊れ")
    _rp = _sp.run([sys.executable, "-X", "utf8", "-c", "import sys,runpy;sys.argv=['publish.py','--public','--push'];runpy.run_path(r'%s',run_name='x')" % PUB], capture_output=True, text=True, encoding="utf-8", env=dict(os.environ, AROS_DIST=pd, AROS_CONFIG=_badc))
    chk("(s7) 設定を読めなければ公開の push を中止", _rp.returncode != 0 and "中止" in (_rp.stderr + _rp.stdout))
    _rp2 = _sp.run([sys.executable, "-X", "utf8", "-c", "import sys,runpy;sys.argv=['publish.py','--public'];runpy.run_path(r'%s',run_name='x')" % PUB], capture_output=True, text=True, encoding="utf-8", env=dict(os.environ, AROS_DIST=pd, AROS_CONFIG=os.path.join(d, "無い.json")))
    chk("(s9) 設定ファイルが無いだけなら中止しない", "中止" not in (_rp2.stderr + _rp2.stdout))
    hits("x = 1"); json.dump({"quota_stop": {"ABCD1234": 0.8}}, open(cfgp, "w", encoding="utf-8"))
    chk("(s8) 大文字の鍵の先頭 8 字も公開の走査で止める", hits("u = 'abcd1234-aaaa'") != "0")
print("全て合格" if ok else "不合格あり"); raise SystemExit(0 if ok else 1)
