"""結合試験 2/3（目的・要求の承認と無断変更の検出）．本番の aros.py を別プロセスで動かす．"""
from package_base import *
r = run("init", d, "--title", "試験テーマ"); t("（準備）init", r.returncode == 0, r.stderr)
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
finish()
