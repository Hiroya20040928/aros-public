"""票 63：常駐の監視は，回帰試験に合格した版の aros.py だけを動かす（LESSON-031）．本物の監視・本物の台帳には触れない"""
import contextlib, importlib.util, io, json, os, shutil, subprocess, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); ok = True
def chk(n, c, d=""):
    global ok
    if callable(c):
        try: c = c()
        except Exception as e: c, d = False, f"例外 {type(e).__name__}: {e}"
    ok &= bool(c); print(("合格" if c else "不合格") + "：" + n + ("" if c else f"　{d}"), flush=True)
T = tempfile.mkdtemp(prefix="aros_w63_"); H = os.path.join(T, "body"); SH = os.path.join(T, "shared"); ST = os.path.join(T, "state")
for d in (os.path.join(H, "templates", "project"), os.path.join(H, ".aros"), SH, os.path.join(ST, "env")): os.makedirs(d)
B, C, G = os.path.join(H, "aros.py"), os.path.join(H, ".aros", "aros.py"), os.path.join(ST, "watch_good.py"); BOOT = os.path.join(ST, "env", "watch_boot.py")
REL, AP, AL, LOG = (os.path.join(SH, n) for n in ("releases.json", "approved.json", "watch_allow.json", "watch_allow_log.jsonl"))
shutil.copy(os.path.join(ROOT, "env", "watch_boot.py"), BOOT)
open(os.path.join(T, "config.json"), "w").write("{}"); open(os.path.join(H, "VERSION"), "w").write("9.9.9")
os.environ.update(AROS_CONFIG=os.path.join(T, "config.json"), AROS_SHARED=SH, AROS_STATE_DIR=ST, AROS_HOME=H); os.environ.pop("AROS_WATCH_READY", None)
SRC = open(os.environ.get("AROS_TEST_TARGET") or os.path.join(ROOT, "aros.py"), encoding="utf-8").read()
def wr(p, tag, src=None): open(p, "w", encoding="utf-8", newline="\n").write((SRC if src is None else src) + f"\n# {tag}\n")
def rel(**k): json.dump({v: {"ok": o, "sha": s} for v, (o, s) in k.items()}, open(REL, "w"))
def rm(*ps):
    for p in ps:
        if os.path.exists(p): os.remove(p)
def load(p):
    sp = importlib.util.spec_from_file_location("w63", p); A = importlib.util.module_from_spec(sp); sp.loader.exec_module(A); return A
same = lambda a, b: a is not None and os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
try:
    wr(B, "未監査の編集"); wr(C, "合格した版"); A = load(B); K = load(C); h = A.sha_norm
    chk("(a0) 本体・写しとも起動台本を見つける", A._boot() and K._boot())
    rel(a=(True, h(C))); chk("(a) 本体が未合格なら写しを選ぶ", same(A._watch_target(), C) and same(K._watch_target(), C))
    n0 = len(A._BOOT_M[1]._SYN); [A._watch_target() for _ in range(5)]; chk("(a1) 周回ごとの確かめで，台本も版も構文を調べ直さない", lambda: n0 == len(A._BOOT_M[1]._SYN) == 1 and A._boot() is A._BOOT_M[1])
    rel(a=(True, h(C)), b=(True, h(B))); chk("(a2) 両方が合格なら写しを選ぶ（rollback で写しを戻した時に本体へ進まない）", same(A._watch_target(), C) and same(K._watch_target(), C))
    rel(a=(False, h(C)), b=(False, h(B))); chk("(b) 不合格の記録は合格とみなさない", A._watch_target() is None and K._watch_target() is None)
    json.dump({h(C): {"t": "x"}}, open(AP, "w")); chk("(b3) 版ごとの記録が上書きされても，合格の一覧にある写しを選ぶ", same(A._watch_target(), C)); rm(AP)
    rel(a=(1, h(C)), b=("true", h(B))); chk("(b2) ok が真偽値の真でなければ使わない", A._watch_target() is None)
    rel(a=(True, h(B))); chk("(c) 写しが改変され本体が合格なら本体を選ぶ", same(K._watch_target(), B))
    rm(REL); chk("(d) 記録が無ければ None", A._watch_target() is None)
    for bad in ("{", "[]", "3", '{"a": 5}', '{"a": {"ok": true}}', '{"a": {"ok": true, "sha": [1]}}'):
        for p in (REL, AP): open(p, "w").write(bad)
        chk(f"(d2) 壊れた記録 {bad} で落ちず None", lambda: A._watch_target() is None)
    rm(AP); rel(a=(True, h(C)))
    A.watch_allow("試験の理由"); chk("(e) 緊急の許可で本体を選び，理由が残る", same(K._watch_target(), B) and json.load(open(AL, encoding="utf-8"))["reason"] == "試験の理由")
    wr(B, "許可の後の編集"); chk("(f) 許可の後に編集すると効力を失う", same(K._watch_target(), C))
    A.watch_allow("再度"); A.watch_allow(""); chk("(g) 取り消すと写しへ戻る", same(K._watch_target(), C) and not os.path.exists(AL)); A.watch_allow("")
    lg = [json.loads(x) for x in open(LOG, encoding="utf-8")]; chk("(g2) 許可の理由と取り消しの履歴が残る", [x.get("reason", "取消") for x in lg] == ["試験の理由", "再度", "取消"], lg)
    try: K.watch_allow("x"); r = False
    except K.Refuse: r = True
    chk("(h) 写しからは許可できない", r and not os.path.exists(AL))
    wr(B, "", "def (:"); r = False
    try: A.watch_allow("x")
    except SyntaxError: r = True
    chk("(i) 構文の誤った版は許可しない", r and not os.path.exists(AL)); wr(B, "未監査の編集")
    # 起動し直し：本体の未合格の編集では動かず，写しが替わった時だけ起動し直す．子は台本から始める
    sp = []; out = io.StringIO(); pc = []
    def popen(argv, **k): sp.append(argv); raise OSError("試験では起動しない")
    K._py = lambda: sys.executable; K.subprocess = type("S", (), {"Popen": staticmethod(popen), "DETACHED_PROCESS": 8, "CREATE_NO_WINDOW": 0x08000000}); K._watch_retake = lambda *a: None; K._ACCT_MUTEX = None
    import py_compile; pc0 = py_compile.compile; py_compile.compile = lambda f, *a, **k: (pc.append(f), pc0(f, *a, **k))[1]
    def tick(n):
        with contextlib.redirect_stderr(out): [K._watch_reload_if_changed() for _ in range(n)]
    tick(3); chk("(j) 変化が無ければ起動し直さない", not sp)
    wr(B, "未監査の編集 2"); tick(4); chk("(k) 本体の未合格の編集では起動し直さない", not sp)
    wr(C, "直接の改変"); tick(4); chk("(l) 合格していない写しへは起動し直さず，1 回だけ知らせる", not sp and out.getvalue().count("合格した版の aros.py が無い") == 1, out.getvalue())
    rel(a=(True, h(C))); tick(1); chk("(m) 合格した写しでも 1 周期目は待つ", not sp); tick(1)
    chk("(n) 2 周期目で，合格した写しの構文を確かめ，本体でなく台本を起動する", sp and all(same(x[3], BOOT) and x[4:] == ["account-watch"] for x in sp) and len(pc) == 1 and same(pc[0], C), (sp, pc)); py_compile.compile = pc0
    K2 = load(C); K2.AROS_BOOT_SHA = "0" * 64; K2._watch_reload_if_changed(); chk("(n2) 基準は，台本が実行した中身の指紋", K2._WATCH_SRC == "0" * 64)
    # 実際の起動口（account_watch は印を出すだけの関数に替えたファイルを使う）
    stub = SRC.replace('if __name__ == "__main__":', 'def account_watch(once=False): return "印 " + TAG + " " + os.path.abspath(__file__) + " " + sys.argv[0] + " " + str(once) + " " + str(globals().get("AROS_BOOT_SHA"))[:8] + " " + str(sys.modules["__main__"].account_watch is account_watch)\n\n\nif __name__ == "__main__":')
    chk("(o0) 差し込みが 1 か所", stub.count("def account_watch(once=False): return") == 1)
    body = lambda: wr(B, "", 'TAG = "body"\n' + stub); body(); wr(C, "", 'TAG = "copy"\n' + stub); open(G, "w").close(); rm(G)
    def run(*a, f=BOOT, **k):
        r = subprocess.run([sys.executable, "-X", "utf8", f, "account-watch", *a], capture_output=True, text=True, encoding="utf-8", timeout=180, cwd=T, **k); return r.returncode, r.stdout, r.stderr
    one = lambda r, tag: r[0] == 0 and r[1].count("印 ") == 1 and "印 " + tag in r[1]
    rel(a=(True, h(C))); r = run(); chk("(o) 台本は写しを動かし，場所・引数・指紋・__main__ が写しのものになる", one(r, "copy") and r[1].lower().count(C.lower()) == 2 and h(C)[:8] in r[1] and "False " in r[1] and r[1].strip().endswith("True"), r)
    r = run(f=B); chk("(o2) 本体から起動しても，台本を通って写しが 1 回だけ動く", one(r, "copy"), r)
    r = run("--once"); chk("(p) --once を引き継ぐ", one(r, "copy") and " True " in r[1], r)
    wr(B, "", "def (:"); r = run(); chk("(q0) 本体が構文の誤りでも，台本は写しを動かす", one(r, "copy"), r)
    body(); rel(a=(True, h(B))); r = run(); chk("(q) 写しが未合格で本体が合格なら本体を動かす", one(r, "body"), r); chk("(q2) すぐ終わった版は控えにしない", not os.path.exists(G)); pd = os.path.join(ST, "account_watch.pid"); M = A._boot(); D0 = open(B, "rb").read()
    import threading
    open(pd, "w").write("1"); tt = threading.Thread(target=M.keep_good, args=(ST, {"sha": h(B), "data": D0}, 0.05, 3), daemon=True); tt.start(); tt.join(1); chk("(q2b) 監視の権利を持たない間は控えを置かない", tt.is_alive() and not os.path.exists(G)); open(pd, "w").write(str(os.getpid())); tt.join(10); chk("(q2c) 権利を持って動き続ければ控えを置く", lambda: h(G) == h(B)); rm(pd)
    wr(B, "未監査", 'TAG = "edit"\n' + stub); r = run(); chk("(q3) 写しも本体も合格した版でなければ，控えの合格版が写しの場所を名乗って動く", one(r, "body") and r[1].lower().count(C.lower()) == 2 and "控えで動く" in r[2], r)
    open(G, "a").write("# 改変\n"); r = run(); chk("(r) 控えも改変され，合格した版が無ければ，知らせて写しで動く", one(r, "copy") and "合格した版の aros.py が無い" in r[2], r)
    rm(REL, G); r = run(); chk("(r2) 合格の記録が無くても写しで 1 回だけ動き，控えは置かない", one(r, "copy") and not os.path.exists(G), r)
    shutil.copy(B, G); r = run(); chk("(r3) 合格の記録が読めない時は，控えを先に使い，知らせる", one(r, "edit") and "合格した版の aros.py が無い" in r[2], r)
    wr(G, "", "raise ValueError('控えの失敗')\n"); r = run(); r1 = run(); chk("(r4) 控えが落ちれば，理由を残し，次の起動で写しを使う", r[0] == 1 and "控えの失敗" in r[2] and one(r1, "copy"), (r, r1)); rm(G, os.path.join(ST, "watch_skip.json"))
    rel(a=(True, h(C))); wr(B, "", "raise ValueError('読み込みの失敗')\n" + stub); al = lambda t: json.dump({"sha": h(B), "t": t}, open(AL, "w")); al("1"); r = run(); r1 = run()
    chk("(r5) 許可した本体が落ちれば，理由を残し，次の起動で合格した写しを使う", r[0] == 1 and "読み込みの失敗" in r[2] and one(r1, "copy"), (r, r1)); al("2"); r = run(); chk("(r6) 許し直せば，また本体を使う", r[0] == 1 and "読み込みの失敗" in r[2], r)
    rm(AL); wr(C, "", "raise ValueError('合格版の失敗')\n"); rm(G, os.path.join(ST, "watch_skip.json")); rel(a=(True, h(C))); r = run(); chk("(r7) 合格した版が落ちれば理由を残し，控えにしない", r[0] == 1 and "合格版の失敗" in r[2] and not os.path.exists(G), r); r = run(); chk("(r8) 他に合格した版が無ければ，落ちた版でも試し続ける", r[0] == 1 and "合格版の失敗" in r[2], r)
    body(); rel(a=(True, h(C)), b=(True, h(B))); r = run(); chk("(r9) 合格した写しが落ちた後は，合格した本体を使う", one(r, "body"), r); sk = os.path.join(ST, "watch_skip.json"); json.dump({h(C): ["許可", time.time() - 21700]}, open(sk, "w")); chk("(r10) 6 時間の後は写しへ戻って試す", same(A._watch_target(), C)); rm(G, sk)
    wr(C, "", "def (:"); body(); rel(a=(True, h(C)), b=(True, h(B))); r = run(); chk("(s) 写しが構文の誤りなら，合格した本体を動かす", one(r, "body") and "無い" not in r[2], r)
    rm(C); rel(a=(True, h(B))); r = run(); chk("(t) 写しの無い構成でも動く", one(r, "body"), r)
    wr(B, "", "def (:"); rm(G); r = run(); chk("(u) 動かせるファイルが 1 つも無ければ，理由を残して終了コード 1", r[0] == 1 and "監視を始められない" in r[2], r)
    body(); rel(); lp = os.path.join(ST, "account_watch.log"); rm(lp); pw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if os.path.exists(pw): subprocess.run([pw, "-X", "utf8", BOOT, "account-watch"], cwd=T, timeout=180); chk("(v) 出力先の無い起動でも，知らせが監視の記録に残る", lambda: "合格した版の aros.py が無い" in open(lp, encoding="utf-8").read())
    if os.path.exists(pw): open(lp, "w").write("x" * 1_000_001); subprocess.run([pw, "-X", "utf8", BOOT, "account-watch"], cwd=T, timeout=180); chk("(v2) 1 MB を超えた記録は .old へ移り，起動の pid が残る", lambda: os.path.getsize(lp + ".old") == 1_000_001 and os.path.getsize(lp) < 10000 and "起動 pid " in open(lp, encoding="utf-8").read())
    rm(BOOT); r = run(f=B); chk("(w) 台本の無い構成は従来どおり自分で動く", one(r, "body") and "合格" not in r[2], r)
    open(BOOT, "w").write("def (:"); r = run(f=B); chk("(x) 台本が壊れていれば，知らせて自分で動く", one(r, "body") and "起動台本" in r[2], r)
    er = io.StringIO(); wr(C, "合格した版"); D = load(C)
    with contextlib.redirect_stderr(er): x = [D._watch_target() for _ in range(3)]
    chk("(x2) 台本が壊れている間は起動し直さず，知らせは 1 回だけ", x == [None] * 3 and er.getvalue().count("起動台本") == 1, er.getvalue())
    # タスクの起動先（本物のタスクには触れない）
    shutil.copy(os.path.join(ROOT, "env", "watch_boot.py"), BOOT); w = os.path.join(os.path.dirname(D._py()), "pythonw.exe"); w = w if os.path.isfile(w) else D._py()
    for n, t, p in (("無い", None, False), ("本体", (False, w), True), ("台本", (True, w), False)):
        D._watch_task = lambda: t; chk(f"(y1) 点検：起動先が{n}", bool(D._watch_task_prob()) is p)
    D._watch_task = lambda: (True, w); rm(BOOT); chk("(y1b) タスクが指す台本が無ければ知らせる", "0 本" in (D._watch_task_prob() or "")); open(BOOT, "w").write("def (:"); chk("(y1c) 壊れていても知らせる", "0 本" in (D._watch_task_prob() or "")); D._watch_task = lambda: (False, w); chk("(y1d) 台本が壊れ，起動先が本体なら，そのことを知らせる", "本体を直接" in (D._watch_task_prob() or "")); D._watch_task = lambda: (True, w); shutil.copy(os.path.join(ROOT, "env", "watch_boot.py"), BOOT)
    chk("(y2) 起動先が済みなら，--apply でも何もしない", "済み" in D.watch_task(True)); D._watch_task = lambda: (False, w); chk("(y3) 既定は表示だけ", "--apply" in D.watch_task())
    class S:
        def __getattr__(s, k): return getattr(subprocess, k)
        def run(s, *a, **k): return subprocess.CompletedProcess(a, 1, b"", b"")
    D.subprocess = S()
    try: D.watch_task(True); r = ""
    except D.Refuse as e: r = str(e)
    chk("(y4) 権限が足りず替わらなければ，成功と言わない", "管理者" in r, r)
    pf = os.path.join(ROOT, "env", "publish.py")
    if os.path.exists(pf):  # 公開版には入らない
        import ast; L = next(ast.literal_eval(n.value) for n in ast.parse(open(pf, encoding="utf-8").read()).body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "ALLOW")
        chk("(z) 門は全て配布の一覧に在る", all("env/" + g in L for g in A.GATES) and all(os.path.isfile(os.path.join(ROOT, x)) for x in L if "*" not in x), [x for x in L if "*" not in x and not os.path.isfile(os.path.join(ROOT, x))])
finally: shutil.rmtree(T, ignore_errors=True)
print("全合格" if ok else "不合格あり"); sys.exit(0 if ok else 1)
