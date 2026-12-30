"""env/review_types.py と review_codex.py の依頼文の回帰試験（票 11）：
採用の判定（部分・一部採用を含み，保留・不採用・問題なしを含まない），性質の分類，件数 10 未満の 0 は削らない，
決着（採用＋却下）10 件以上で採用 0 の性質の型だけを drop に出す（保留は未決），最新の集計の drop が依頼文に入り，集計が無ければ依頼文は変わらない，依頼文の format が壊れない．"""
import json, os, subprocess, sys, tempfile
os.environ.setdefault("AROS_REVIEW_MIN_GB", "0")  # 試験は偽の Codex を使うので，PC の逼迫で結果を変えない
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "env"))
import review_types as RT
ok = True


def chk(name, cond):
    global ok
    print(("合格 " if cond else "不合格 ") + name); ok &= bool(cond)


chk("採用・部分採用・一部採用は採用", all(RT.adopted({"decision": d}) for d in ("採用", "採用：根本原因", "部分採用：x", "一部採用：y")))
chk("保留・不採用・問題なしは採用でない", not any(RT.adopted({"decision": d}) for d in ("保留", "不採用（ユーザー）", "問題なし", "保留：次版")))
chk("却下は不採用と問題なしだけ（保留は未決）", RT.rejected({"decision": "不採用：x"}) and RT.rejected({"decision": "問題なし（錠）"}) and not RT.rejected({"decision": "保留"}))
chk("修正の記録（重大 2・中 4 を…修正）は採用", RT.adopted({"decision": "重大 2・中 4 を commit 6269c4f で修正"}))
chk("性質：〜が読まれないは不具合", RT.nature({"finding": "既存 CLAUDE.md のテーマで NOW.md が読まれない"}) == "具体的な不具合")
chk("性質：途中の『試験が無い』は試験の不足", RT.nature({"finding": "古い形式の approvals の試験が無い"}) == "試験の不足")
chk("性質：文書を含むだけの不具合は文書の型にしない", RT.nature({"finding": "承認の対象となる文書のハッシュが更新で外れる"}) == "具体的な不具合")
chk("性質：〜が不足は提案", RT.nature({"finding": "記憶の検索精度の評価が不足"}) == "機能と評価の不足の提案")
chk("性質：試験で始まるものは試験の不足", RT.nature({"finding": "試験：再実行の歯止め"}) == "試験の不足")
chk("性質：場所つきの誤りは不具合", RT.nature({"finding": "init が既存の CLAUDE.md を上書き"}) == "具体的な不具合")

items = [{"id": f"V042-T{i:02d}", "finding": "最適化していない", "decision": "保留"} for i in range(15)]
r = RT.analyze(items)
chk("保留だけの型は drop に入らない（未決）", r["drop"] == [] and r["by_nature"]["機能と評価の不足の提案"]["rate"] is None)
items = [{"id": f"Y{i}", "finding": "試験が無い", "decision": "不採用"} for i in range(10)]
items += [{"id": f"X{i}", "finding": "例外で落ちる", "decision": "採用"} for i in range(5)]
r = RT.analyze(items)
chk("決着 10 件以上で採用 0 の性質の型は drop", r["drop"] == ["試験の不足"])
r9 = RT.analyze([{"id": f"Y{i}", "finding": "試験が無い", "decision": "不採用"} for i in range(9)])
chk("決着 10 件未満の 0 は drop に入らない", r9["drop"] == [])
chk("総合報告の分類名は drop に出さない", not any(k.startswith("V042") for k in RT.analyze([{"id": f"V042-T{i:02d}", "finding": "x", "decision": "不採用"} for i in range(12)])["drop"]))
chk("件数の合計が一致", r["n"] == 15 and r["adopted"] == 5 and r["rejected"] == 10)

with tempfile.TemporaryDirectory() as t:
    chk("集計が無ければ drop は空", RT.latest_drop(t) == [])
    os.makedirs(os.path.join(t, "knowledge", "baseline"))
    for name, d in (("review_types_20261201.json", ["古い型"]), ("review_types_20261216.json", ["新しい型"])):
        json.dump({"drop": d}, open(os.path.join(t, "knowledge", "baseline", name), "w", encoding="utf-8"))
    chk("最新の集計の drop を読む", RT.latest_drop(t) == ["新しい型"])
    open(os.path.join(t, "knowledge", "baseline", "review_types_20261217.json"), "w").write("{壊れた")
    chk("壊れた集計は空として扱う", RT.latest_drop(t) == [])

import review_codex as RC
p = RC.PROMPT.format(focus="F", drop=RC.drop_note())
chk("依頼文の format が壊れず観点と終端の印を保つ", "観点：F" in p and "REVIEW-END" in p)
chk("筋書きの要求は drop の有無に関わらず依頼文にある", "壊れる筋書き" in RC.PROMPT)
import review_types as _rt; _orig = _rt.latest_drop
_rt.latest_drop = lambda home=None: ["試験の不足"]
chk("drop があれば依頼文に入る", "試験の不足" in RC.PROMPT.format(focus="F", drop=RC.drop_note()))
_rt.latest_drop = _orig
reg = json.load(open(os.path.join(ROOT, "management", "REVIEW_REGISTER.json"), encoding="utf-8"))["reviews"]
v05b = [x for x in reg if x["id"] == "V05b"]
chk("実台帳の揺れ（V05b の修正の記録）を採用に数える", (not v05b) or RT.adopted(v05b[0]))
chk("実台帳の保留は未決に数える", all(not RT.adopted(x) and not RT.rejected(x) for x in reg if x["decision"].startswith("保留")))
chk("実在の台帳の集計ができる", subprocess.run([sys.executable, "-X", "utf8", os.path.join(ROOT, "env", "review_types.py"), "--out",
                                               os.path.join(tempfile.gettempdir(), "rt_test.json")], capture_output=True).returncode == 0)
sys.exit(0 if ok else 1)
