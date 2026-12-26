"""結合試験 3/3（改行コード・引継ぎ・固定版・配布・教訓・報告）．本番の aros.py を別プロセスで動かす．"""
from package_base import *
r = run("init", d, "--title", "試験テーマ"); t("（準備）init", r.returncode == 0, r.stderr)
b = run(*P, "add", "G0", "P0", "引数不足の試験の票", "exit 1").stdout.strip()
# 監査 A7：改行コード
f2 = os.path.join(base, "改行"); run("init", f2, "--title", "改行")
p2 = os.path.join(f2, "governance", "CHARTER.md"); s = open(p2, "rb").read().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"); open(p2, "wb").write(s)
t("CRLF への変換を無断変更と誤検出しない", "承認なしに変わった" not in run("-p", f2, "check").stdout)
# 監査 A13：引継ぎの見出しの偽装
run(*P, "handoff", "済み\n## 偽の見出し", "未解決", "次は本物", "理由")
s = run("session-start", stdin=json.dumps({"cwd": os.path.join(d, "governance")})).stdout
t("引継ぎに見出しを混ぜても解析が壊れない", "次は本物" in s, s[-400:])
t("AROS 外では何も出さない", run("session-start", stdin=json.dumps({"cwd": tempfile.gettempdir()})).stdout.strip() == "")
# 監査 A9：固定版が壊れても警告して表示
open(os.path.join(d, ".aros", "aros.py"), "w").write("raise SystemExit(3)")
s = run("session-start", stdin=json.dumps({"cwd": d})).stdout
t("固定版が壊れたら警告して本体で表示", "AROS 警告" in s and "次の作業票" in s, s[:300])
t("試験の合格の記録が無い版は upgrade でも配らない（査読 E02）", run(*P, "upgrade").returncode == 2)
import hashlib as _h
_rel = os.path.join(os.environ["AROS_SHARED"], "releases.json"); _A = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "aros.py")
json.dump({open(os.path.join(os.path.dirname(_A), "VERSION"), encoding="utf-8").read().strip(): {"ok": True, "sha": _h.sha256(open(_A, "rb").read().replace(b"\r\n", b"\n")).hexdigest(), "gates": {g: _h.sha256(open(os.path.join(os.path.dirname(_A), "env", g), "rb").read().replace(b"\r\n", b"\n")).hexdigest() for g in ("ctx_guard.py", "mem_guard.py")}}}, open(_rel, "w"))
t("upgrade で固定版を直す", run(*P, "upgrade").returncode == 0 and "AROS" in open(os.path.join(d, ".aros", "aros.py"), encoding="utf-8").read()[:50])
# 監査 A10：教訓の注入
i = run(*P, "lesson", "scope", "観測", "原因", "上位目的への寄与を示す", "要求ID 必須").stdout.strip()
L = json.load(open(os.path.join(d, "knowledge", "LESSONS.json"), encoding="utf-8")); L["lessons"][0].update(status="approved", test="exit 1")
json.dump(L, open(os.path.join(d, "knowledge", "LESSONS.json"), "w", encoding="utf-8"), ensure_ascii=False); run(*P, "now")
t("承認済みの教訓を NOW.md に注入（監査 A10）", "上位目的への寄与を示す" in open(os.path.join(d, "management", "NOW.md"), encoding="utf-8").read())
t("承認済みの教訓の試験の不合格を検出", "LESSON-001" in run(*P, "check").stdout)
# 監査 A12：引数不足
t("引数不足は拒否（例外で落ちない）", all(run(*P, *q).returncode == 2 for q in (["fail", b], ["handoff", "x"], ["add", "G0"])) and run("-p").returncode == 2)
# 監査 A14：報告に要求の状態
t("報告に要求ごとの状態", "要求ごとの状態" in run(*P, "report").stdout)
finish()
