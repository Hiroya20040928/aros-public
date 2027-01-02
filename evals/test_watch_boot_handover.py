"""票 63：起動台本を通る監視の起動し直しを，実際の処理で確かめる．本体が壊れていても，合格した写しどうしで引き継ぎ，周回は重ならず 1 本だけ残る．
本物の監視に触れないよう，mutex の名を替え，周回の中身は「時刻と版を書いて例外を出す」に差し替えた aros.py を使う"""
import hashlib, json, os, shutil, subprocess, sys, tempfile, time
if os.name != "nt": print("全て合格（Windows だけの機能）"); sys.exit(0)
import psutil
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); ok = True
def chk(n, c, info=""):
    global ok
    print(("合格 " if c else "不合格 ") + n, "" if c else info); ok &= bool(c)
def wait(f, s):
    e = time.time() + s
    while time.time() < e:
        if f(): return True
        time.sleep(0.2)
    return False
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
    H, SH, ST = (os.path.join(d, n) for n in ("body", "shared", "state")); B, C, BOOT = os.path.join(H, "aros.py"), os.path.join(H, ".aros", "aros.py"), os.path.join(ST, "env", "watch_boot.py"); LP, ER = os.path.join(d, "laps.txt"), os.path.join(d, "err.txt")
    for x in (os.path.join(H, "templates", "project"), os.path.dirname(C), SH, os.path.dirname(BOOT)): os.makedirs(x)
    shutil.copy(os.path.join(ROOT, "env", "watch_boot.py"), BOOT); open(os.path.join(H, "VERSION"), "w").write("9.9.9"); open(os.path.join(d, "conf.json"), "w").write("{}")
    src = open(os.path.join(ROOT, "aros.py"), encoding="utf-8").read(); nm, mn = "Local\\\\AROS_account_watch", 'if __name__ == "__main__":'; assert src.count(nm) >= 1 and src.count(mn) == 1
    src = src.replace(nm, nm + f"_boot_{os.getpid()}").replace(mn, f'''def _cfg_refresh(log=None):
    open({LP!r}, "a").write(f"{{os.getpid()}} {{time.time()}} {{TAG}}\\n"); raise RuntimeError("試験の周回")
_raise_self = lambda: True


{mn}''')
    def put(tag):
        b = (f'TAG = "{tag}"\n' + src).encode("utf-8"); rp = os.path.join(SH, "releases.json"); r = json.load(open(rp)) if os.path.exists(rp) else {}
        open(C + ".n", "wb").write(b); os.replace(C + ".n", C); r[tag] = {"ok": True, "sha": hashlib.sha256(b).hexdigest()}; open(rp + ".n", "w").write(json.dumps(r)); os.replace(rp + ".n", rp)
    def laps():
        try: return [(int(a), float(b), c) for a, b, c in (x.split() for x in open(LP).read().splitlines())]
        except (OSError, ValueError): return []
    env = dict(os.environ, AROS_HOME=H, AROS_STATE_DIR=ST, AROS_SHARED=SH, AROS_TRANSCRIPTS=os.path.join(d, "tr"), AROS_CLAUDE_JSON=os.path.join(d, "c.json"), AROS_CONFIG=os.path.join(d, "conf.json"), AROS_ACCT_INTERVAL="0.3", AROS_NO_OPEN="1", PYTHONUTF8="1"); env.pop("AROS_WATCH_READY", None)
    open(B, "w", encoding="utf-8").write("def (:\n"); put("v1")
    err = open(ER, "w", encoding="utf-8"); a = subprocess.Popen([sys.executable, "-X", "utf8", BOOT, "account-watch"], env=env, stdout=err, stderr=err, cwd=d, creationflags=0x08000000); seen = {}
    alive = lambda: [p for p in {x[0] for x in laps()} if psutil.pid_exists(p)]; text = lambda: open(ER, encoding="utf-8", errors="replace").read()[-1500:]
    try:
        chk("本体が壊れていても，台本から合格した写しが周回する", wait(lambda: len(laps()) >= 2, 300) and laps()[0][2] == "v1", text()); old = laps()[0][0] if laps() else 0
        put("v2"); chk("合格した新しい写しへ替わる", wait(lambda: laps() and laps()[-1][2] == "v2", 400), text())
        L = laps(); chk("二つの監視の周回が重ならない", max((t for p, t, _ in L if p == old), default=9e99) <= min((t for p, t, _ in L if p != old), default=0), L[-5:])
        chk("旧い監視は終わり，1 本だけ残る", wait(lambda: len(alive()) == 1 and alive() != [old], 120), alive())
        n = len(laps()); open(B, "w", encoding="utf-8").write("# 未監査の編集\n"); chk("本体の編集では替わらない", wait(lambda: len(laps()) > n + 8, 120) and len({p for p, _, _ in laps()}) == 2, laps()[-3:])
    finally:
        for p in {a.pid} | {x[0] for x in laps()}:  # この試験が起動した処理だけ（台本の場所を引数に持つ）
            try:
                q = psutil.Process(p)
                if BOOT in q.cmdline(): q.kill(); q.wait(30)
            except psutil.Error: pass
        err.close()
print("全て合格" if ok else "不合格あり"); sys.exit(0 if ok else 1)
