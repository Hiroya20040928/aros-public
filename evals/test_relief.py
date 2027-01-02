"""票 67：逼迫が続き，利用者の入力が 10 分ない時だけ，承認された常駐を止める．本物の常駐には触れない（試験が自分で起動した処理だけを終了する）．
AROS_TEST_TARGET で旧版に替えられる"""
import importlib.util, json, os, shutil, subprocess, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); ok = True


def chk(name, c, x=""):
    global ok
    print(("合格 " if c else "不合格 ") + name, "" if c else x); ok &= bool(c)


if os.name != "nt": print("（Windows だけの機能：省く）"); sys.exit(0)
d = tempfile.mkdtemp(); os.makedirs(os.path.join(d, "state")); os.environ.update(AROS_STATE_DIR=os.path.join(d, "state"), AROS_SHARED=os.path.join(d, "shared"))
sp = importlib.util.spec_from_file_location("aros_rl", os.environ.get("AROS_TEST_TARGET") or os.path.join(ROOT, "aros.py")); A = importlib.util.module_from_spec(sp); sp.loader.exec_module(A)
if not hasattr(A, "_relief_tick"): chk("(0) 能動的な解放がある", False); sys.exit(1)
kids = []
try:
    T = 1e6; R = A._RELIEF; ran = []
    real_run, real_shell, real_mic, real_idle = A._relief_run, A._relief_shell, A._mic_busy, A._idle_sec
    A._relief_run = lambda n, cf: ran.append("止める"); A._relief_shell = lambda t: ran.append("測る")
    def go(t, cf=5.0, idle=900.0, cpu=False):
        ran.clear(); A._RES["cpu_p"] = cpu; h = A._relief_tick(t, cf, idle)
        if h: h.join(10)
        return list(ran)
    def reset(**c): R.update(since=None, next=0.0, th=None, sh=None); A.CFG.pop("relief_apps", None); A.CFG.pop("relief_explorer", None); A.CFG.update(c)
    N = ["arosreliefx*.exe"]
    reset(); chk("(a) 設定が無ければ何もしない", go(T) == [] and go(T + 90) == [])
    reset(relief_apps=N); chk("(b) 逼迫の 1 回目では止めない", go(T) == []); chk("(b2) 1 分続けば止める", go(T + 61) == ["止める"])
    chk("(b3) 30 分の間は繰り返さない", go(T + 200) == []); chk("(b4) 30 分の後も逼迫なら再び止める", go(T + 61 + 1801) == ["止める"])
    reset(relief_apps=N); go(T); chk("(c) 利用者が操作中なら止めない", go(T + 90, idle=30.0) == []); chk("(c2) 離れれば止める", go(T + 120) == ["止める"])
    reset(relief_apps=N); go(T); go(T + 30, cf=15.0); chk("(d) 途中で余裕が戻れば数え直す", go(T + 65) == []); chk("(d2) 余裕があり CPU も空いていれば止めない", go(T + 500, cf=15.0) == [])
    reset(relief_apps=N); go(T, cf=15.0, cpu=True); chk("(e) CPU の逼迫が続いても止める", go(T + 61, cf=15.0, cpu=True) == ["止める"])
    reset(relief_apps=N); A.commit_free_gb = lambda: None; go(T, cf=None); chk("(f) 余裕を測れない時は止めない", go(T + 61, cf=None) == [])
    reset(relief_explorer=True); chk("(g) エクスプローラーは余裕があっても 10 分おきに測る", go(T, cf=15.0) == ["測る"]); R["sh"] = (T, {}); chk("(g2) 10 分の前は測らない", go(T + 300, cf=15.0) == []); chk("(g3) 10 分の後に測る", go(T + 601, cf=15.0) == ["測る"])
    go(T + 700, cf=15.0, idle=5.0); chk("(g4) 利用者が戻れば測り直し", R["sh"] is None)
    A.CFG["relief_apps"] = ["*", "a*", 3, "*.exe", "Spotify.exe", "iCloud*.exe"]; chk("(h) 広すぎる型を捨てる", A._relief_names() == ["spotify.exe", "icloud*.exe"], A._relief_names())
    P = [(1, "spotify.exe", 1), (2, "code.exe", 2), (3, "icloudhome.exe", 3), (4, "winword.exe", 4), (5, "tailscaled.exe", 5), (6, "other.exe", 6)]; ids = lambda n, m: [p[0] for p in A._relief_targets(n, P, m)]
    chk("(i) 名前が合うものだけを選ぶ", ids(["spotify.exe", "icloud*.exe"], set()) == [1, 3])
    chk("(i2) 守る一覧は，設定に書かれていても止めない", ids(["code.exe", "winword.exe", "tailscale*.exe"], set()) == [])
    chk("(i3) 他のアプリがマイクを使用中（通話）なら止めない", ids(["spotify.exe"], {"line.exe"}) == []); chk("(i4) 使用中かが分からなければ止めない", ids(["spotify.exe"], None) == [])
    chk("(i5) 遠隔接続・会話・Word・防御は守る一覧に在る", {"claude.exe", "code.exe", "anydesk.exe", "tailscaled.exe", "nxserver.bin", "msmpeng.exe", "winword.exe", "explorer.exe", "opera.exe"} <= A.RELIEF_DENY)
    chk("(i6) マイクの記録を実際に読める", isinstance(real_mic(), set))
    # 本物の処理：名前の合う 1 本だけが終わる
    src = os.path.join(os.environ["SystemRoot"], "System32", "PING.EXE"); a, b = os.path.join(d, "arosreliefx1.exe"), os.path.join(d, "arosother.exe"); shutil.copy(src, a); shutil.copy(src, b)
    k = [subprocess.Popen([x, "-n", "60", "127.0.0.1"], stdout=subprocess.DEVNULL, creationflags=0x08000000) for x in (a, b)]; kids += k; time.sleep(0.5)
    A._mic_busy = lambda: set(); A._RES_LOG.clear(); A.commit_free_gb = lambda: 9.0
    A._idle_sec = lambda: 5.0; real_run(N, 5.0); chk("(j) 直前に利用者が戻れば終了しない", k[0].poll() is None and not A._RES_LOG)
    A._idle_sec = lambda: 900.0; real_run(N, 5.0); k[0].wait(10); chk("(j2) 名前の合う処理だけが終わり，記録が残る", k[1].poll() is None and len(A._RES_LOG) == 1 and "arosreliefx1.exe 1 本" in A._RES_LOG[0] and "5.0 GB → 9.0 GB" in A._RES_LOG[0], A._RES_LOG)
    # エクスプローラー：偽の処理で判定だけを試す
    import psutil
    class P0:
        def __init__(s, cpu): s.pid, s.cpu, s.dead, s.info = 7, cpu, False, {"name": "explorer.exe"}
        def username(s): return me
        def create_time(s): return 1.0
        def cpu_times(s): return type("C", (), {"user": s.cpu, "system": 0.0})()
        def kill(s): s.dead = True
    fo = A._file_op_busy; me = psutil.Process().username(); it, sl = psutil.process_iter, A.time.sleep
    A._file_op_busy = lambda: False
    def shell(c0, c1, idle=900.0):
        p = P0(c0); psutil.process_iter = lambda *_: [p]; A.time.sleep = lambda s: None; A._idle_sec = lambda: idle; R["sh"] = None; A._RES_LOG.clear()
        try: real_shell(T); one = p.dead; p.cpu = c1; real_shell(T + 600); return one, p.dead, len(A._RES_LOG)
        finally: psutil.process_iter, A.time.sleep = it, sl
    chk("(k) 平均 60 % なら起動し直し，1 回目は測るだけ", shell(100, 460) == (False, True, 1)); chk("(k2) 平均 10 % なら触らない", shell(100, 160) == (False, False, 0)); chk("(k3) 利用者が戻っていれば触らない", shell(100, 460, 5.0) == (False, False, 0))
    chk("(k4) 進行中の窓の有無を実際に調べられる", isinstance(fo(), bool)); A._file_op_busy = lambda: True; r = shell(100, 460); chk("(k5) ファイルの移動・複写の途中は起動し直さず，理由を残す", r == (False, False, 1), r); A._file_op_busy = fo
    A._file_op_busy = lambda: False; pp = A.subprocess.Popen
    for n, back, w in (("現れる", True, "起動した"), ("現れない", False, "現れない")):
        p = P0(100); ran = []; psutil.process_iter = lambda *_: [p] if not p.dead or (ran and back) else []; A.time.sleep = lambda s: None; A._idle_sec = lambda: 900.0; R["sh"] = None; A._RES_LOG.clear(); A.subprocess.Popen = lambda a, **k: ran.append(a)
        try: real_shell(T); p.cpu = 460; real_shell(T + 600)
        finally: psutil.process_iter, A.time.sleep, A.subprocess.Popen = it, sl, pp
        chk(f"(k6) 自動で戻らない時は起動し，結果を確かめて記録する：{n}", len(ran) == 1 and len(A._RES_LOG) == 1 and A._RES_LOG[0].split("．")[-1].find(w) >= 0, (ran, A._RES_LOG))
    A._file_op_busy = fo
finally:
    for x in kids:
        if x.poll() is None: x.kill()
    shutil.rmtree(d, ignore_errors=True)
print("全て合格" if ok else "不合格あり"); sys.exit(0 if ok else 1)
