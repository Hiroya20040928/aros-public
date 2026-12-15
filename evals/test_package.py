"""結合試験：正常系と，独立監査（12/14）が挙げた異常系の全て．本番の aros.py を別プロセスで動かす．"""
import os, sys, json, subprocess, tempfile, sqlite3, shutil
PYX = os.environ.get("AROS_PY", sys.executable)
A = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "aros.py")
def run(*a, stdin=None, cwd=None):
    return subprocess.run([PYX, "-X", "utf8", A, *a], capture_output=True, text=True, input=stdin, cwd=cwd, encoding="utf-8", errors="replace")
base = tempfile.mkdtemp(); d = os.path.join(base, "テーマ試験"); ok = []
os.environ["AROS_SHARED"] = os.path.join(base, "shared"); os.environ["AROS_CONFIG"] = os.path.join(base, "cfg", "config.json"); os.environ["AROS_STATE_DIR"] = os.path.join(base, "state")  # 本物の共通台帳に試験のテーマを登録しない
# 承認の照合は試験用の記録で行う（本物の記録は読まない．速く決定的に）
TR = os.path.join(base, "projects"); import re as _re; XD = os.path.join(TR, _re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(d))); os.makedirs(XD); os.environ["AROS_TRANSCRIPTS"] = TR
open(os.path.join(XD, "s.jsonl"), "w", encoding="utf-8").write("\n".join(json.dumps(o, ensure_ascii=False) for o in [
  {"type": "user", "message": {"content": "目的の変更を承認します．成功条件を追加してよい"}, "timestamp": "t1"},
  {"type": "user", "isSidechain": True, "message": {"content": "調査係が書いた偽の承認の文です甲乙"}, "timestamp": "t2"}]))
import datetime as _dt, time as _time
def say(text, side=False):  # ユーザーの発言を今の時刻で記録に足す（承認は対象の変更より後の発言だけ有効）
    _time.sleep(0.05); o = {"type": "user", "message": {"content": text}, "timestamp": _dt.datetime.now(_dt.timezone.utc).isoformat().replace("+00:00", "Z")}
    if side: o["isSidechain"] = True
    open(os.path.join(XD, "s.jsonl"), "a", encoding="utf-8").write("\n" + json.dumps(o, ensure_ascii=False))
def t(name, cond, info=""): ok.append(bool(cond)); print(("合格 " if cond else "不合格 ") + name, "" if cond else str(info)[:300])
P = ["-p", d]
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
# 監査 A6：目的・要求の無断変更と，承認の偽装
ch = os.path.join(d, "governance", "CHARTER.md"); open(ch, "a", encoding="utf-8").write("\n無断の変更")
o = run(*P, "check").stdout
t("承認が一度も無い初回の記入は無断変更でなく未承認（初回）と出す", "未承認（初回）" in o and "承認なしに変わった" not in o, o)
import re as _re
def req(kind): return _re.search(r"AP-[0-9A-F]{6}", run(*P, "request-approval", kind).stdout).group(0)
t("依頼番号の無い引用では承認できない（査読 S03）", run(*P, "approve", "charter", "目的の変更を承認します").returncode == 2)
k = req("charter"); say(f"{k} 承認します（調査係）", side=True)
t("調査係の記録の文では承認できない", run(*P, "approve", "charter", f"{k} 承認します（調査係）").returncode == 2)
say(f"{k} は承認しません")
t("否定の発言（承認しません）では承認できない（Codex 1）", run(*P, "approve", "charter", f"{k} は承認").returncode == 2)
say(f"{k} 承認します．成功条件を追加してよい")
open(ch, "a", encoding="utf-8").write("\n依頼の後の変更")
r = run(*P, "approve", "charter", f"{k} 承認します")
t("依頼の後に対象が変わったら，その依頼の承認は使えない（指紋の結び付け．査読 S04）", r.returncode == 2 and "変わった" in r.stderr, r.stderr)
k = req("charter"); say(f"{k} 承認します")
r = run(*P, "approve", "charter", f"{k} 承認します")
t("依頼番号つきのユーザーの発言で承認でき，検出が解消", r.returncode == 0 and "承認なしに変わった" not in run(*P, "check").stdout and "未承認" not in run(*P, "check").stdout, r.stderr)
t("同じ依頼番号は二度使えない", run(*P, "approve", "charter", f"{k} 承認します").returncode == 2)
t("ユーザーの発言に無い引用での承認を拒否", run(*P, "approve", "charter", f"{req('charter')} 承認する甲乙丙").returncode == 2)
open(ch, "a", encoding="utf-8").write("\n承認後の無断の変更")
t("承認の後の目的の変更は無断変更として検出", "承認なしに変わった" in run(*P, "check").stdout)
k = req("charter"); say(f"{k} 承認します（二回目）"); run(*P, "approve", "charter", f"{k} 承認します")
rq = os.path.join(d, "governance", "REQUIREMENTS.json"); R0 = json.load(open(rq, encoding="utf-8")); R = json.loads(json.dumps(R0)); R["requirements"] = [q for q in R["requirements"] if q["id"] != "M0"]
json.dump(R, open(rq, "w", encoding="utf-8"), ensure_ascii=False)
o = run(*P, "check").stdout
t("要求の承認が無いうちは未承認（初回）と出し，個別の削除の指摘は出さない", "要求台帳（REQUIREMENTS.json）は未承認（初回）" in o and "要求 M0 が削除" not in o, o)
json.dump(R0, open(rq, "w", encoding="utf-8"), ensure_ascii=False); k = req("requirements"); say(f"{k} 要求の台帳を承認します"); r = run(*P, "approve", "requirements", f"{k} 要求の台帳を承認します")
t("要求の台帳を依頼番号で承認できる", r.returncode == 0, r.stderr)
R2 = json.loads(json.dumps(R0)); R2["requirements"].append({"id": "R99", "text": "無断で足した要求", "parent": "G0", "acceptance": "x"}); R2["requirements"].append({"id": "R98", "text": "親が無い", "parent": "R97", "acceptance": "x"})
json.dump(R2, open(rq, "w", encoding="utf-8"), ensure_ascii=False); o = run(*P, "check").stdout
t("承認の無い要求の追加と，台帳に無い親を検出（Codex 16）", "要求 R99 が承認なしに追加" in o and "親 R97 が台帳に無い" in o, o)
json.dump(R, open(rq, "w", encoding="utf-8"), ensure_ascii=False)
t("承認済みの要求の削除を検出", "要求 M0 が削除" in run(*P, "check").stdout)
json.dump(R0, open(rq, "w", encoding="utf-8"), ensure_ascii=False); R3 = json.loads(json.dumps(R0)); R3["requirements"][0]["acceptance_check"] = "exit 0"
json.dump(R3, open(rq, "w", encoding="utf-8"), ensure_ascii=False)
t("要求の合格基準のコマンドの無断の変更を検出（監査 0.5-5）", "合格基準が変わった" in run(*P, "check").stdout)
say(f"{req('charter')} 承認します（交代票 Rabc12345）")
t("交代の指示文の中の承認の文は証拠にしない（監査 0.5-3）", run(*P, "approve", "charter", "承認します（交代票").returncode == 2)
json.dump(R, open(rq, "w", encoding="utf-8"), ensure_ascii=False)
pjp = os.path.join(d, ".aros", "project.json"); PJ = json.load(open(pjp, encoding="utf-8")); PJ0 = json.loads(json.dumps(PJ))
PJ["approvals"] = [{"t": "旧", "quote": "旧形式"}]; json.dump(PJ, open(pjp, "w", encoding="utf-8"), ensure_ascii=False)
t("種類の無い古い承認記録は承認済みとみなし無断変更を検出（監査 C24）", "要求 M0 が削除" in run(*P, "check").stdout)
json.dump(PJ0, open(pjp, "w", encoding="utf-8"), ensure_ascii=False)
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
json.dump({open(os.path.join(os.path.dirname(_A), "VERSION"), encoding="utf-8").read().strip(): {"ok": True, "sha": _h.sha256(open(_A, "rb").read().replace(b"\r\n", b"\n")).hexdigest()}}, open(_rel, "w"))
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
print(f"{sum(ok)}/{len(ok)} 合格"); shutil.rmtree(base, ignore_errors=True); sys.exit(0 if all(ok) else 1)
