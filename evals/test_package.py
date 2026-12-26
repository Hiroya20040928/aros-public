"""結合試験 1/3（作業票）：正常系と，独立監査（12/14）が挙げた異常系．本番の aros.py を別プロセスで動かす．
12/26 に 1 本を 3 本へ分けた（CPU が埋まった PC で 1 本の直列が 900 秒を超えた）．続きは test_package_approval.py と test_package_life.py"""
from package_base import *
r = run("init", d, "--title", "試験テーマ"); t("init", r.returncode == 0 and os.path.isfile(os.path.join(d, ".aros", "aros.py")), r.stderr)
t("init の直後は CHARTER が雛形のままと指摘", "雛形のまま" in run(*P, "check").stdout)
# 監査 A8：既存のフォルダを壊さない
e = os.path.join(base, "既存"); os.makedirs(os.path.join(e, "governance")); open(os.path.join(e, "CLAUDE.md"), "w", encoding="utf-8").write("既存の規則")
open(os.path.join(e, "governance", "CHARTER.md"), "w", encoding="utf-8").write("既存の目的")
r = run("init", e, "--title", "既存")
t("init は既存の CLAUDE.md・CHARTER を上書きしない", open(os.path.join(e, "CLAUDE.md"), encoding="utf-8").read() == "既存の規則" and open(os.path.join(e, "governance", "CHARTER.md"), encoding="utf-8").read() == "既存の目的" and os.path.exists(os.path.join(e, "CLAUDE.md.aros_template")), r.stdout + r.stderr)
t("二重の init は拒否", run("init", d).returncode == 2)
# 登録の検査
t("要求ID の無い票を拒否", run(*P, "add", "X9", "P1", "無関係", "exit 1").returncode == 2)
t("自明な完了判定（exit 0）を拒否", run(*P, "add", "G0", "P1", "自己承認", "exit 0").returncode == 2)
t("不在の依存を拒否（監査 A4）", run(*P, "add", "G0", "P1", "孤児", "exit 1", "999").returncode == 2)
t("非数値の依存を拒否", run(*P, "add", "G0", "P1", "孤児", "exit 1", "abc").returncode == 2)
ok_cmd = '"' + sys.executable + '" -c "import sys;sys.exit(0)"'  # PATH の python でなく試験の Python（Codex 13）
a = run(*P, "add", "G0", "P3", "低い票", ok_cmd).stdout.strip()
b = run(*P, "add", "G0", "P0", "高い票（必ず失敗）", "exit 1").stdout.strip()
c = run(*P, "add", "M0", "P0", "依存の票", ok_cmd, a).stdout.strip()
x = run(*P, "add", "M0", "P2", "停滞に依存", ok_cmd, b).stdout.strip()
t("優先順（P0 が先，依存未了は出ない）", json.loads(run(*P, "next").stdout)["id"] == int(b))
r = run(*P, "done", c); t("依存が未完了の票は done にできない（Codex 6）", r.returncode == 2 and "依存" in r.stderr, r.stderr)
# 監査 A2：cp932 の出力でも落ちず，状態が更新される
w = run(*P, "add", "M0", "P4", "日本語のエラー", ("dir " if os.name == "nt" else "ls ") + '"' + os.path.join(base, "nonexistent_zz_aros") + '"').stdout.strip()  # Windows では cp932 の出力になる
r = run(*P, "done", w); st = run(*P, "status").stdout
t("完了判定の出力が cp932 でも落ちず失敗を記録（監査 A2）", r.returncode == 1 and f"({w}, 'P4', 'ready', 'M0', '日本語のエラー', 1" in st, r.stderr + st)
t("完了判定が不合格なら完了にしない", run(*P, "done", b).returncode == 1)
run(*P, "done", b); st = run(*P, "status").stdout
t("2 回の失敗で停滞", f"({b}, 'P0', 'stalled'" in st, st)
# 監査 A3：状態機械
t("停滞の票に fail は拒否", run(*P, "fail", b, "再度").returncode == 2)
t("不在の票の done は拒否", run(*P, "done", "999").returncode == 2)
t("依存の解決", run(*P, "done", a).returncode == 0 and json.loads(run(*P, "next").stdout)["id"] == int(c))
t("完了の票に fail は拒否（台帳を壊さない）", run(*P, "fail", a, "x").returncode == 2)
t("完了の票の start は拒否", run(*P, "start", a).returncode == 2)
# 監査 A4：阻まれた票の報告
t("停滞に依存する票を check が報告", f"票 {x} は依存" in run(*P, "check").stdout)
now_md = open(os.path.join(d, "management", "NOW.md"), encoding="utf-8").read()
t("NOW.md に停滞と阻まれた票", "停滞中の票" in now_md and "阻まれた票" in now_md, now_md[:400])
t("unstall は理由が必須", run(*P, "unstall", b, " ").returncode == 2)
t("unstall で再開（試行回数を戻す）", run(*P, "unstall", b, "判定を見直した").returncode == 0 and f"({b}, 'P0', 'ready', 'G0', '高い票（必ず失敗）', 0" in run(*P, "status").stdout)
# 監査 A5：票の単位で数え，二重計上しない
t("停滞 1 件では見直しを求めない", "未解決の停滞" not in run(*P, "check").stdout)
# 監査 A11：原子的に取る
r1 = json.loads(run(*P, "next", "--claim", "スレッドA").stdout); r2 = json.loads(run(*P, "next", "--claim", "スレッドB").stdout)
t("2 つのスレッドが同じ票を取らない", r1["id"] != r2["id"] and r1["owner"] == "スレッドA", (r1, r2))
t("同じ所有者は自分の doing を受け取る", json.loads(run(*P, "next", "--claim", "スレッドA").stdout)["id"] == r1["id"])
# 0.5.0：査読 v0.4.2 の票の制御
def runs(sid, *a): return subprocess.run([PYX, "-X", "utf8", A, *a], capture_output=True, text=True, encoding="utf-8", errors="replace", env=dict(os.environ, AROS_SESSION=sid))
t("他の会話の票は完了・失敗にできない（所有者の照合．査読 I02）", runs("スレッドB", *P, "fail", str(r1["id"]), "横取り").returncode == 2 and runs("スレッドA", *P, "fail", str(r1["id"]), "自分の票").returncode == 0)
p4 = run(*P, "add", "G0", "P4", "低い着手中", "exit 1").stdout.strip(); runs("s9", *P, "start", p4); p0 = run(*P, "add", "G0", "P0", "新しい致命", "exit 1").stdout.strip()
t("新しい P0 は着手中の P4 より先に出る（査読 P04）", json.loads(run(*P, "next").stdout)["priority"] == "P0")
t("start は ready だけ・二重の start は拒否（査読 I01）", runs("s9", *P, "start", p4).returncode == 2)
crit = os.path.join(d, "crit_check.py"); open(crit, "w").write("import sys;sys.exit(0)")
cq = run(*P, "add", "G0", "P1", "基準つき", f'"{sys.executable}" crit_check.py').stdout.strip()
open(crit, "a").write("\n# 基準を緩めた")
r = run(*P, "done", cq)
t("登録の後に評価基準のファイルを変えたら done を拒否（査読 Q07・S02）", r.returncode == 2 and "評価基準" in r.stderr, r.stderr)
t("強制の無い完了は監査の記録に出ない（監査 0.5-2）", "### 基準の変更・強制の記録（査読 Q07．監査で確かめる）\n- なし" in run(*P, "report").stdout)
t("criteria-reset で理由を記録すれば判定でき，報告に記録が出る", run(*P, "criteria-reset", cq, "試験の誤りを直した").returncode == 0 and run(*P, "done", cq).returncode == 0 and "試験の誤りを直した" in run(*P, "report").stdout)
src = os.path.join(d, "calc.py"); open(src, "w").write("x=1")
wq = run(*P, "add", "G0", "P1", "監視つき", ok_cmd, "", "--watch", "calc.py").stdout.strip(); run(*P, "done", wq)
open(src, "w").write("x=2")
t("合格の後に監視するファイルが変われば stale に戻り，check が出す（査読 Q05）", f"({wq}, 'P1', 'stale'" in run(*P, "status").stdout and "stale" in run(*P, "check").stdout)
t("stale の票は done で判定し直せる", run(*P, "done", wq).returncode == 0 and f"({wq}, 'P1', 'done'" in run(*P, "status").stdout)
uq = run(*P, "add", "G0", "P2", "何度も", "exit 1").stdout.strip()
for _ in range(3):
    run(*P, "done", uq); run(*P, "done", uq); run(*P, "unstall", uq, "手を変えた")
t("同じ票の再開は累積 2 回まで（査読 I03）", "既に 2 回" in run(*P, "unstall", uq, "また").stderr)
# 監査 A1：telemetry の重複行
proj = os.path.expanduser("~/.claude/projects"); key = None
sys.path.insert(0, os.path.dirname(A)); import aros
tmpd = os.path.join(base, "記録"); os.makedirs(tmpd)
fj = os.path.join(tmpd, "s.jsonl")
lines = [{"type": "user", "message": {"content": "依頼"}, "timestamp": "1"}] + \
        [{"type": "assistant", "message": {"id": "m1", "usage": {"input_tokens": 10, "output_tokens": 5}}, "timestamp": "2"}] * 3 + \
        [{"type": "assistant", "message": {"id": "m2", "usage": {"input_tokens": 7, "output_tokens": 1}}, "timestamp": "3"},
         {"type": "user", "message": {"content": [{"type": "tool_result", "content": "x"}]}, "timestamp": "4"}]
open(fj, "w", encoding="utf-8").write("\n".join(json.dumps(l) for l in lines))
u = aros.usage_of(fj)
t("telemetry は同じ応答の重複行を数えない（監査 A1）", (u["turns"], u["input"], u["output"], u["prompts"]) == (2, 17, 6, 1), u)
finish()
