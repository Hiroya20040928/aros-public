"""登録を外した MCP の接続を，外す前に始まった会話の作業と数えない（票 66．2027-01-01）"""
import importlib.util, json, os, shutil, sys, tempfile, time, types
R = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); ok = True; T = tempfile.mkdtemp(prefix="aros_marks_")
J, S = os.path.join(T, "claude.json"), os.path.join(T, "state"); F = os.path.join(S, "mcp_marks.json")
os.environ.update(AROS_CLAUDE_JSON=J, AROS_PLUGINS_D=os.path.join(T, "plugins"), AROS_STATE_DIR=S, AROS_SESSIONS_D=os.path.join(T, "sessions"), AROS_SHARED=os.path.join(T, "shared"), AROS_TRANSCRIPTS=os.path.join(T, "tr"))
sp = importlib.util.spec_from_file_location("ar", os.environ.get("AROS_TEST_TARGET") or os.path.join(R, "aros.py")); A = importlib.util.module_from_spec(sp); sp.loader.exec_module(A)
def chk(n, f):
    global ok
    try: c = bool(f() if callable(f) else f)
    except Exception as e: c = False; n += f"（例外 {type(e).__name__}: {e}）"
    ok &= c; print("合格" if c else "不合格", n)
def reg(*names): json.dump({"mcpServers": {n: {"command": f"c:/x/{n}.exe"} for n in names}}, open(J, "w", encoding="utf-8"))
def put(x): open(F, "w", encoding="utf-8").write(x if isinstance(x, str) else json.dumps(x))
def mem(): return json.load(open(F, encoding="utf-8"))
class P:
    def __init__(s, *c): s.c = list(c)
    def name(s): return s.c[0].rsplit("/", 1)[-1]
    def cmdline(s): return s.c
W = lambda *c: A._is_work(P(*c), A._mcp_marks()); col, oth = "c:/x/colab-mcp.exe", "c:/x/other-srv.exe"
reg("other-srv"); chk("m0 一度も登録を見ていない接続は作業と数える", lambda: W(col))
reg("colab-mcp", "other-srv"); chk("m1 登録中の接続は作業と数えない", lambda: not W(col))
reg("other-srv"); chk("m2 登録を外した後も，接続を作業と数えない", lambda: not W(col) and not W(oth))
chk("m3 登録簿が一時的に読めなくても，覚えた目印を使う", lambda: (open(J, "w").write("{壊れ"), not W(col) and not W(oth))[1])
reg("other-srv"); chk("m4 道具の命令は，外した接続の名を含んでも作業と数える", lambda: W("bash.exe", "-c", "(( BASH_VERSINFO[0] >= 4 )) && colab-mcp") and W("python.exe", "train.py"))
t = time.time(); put({"colab-mcp": t - 15 * 86400, "other-srv": t}); chk("m5 14 日を過ぎた目印は使わない", lambda: W(col) and not W(oth))
put({"colab-mcp": t - 13 * 86400, "other-srv": t - 7200}); chk("m6 期限の中の目印は使い，登録中のものだけ時刻を新しくする", lambda: not W(col) and mem()["other-srv"] >= t and mem()["colab-mcp"] < t - 12 * 86400)
m0 = mem(); chk("m7 1 時間以内の見直しでは書き直さない", lambda: not W(oth) and mem() == m0)
for i, x in enumerate(("", "{壊れ", "[1]", "null", {"colab-mcp": "x", "cmd": t, "flag-srv": True})): put(x); chk(f"m8-{i} 壊れた覚えでも，今の登録は読め，書き直す", lambda: not W(oth) and W(col) and set(mem()) == {"other-srv"} and W("c:/x/flag-srv.exe"))
js, A.jsave = A.jsave, lambda *a: (_ for _ in ()).throw(OSError("試験：書けない")); os.remove(F); chk("m9 覚えを書けなくても，今の登録の目印を返す", lambda: not W(oth)); A.jsave = js
reg("colab-mcp"); A._kids_map = lambda: {}; A._rot_retired = lambda: {}; chk("m10 終了の候補が無い見回りでも，登録中の目印を覚える", lambda: A.retire_procs() == [] and "colab-mcp" in mem())
put({"colab-mcp": t + 7200}); reg("other-srv"); chk("m11 時計が戻っても覚えを失わない", lambda: not W(col) and "colab-mcp" in mem() and mem()["colab-mcp"] <= time.time())
for dd, want in ((13.99, False), (14.01, True)): put({"colab-mcp": time.time() - dd * 86400}); chk(f"m12 期限の境界 {dd} 日", lambda: W(col) is want)
# 本番の経路：見回りの子の数え方が，覚えた目印を使う
class Q:
    def __init__(s, pid): s.pid = pid
    def name(s): return "colab-mcp.exe" if s.pid == 2 else "python.exe"
    def cmdline(s): return [col] if s.pid == 2 else ["python.exe", "train.py"]
    def create_time(s): return 1010.0
class NSP(Exception): pass
real = sys.modules.get("psutil"); sys.modules["psutil"] = types.SimpleNamespace(Process=Q, NoSuchProcess=NSP); late = lambda *k: A._late_children(1, 1000.0, kids={1: list(k)}); os.path.exists(F) and os.remove(F)
reg("other-srv"); chk("m13 覚えが無ければ，本番の数え方は接続を作業と数える", lambda: late(2) == 1)
reg("colab-mcp"); A._mcp_marks(); reg("other-srv"); chk("m14 登録を外した後，本番の数え方は接続を数えず，作業は数える", lambda: late(2) == 0 and late(2, 3) == 1)
if real: sys.modules["psutil"] = real
else: del sys.modules["psutil"]
# 秘密と広い語は覚えない（値は全てダミー）
def raw(*v): json.dump({"mcpServers": {str(i): {"command": a[0], "args": a[1:]} for i, a in enumerate(v)}}, open(J, "w", encoding="utf-8"))
SEC = (("npx", "-y", "mcp-remote", "https://x/sse?key=dummykey", "--header", "Authorization: Bearer dummytoken"), ("npx", "--api-key", "sk-dummy123456", "pkg-after-key"), ("uvx", "db-server", "postgresql://u:dummypass@h/db"), ("node", "c:/t/srv-main.js", "API_KEY=dummyvalue", "dummysecret99"),
       ("uv", "--directory", "e:/proj/tool", "run", "main.py"), ("npx", "-y", "@scope/server-filesystem", "e:/research"), ("python", "-X", "utf8", "e:/tools/pc2_mcp.py"), ("python", "--token-file", "e:/secret/dummy.py"), ("c:/x/colab-mcp.exe",))
os.remove(F); raw(*SEC); A._mcp_marks(); chk("m15 覚えるのは，実行ファイル名・スクリプトの絶対パス・パッケージ名だけ", lambda: set(mem()) == {"mcp-remote", "db-server", "c:/t/srv-main.js", "@scope/server-filesystem", "e:/tools/pc2_mcp.py", "colab-mcp"}); print("　覚えた目印：", sorted(mem()))
live = A._mcp_marks(); chk("m16 登録中の照合は従来の語を全て使う", {"e:/research", "sk-dummy123456", "main.py", "e:/proj/tool"} <= live)
raw(); chk("m17 外した後，フォルダや一般のスクリプト名が一致するだけの作業は，作業と数える", lambda: all(W("python.exe", a) for a in ("e:/research/sim/run_long.py", "e:/other/main.py", "e:/proj/tool_sweep.py")) and not W("python", "-X", "utf8", "e:/tools/pc2_mcp.py"))
json.dump({"mcpServers": {"a": {"command": "abcdef", "args": 5}, "b": {"command": 7}}, "projects": {"p": {"mcpServers": [1]}}}, open(J, "w")); chk("m18 型の壊れた登録でも見回りが落ちない", lambda: A.retire_procs() == [])
M2 = (("python", "-X", "utf8", "-m", "srv_tools.main"), ("uvx", "--from", "pkg-tools", "srv"), ("uvx", "--from", "git+https://u:dummypass@h/r", "srv-long"), ("python", "c:/t/run_all.py", "-m", "dummysecret"), ("python", "-m", "dummy=secret"))
os.remove(F); raw(*M2); A._mcp_marks(); chk("m21 python -m と uvx --from は，指定の語ごと覚え，鍵を含み得る形は覚えない", lambda: set(mem()) == {"-m srv_tools.main", "--from pkg-tools", "c:/t/run_all.py"}); print("　覚えた目印：", sorted(mem()))
raw(); chk("m22 登録を外した後，その接続は数えず，名だけが一致する作業は数える", lambda: not W("python.exe", "-X", "utf8", "-m", "srv_tools.main") and not W("uvx.exe", "--from", "pkg-tools", "srv") and W("python.exe", "pkg-tools/train.py"))
os.remove(F); raw(("c:/t/pythonw.exe", "c:/t/srv_a.py"), ("cmd", "/c", "c:/t/python3.13.exe", "srv.py"), ("dotnet", "c:/t/tool.dll"), ("c:/t/python.exe", "c:/t/srv_b.py")); A._mcp_marks(); chk("m23 実行役は，名前でも絶対パスでも覚えない", lambda: set(mem()) == {"c:/t/srv_a.py", "c:/t/srv_b.py"}); print("　覚えた目印：", sorted(mem())); raw()
# 錠：他の書き手が持つ間は 1 秒で諦め，書き手の分を消さない
reg("other-srv"); put({}); lk = A.locked(F); lk.__enter__(); t1 = time.time(); r = W(oth); w = time.time() - t1; chk("m19 錠が取れなければ長く待たず，上書きもしない", not r and w < 10 and mem() == {}); lk.__exit__(None, None, None)
js = A.jsave; lo = A.locked
class L(lo):
    def __enter__(s): r = super().__enter__(); put({"peer-srv": time.time()}); return r
A.locked = L; put({}); A._mcp_marks(); A.locked = lo; chk("m20 錠を待つ間に他の書き手が足した目印を残す", set(mem()) == {"peer-srv", "other-srv"})
shutil.rmtree(T, ignore_errors=True); print("全て合格" if ok else "不合格あり"); sys.exit(0 if ok else 1)
