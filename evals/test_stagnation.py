"""研究の停滞の仕組みの試験（決定の記録 20261226_stagnation_engine.md）：各しきい値の直前は通り到達で止める，無効は数えない，名前の付け替え・指標の付け替え・
同じ知見の書き直しで逃げられない，別の要求は止まらない，形の足りない見直しを拒否する，材料に解釈が混ざらない，古い state.db でも動く．
関数を直接呼び，別の処理の起動は入口の確認の数回だけにする．"""
import os, sys, json, math, subprocess, tempfile, sqlite3, time, importlib.util
PYX = os.environ.get("AROS_PY", sys.executable)
A = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "aros.py"))
base = tempfile.mkdtemp(prefix="aros_stag_")
os.environ.update(AROS_MIN_COMMIT_GB="0", AROS_SHARED=os.path.join(base, "shared"), AROS_TRANSCRIPTS=os.path.join(base, "projects"), AROS_HOME=os.path.join(base, "home"), AROS_CONFIG=os.path.join(base, "config.json"), AROS_NO_AUTOUPGRADE="1", PYTHONUTF8="1")
open(os.environ["AROS_CONFIG"], "w").write("{}")
for k in ("AROS_SESSION", "CLAUDE_CODE_SESSION_ID"): os.environ.pop(k, None)
sp = importlib.util.spec_from_file_location("aros_stag", A); m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m)
ok = []
def t(name, cond, info=""): ok.append(bool(cond)); print(("合格 " if cond else "不合格 ") + name, "" if cond else str(info)[:600], flush=True)
def no(name, f, *w):  # 拒否されること（理由に w の語を全て含む）
    try: r = f(); t(name, False, f"拒否されない：{r}")
    except m.Refuse as e: t(name, all(x in str(e) for x in w), e)
def run(*a, T=None): return subprocess.run([PYX, "-X", "utf8", A, "-p", T or R0, *a], capture_output=True, text=True, encoding="utf-8", errors="replace")

R0 = os.path.join(base, "th"); m.init(R0, "停滞の試験")
json.dump({"requirements": [{"id": k, "text": f"要求 {k} の文", "parent": None, "acceptance": f"{k} の基準", **({"kind": "research"} if k == "RK" else {})} for k in ("RA", "RB", "RK")]}, open(os.path.join(R0, "governance", "REQUIREMENTS.json"), "w", encoding="utf-8"), ensure_ascii=False)
open(os.path.join(R0, "knowledge", "HYPOTHESES.md"), "a", encoding="utf-8").write("\n" + "\n".join(f"- H{i}：仮説の文 {i}" for i in range(1, 30)) + "\n")
CH = "python -c \"import sys; sys.exit(0)\""
def fresh():  # 票と台帳を空にした同じテーマ
    c = m.db(R0); c.execute("pragma synchronous=off")  # 試験だけ：書き込みごとのディスクの同期を待たない
    for q in ("task", "log", "exp", "exp_flag", "replan", "stag_hold", "family"): c.execute(f"delete from {q}")
    for i, (n, p) in enumerate((("甲", "勾配を使って誤差を下げる方法"), ("乙", "乱数で広く探索してから絞る方法"), ("丙", "解析解を導いて直接に求める方法"), ("丁", "問題を双対に変えて下界を求める方法"))):
        m.family_add(c, n, p, "" if i == 0 else f"既存の系統とは使う情報の種類が違う（{n}）")
    return c
def ex(c, fam="甲", hyp="H1", v="支持", met="誤差:小=1.0", learn="なし", cause="", req="RA"): return m.exp_add(c, R0, req, fam, hyp, v, met, learn, cause)
why = lambda c, r="RA": m.stag_state(c, r)["why"]

# 1. 系統の登録
c = fresh()
no("（系統）同じ名を拒否", lambda: m.family_add(c, " 甲 ", "まったく別の原理による方法", "違いを十分に書いた文である"), "登録済み")
no("（系統）名だけ替えた同じ原理を拒否", lambda: m.family_add(c, "戊", "勾配を使って 誤差を下げる方法", "違いを十分に書いた文である"), "原理が登録済み")
no("（系統）2 つ目からは違いが要る", lambda: m.family_add(c, "戊", "まったく別の原理による方法", "違う"), "違いを 10 字以上")
no("（系統）短い原理を拒否", lambda: m.family_add(c, "戊", "勾配", "違いを十分に書いた文である"), "10 字以上")
no("（系統）名に区切りの記号を拒否", lambda: m.family_add(c, "戊：改", "まったく別の原理による方法", "違いを十分に書いた文である"), "含めない")

# 2. 記録の検査
no("（記録）未登録の系統を拒否", lambda: ex(c, fam="無登録"), "未登録")
no("（記録）台帳に無い仮説を拒否", lambda: ex(c, hyp="H99"), "HYPOTHESES.md に無い")
no("（記録）仮説の ID の部分一致を通さない", lambda: (open(os.path.join(R0, "knowledge", "HYPOTHESES.md"), "a", encoding="utf-8").write("- H777：文\n"), ex(c, hyp="H77")), "HYPOTHESES.md に無い")
no("（記録）最初の指標に向きが要る", lambda: ex(c, met="誤差=1"), "初めて使う")
for x in ("誤差:小=nan", "誤差:小=inf", "誤差:小=3.2W", "誤差:小=", "誤差"): no(f"（記録）値が有限の数でない {x} を拒否", lambda x=x: ex(c, met=x), "有限の数")
no("（記録）無効には理由が要る", lambda: ex(c, v="無効", met="なし"), "理由")
no("（記録）知らない判定を拒否", lambda: ex(c, v="成功"), "判定は")
no("（記録）要求の無い記録を拒否", lambda: ex(c, req="RZ"), "REQUIREMENTS.json に無い")
t("（記録）拒否した記録は残らない", c.execute("select count(*) from exp").fetchone()[0] == 0)
ex(c); ex(c, met="誤差=0.9"); ex(c, met="誤差：小＝0.8")  # 全角の記号も同じ指標
t("（記録）2 回目から向きを省ける・全角も同じ指標", [tuple(r) for r in c.execute("select metric,dir,value from exp order by id")] == [("誤差", "小", 1.0), ("誤差", "小", 0.9), ("誤差", "小", 0.8)])
no("（記録）向きの食い違いを拒否", lambda: ex(c, met="誤差:大=2"), "最初の記録")

# 3. しきい値：直前は通り，到達で止める
c = fresh(); ex(c); ex(c, met="誤差=1.5", cause="収束しない")
t("（原因）1 回では止めない", not why(c), why(c))
ex(c, met="誤差=1.4", fam="乙", cause="収束　しない")
t("（原因）系統をまたいだ同じ原因 2 回で止める（空白の違いは同じ）", any("同じ原因" in x for x in why(c)), why(c))
c = fresh(); ex(c); ex(c)
t("（系統）改善も知見も無い失敗 2 回では止めない", not why(c), why(c))
ex(c); t("（系統）連続 3 回で止める", why(c) == ["系統「甲」の失敗が系統の中で連続 3 回"], why(c))
c = fresh(); ex(c); ex(c); ex(c, learn="温度に依存する"); ex(c); ex(c, met="誤差=0.5"); ex(c); ex(c)
t("（系統）新しい知見・改善で連続が 0 に戻る", not why(c), why(c))
c = fresh(); [ex(c, met=f"誤差:小={8 / 2 ** i}", learn="なし", cause=f"残る原因 {i}") for i in range(4)]; t("（系統）改善が続く実験は，残る原因を書いても連続の失敗に数えない（監査 34）", not why(c), why(c))
c = fresh(); [ex(c, met=f"誤差:小={1 / 2 ** i}", cause="残る同じ原因" if i else "") for i in range(4)]; t("（原因）改善した実験に同じ残る原因を書いても失敗に数えない（監査 34-中1）", not why(c), why(c))
c = fresh(); [ex(c, fam=f) for f in "甲甲乙甲"]; t("（系統）他の系統を挟んでも，系統の中の連続として数える（挟んで逃げられない）", why(c) == ["系統「甲」の失敗が系統の中で連続 3 回"], why(c))
c = fresh(); ex(c); ex(c); ex(c); ex(c, met="誤差=0.1", learn="新しい知見"); t("（解除）線に届いた後に改善と知見があっても，見直しまで止めたまま（監査 34-重大1）", why(c) == ["系統「甲」の失敗が系統の中で連続 3 回"], why(c))
c = fresh(); [ex(c, met=f"誤差{chr(65 + i // 2)}:小={0.9 if i % 2 else 1}", learn=f"知見 {i}") for i in range(14)]; t("（改善）指標の名を 2 件ずつ替えても逃げられない（監査 34-中3）", any("改善なし（途中から" in x for x in why(c)), why(c))
c = fresh(); [ex(c, met=f"{'損失' if i % 2 else '誤差'}:小={0.9 ** i}", learn=f"知見 {i}") for i in range(9)]; t("（改善）初めから使う 2 つの指標は，どちらの改善も数える", not why(c), why(c))
c = fresh(); [ex(c, met=f"誤差:小={0.9 ** i}", learn=f"知見 {i}") for i in range(6)]; [ex(c, met=f"新指標:小={0.9 ** i}", learn=f"別 {i}") for i in range(3)]; c.execute("insert into replan(t,req_id,path,sha,last_exp,last_flag) values('2020-01-01T00:00:00','RA','x','x',(select max(id) from exp),0)"); [ex(c, met=f"新指標={0.5 * 0.9 ** i}", learn=f"後 {i}") for i in range(7)]
t("（改善）見直しを経た後は，足した指標の改善を数える", not why(c), why(c))
c = fresh(); ex(c, v="無効", met="誤差:大=1", cause="設定の誤り"); ex(c, met="誤差:小=0.9"); t("（記録）無効な実験は指標の向きを決めない（監査 34-中7）", c.execute("select dir from exp order by id desc").fetchone()[0] == "小")
c = fresh(); [ex(c, met="誤差:小=8", learn=f"知見 {i}", cause=f"別の原因 {i}") for i in range(3)]; t("（系統）改善が無く原因を書いた実験は連続の失敗に数える", why(c) == ["系統「甲」の失敗が系統の中で連続 3 回"], why(c))
c = fresh(); ex(c, learn="温度に依存する"); ex(c, learn="温度に 依存する"); ex(c, learn="温度に依存する"); ex(c, learn="温度に依存する")
t("（系統）同じ知見の書き直しは新しい知見に数えない", any("系統「甲」の失敗が系統の中で連続 3 回" == x for x in why(c)), why(c))
c = fresh(); [ex(c, v="棄却", hyp=f"H{i}") for i in range(1, 5)]
t("（棄却）別々の仮説の初めての棄却は失敗でない", not why(c), why(c))
c = fresh(); [ex(c, v="棄却", hyp="H1") for _ in range(4)]
t("（棄却）同じ仮説の 2 回目からの棄却は失敗に数える", any("連続 3 回" in x for x in why(c)), why(c))
c = fresh(); [ex(c, fam="甲乙丙丁"[i % 4], learn=f"知見その{i}") for i in range(4)]
t("（改善）改善なし 4 回では止めない", not why(c), why(c))
ex(c, learn="知見その5"); t("（改善）5 回で止める（知見があっても）", why(c) == ["有効な実験 5 回で指標の改善なし"], why(c))
c = fresh(); [ex(c, fam="甲乙丙丁"[i % 4], met=f"指標{i}:大=1", learn=f"知見その{i}") for i in range(5)]
t("（改善）指標の付け替えでは逃げられない（最初の値は基準）", any("改善なし" in x for x in why(c)), why(c))
c = fresh(); [ex(c, met=f"誤差:小={1 - 0.004 * i}", learn=f"知見その{i}") for i in range(4)]
t("（改善）0.4 % ずつの改善は累計 1 % で 1 回と数える", m.stag_state(c, "RA")["why"] == [] and c.execute("select count(*) from exp").fetchone()[0] == 4)
[ex(c, met="誤差:小=0.985", learn=f"別の知見{i}") for i in range(4)]
t("（改善）最後に数えた値から 1 % 未満は改善でない", not why(c), why(c)); ex(c, met="誤差=0.984", learn="別の知見 9"); t("（改善）その 5 回目で止める", any("改善なし" in x for x in why(c)), why(c))
c = fresh(); ex(c, met="損失:小=0"); ex(c, met="損失=-0.1"); ex(c, met="損失=-0.2"); ex(c, met="損失=-0.3")
t("（改善）基準 0・負の値でも向きどおりに数える", not why(c), why(c))
c = fresh(); [ex(c, met=f"誤差:小={0.9 ** i}") for i in range(9)]
t("（知見）改善が続いても知見なし 9 回では止めない", not why(c), why(c)); ex(c, met="誤差=0.1")
t("（知見）10 回で止める", why(c) == ["有効な実験 10 回で新しい知見なし"], why(c))
c = fresh(); [ex(c, v="無効", met="なし", cause="電源の中断") for _ in range(8)]
t("（無効）無効は回数にも原因にも数えない", not why(c) and m.stag_state(c, "RA")["n"] == 0, why(c))
c = fresh(); no("（旗）内容が短い旗を拒否", lambda: m.exp_flag(c, R0, "RA", "矛盾", "変"), "10 字以上"); no("（旗）知らない種類を拒否", lambda: m.exp_flag(c, R0, "RA", "疲れ", "内容を十分に書いた文"), "種類は")
m.exp_flag(c, R0, "RA", "矛盾", "理論の上限 3 W を実測 5 W が超えた"); t("（旗）矛盾は即時に止める", any(x.startswith("矛盾") for x in why(c)), why(c))

# 4. 止める所
c = fresh(); a1 = m.add(c, R0, "RA", "P1", "停滞する票", CH); a2 = m.add(c, R0, "RA", "P0", "停滞する票の 2", CH); b1 = m.add(c, R0, "RB", "P2", "別の要求の票", CH)
m.start(c, a1, "s1"); ex(c); ex(c); ex(c)
t("（停止）ready は該当の要求の票だけを除く", [r["id"] for r in m.ready(c)] == [b1], [r["id"] for r in m.ready(c)])
no("（停止）start を拒否し，手順を示す", lambda: m.start(c, a2, "s1"), "停滞", "brief RA", "replan RA")
r = m.claim(c, "s1"); t("（停止）claim は停滞した着手中の票を返さず別の要求の票を渡す", r and r["id"] == b1, r and dict(r))
p = m.stag_probs(c); t("（停止）要対処に理由・手順・閉じるべき票が出る", len(p) == 1 and "連続 3 回" in p[0] and f"[{a1}]" in p[0], p)
t("（停止）着手中の票の done は通る", m.done(c, R0, a1, "s1"))
t("（停止）停滞の後も記録は受け付ける", ex(c) > 0)
ro = sqlite3.connect(f"file:{os.path.join(R0, 'management', 'state.db')}?mode=ro", uri=True); ro.row_factory = sqlite3.Row
t("（停止）読み取り専用の一覧でも同じ", all(x["req_id"] != "RA" for x in m.ready(ro))); ro.close()

# 5. 研究の要求の票は記録なしに終えられない
c = fresh(); k = m.add(c, R0, "RK", "P1", "研究の票", CH); ex(c, req="RK"); c.execute("update exp set t='2020-01-01T00:00:00'"); m.start(c, k, None)
no("（記録の必須）着手の前の記録では done を通さない", lambda: m.done(c, R0, k), "実験の記録が無い", "exp RK")
no("（記録の必須）fail も通さない", lambda: m.fail(c, k, "だめ"), "実験の記録が無い")
ex(c, req="RK", v="無効", met="なし", cause="装置の中断"); t("（記録の必須）無効でも記録があれば通す", m.done(c, R0, k))
k2 = m.add(c, R0, "RK", "P1", "実験の無い票", CH); c.execute("update log set t='2030-01-01T00:00:00' where event='add' and task=?", (k2,))
no("（記録の必須）所有者の確認を越える --force では通さない（監査 34-重大2）", lambda: m.done(c, R0, k2, None, "所有者交代のため"), "--no-exp")
t("（記録の必須）--no-exp の理由で通し，記録に残す", m.done(c, R0, k2, None, "", "文献の整理だけの票") and c.execute("select detail from log where event='exp-missing'").fetchone()[0] == "文献の整理だけの票")
p1, p2 = m.add(c, R0, "RK", "P1", "並行の票 A", CH), m.add(c, R0, "RK", "P1", "並行の票 B", CH); m.start(c, p1, "sA"); m.start(c, p2, "sB")
no("（記録の必須）着手中の票が複数で決められない記録は，票を示させる", lambda: ex(c, req="RK"), "--task"); m.exp_add(c, R0, "RK", "甲", "H1", "支持", "誤差:小=1", "なし", "", "sA")
no("（記録の必須）別の票の実験では終えられない（監査 34-中4）", lambda: m.done(c, R0, p2, "sB"), "実験の記録が無い"); m.exp_add(c, R0, "RK", "甲", "H1", "支持", "誤差=0.5", "なし", "", None, str(p2)); t("（記録の必須）自分の票の記録があれば，どちらも終えられる", m.done(c, R0, p2, "sB") and m.done(c, R0, p1, "sA"))
k3 = m.add(c, R0, "RA", "P1", "普通の票", CH); t("（記録の必須）kind の無い要求は今までどおり", m.done(c, R0, k3))
rj = os.path.join(R0, "governance", "REQUIREMENTS.json"); s0 = open(rj, encoding="utf-8").read(); h0 = m.target_sha(R0, "requirements")
open(rj, "w", encoding="utf-8").write(s0.replace(', "kind": "research"', "")); r1 = m.reqs(R0)["RK"]; h1 = m.target_sha(R0, "requirements"); open(rj, "w", encoding="utf-8").write(s0.replace("要求 RK の文", "変えた文")); h2 = m.target_sha(R0, "requirements"); open(rj, "w", encoding="utf-8").write(s0)
t("（承認）kind の有無は承認の指紋を変えず，文の変更は変える", "kind" not in r1 and h0 == h1 != h2, (r1, h0, h1, h2))

# 6. 材料：事実だけ
c = fresh(); ex(c, v="棄却", hyp="H7", learn="秘密の解釈", cause="秘密の原因"); ex(c, fam="乙", met="誤差=0.7"); ex(c, v="無効", met="なし", cause="秘密の中断")
open(os.path.join(R0, "management", "HANDOFF.md"), "a", encoding="utf-8").write("\n## 引継ぎ\n- 秘密の経緯\n")
cp = os.path.join(R0, "governance", "CHARTER.md"); ch0 = open(cp, encoding="utf-8").read(); open(cp, "a", encoding="utf-8").write("\n## 現状の仮説\nH7：秘密の境界条件\n### 目的に近い小見出し\n秘密の続き\n## 制約（承認済み）\n重さは 2 kg 以下\n### 制約の経緯\n秘密の事情\n")
bp = m.brief(c, R0, "RA"); open(cp, "w", encoding="utf-8").write(ch0); b = open(bp, encoding="utf-8").read(); facts = b[:b.index("## 検討役への依頼")]
t("（材料）目的・要求・系統の原理・値を含む", all(x in b for x in ("要求 RA の文", "RA の基準", "勾配を使って誤差を下げる方法", "0.7", "無効 1 件", "最上位の目的", "重さは 2 kg 以下", "節 3 つは載せていない")), b)
t("（材料）判定・原因・知見・仮説・経緯を含まない", not any(x in facts for x in ("秘密", "H7", "棄却")), facts)
no("（材料）記録の無い要求は拒否", lambda: m.brief(c, R0, "RB"), "記録が無い")
m.exp_flag(c, R0, "RB", "予算", "見積りが上限 10 万円を超えた"); t("（材料）実験の前の即時の旗だけでも材料を作れる（監査 34-中5）", "上限 10 万円を超えた" in open(m.brief(c, R0, "RB"), encoding="utf-8").read())

# 7. 見直しの文書
c = fresh(); ex(c); ex(c); ex(c)
form = m.replan_new(c, R0, "RA"); no("（見直し）埋めていない書式を拒否", lambda: m.replan(c, R0, "RA", form), "対立仮説が 0", "判別実験の表に有効な行が無い", "階層", "未使用の系統が 0", "解の存在", "検討役の回答", "次の実験")
def answer(req="RA"):  # 材料を作り，その回答を置く
    q = m.brief(c, R0, req); a = os.path.join(os.path.dirname(q), "answer_" + os.path.basename(q)[6:]); open(a, "w", encoding="utf-8").write("独立の検討の回答．" * 30); return a
def fit(s, a): return s.replace("answer_RA.md", os.path.basename(a))
ans = answer()
GOOD = """# 見直し
## 対立仮説
- H1：模型の損失の項が欠けている
- H2：評価の刻みが粗すぎて差が見えない
- H3：制約が解の存在を妨げている
## 判別実験
| 実験 | 棄却する仮説 | 棄却と判定する結果 | 費用 |
|---|---|---|---|
| 刻みを半分にする | H2 | 差が 1 % 未満なら棄却 | 1 |
| 上限の概算 | H1、H3 | 上限が基準を超えれば棄却 | 1 |
## 見直した階層
- 模型：損失の項に渦電流を足して式を立て直す
## 未使用の系統
- 乙：初期値への依存を避けられる
- 丙：上限を直接に確かめられる
## 解の存在の必要条件
入力の上限 5 W から損失を引いた値が基準の 3 W を超えることが必要で，今の事実と矛盾しない．
## 独立の検討役の回答
- `knowledge/REPLANS/answer_RA.md`
## 次の実験
- 上限の概算：最も安く 2 つの仮説を同時に棄却できる
"""
def doc(s, n="doc.md"): p = os.path.join(R0, "knowledge", "REPLANS", n); open(p, "w", encoding="utf-8").write(s); return p
for nm, a_, b_, w in (("対立仮説が 2 つ", "- H3：制約が解の存在を妨げている\n", "", "対立仮説が 2 つ"), ("同じ文の仮説", "制約が解の存在を妨げている", "模型の損失の項が 欠けている", "対立仮説が 2 つ"),
                      ("棄却できない仮説", "H1、H3 |", "H1 |", "棄却できない仮説"), ("費用が 0", "超えれば棄却 | 1 |", "超えれば棄却 | 0 |", "費用が正の数でない"), ("表に無い仮説", "| H2 |", "| H9 |", "対立仮説に無い"),
                      ("階層の理由なし", "：損失の項に渦電流を足して式を立て直す", "", "見直した階層が無い"), ("使用済みの系統", "- 乙：初期値", "- 甲：初期値", "未使用の系統が 1 つ，認められる再評価が 0 つ"), ("未登録の系統", "- 丙：上限", "- 庚：上限", "未使用の系統が 1 つ，認められる再評価が 0 つ"),
                      ("存在条件が短い", "入力の上限 5 W から損失を引いた値が基準の 3 W を超えることが必要で，今の事実と矛盾しない．", "ある", "20 字未満"), ("回答の代わりに材料", "answer_RA.md", os.path.basename(bp), "指定している"),
                      ("テーマの外の回答", "knowledge/REPLANS/answer_RA.md", "../../x.md", "テーマの中に無い"), ("表に無い次の実験", "- 上限の概算：", "- 別の実験：", "次の実験が無い")):
    assert a_ in GOOD, nm
    no(f"（見直し）{nm}を拒否", lambda: m.replan(c, R0, "RA", doc(fit(GOOD.replace(a_, b_), ans))), w)
t("（見直し）拒否の間は止まったまま", "RA" in m.stagnant(c))
g = doc(fit(GOOD, ans)); o = m.replan(c, R0, "RA", g); t("（見直し）合格で停止を解き，効率の順を示す", "RA" not in m.stagnant(c) and o.index("上限の概算 2") < o.index("刻みを半分にする 1") and "注意" not in o, o)
ex(c); ex(c); t("（見直し）解いた後は 0 から数える", not why(c), why(c)); ex(c); t("（見直し）また 3 回で止める", "RA" in m.stagnant(c))
no("（見直し）使った文書の使い回しを拒否", lambda: m.replan(c, R0, "RA", g), "前の見直しで使った")
no("（見直し）前の見直しで使った回答を拒否", lambda: m.replan(c, R0, "RA", doc(fit(GOOD, ans) + "\n追記\n")), "より古い")
stray = os.path.join(R0, "knowledge", "REPLANS", "answer_別件.md"); open(stray, "w", encoding="utf-8").write("別件の回答．" * 60); no("（見直し）材料に対応しない回答を拒否（監査 34-中9）", lambda: m.replan(c, R0, "RA", doc(fit(GOOD, stray))), "対応する材料")
m.exp_flag(c, R0, "RB", "矛盾", "別の要求の矛盾の内容である"); rb = answer("RB"); no("（見直し）別の要求の材料の回答を拒否", lambda: m.replan(c, R0, "RA", doc(fit(GOOD, rb))), "対応する材料")
a2 = answer(); q2 = a2.replace("answer_", "brief_"); open(q2, "a", encoding="utf-8").write("後から足した文\n"); no("（見直し）作った後に書き換えた材料を拒否", lambda: m.replan(c, R0, "RA", doc(fit(GOOD, a2))), "書き換えられた")
a3 = answer(); m.exp_flag(c, R0, "RA", "予算", "検討の後に予算の上限を超えた"); o = m.replan(c, R0, "RA", doc(fit(GOOD, a3) + "\n三\n")); t("（見直し）材料の後に立った旗は解かない（監査 34-重大3）", why(c) == ["予算：検討の後に予算の上限を超えた"] and "止まったまま" in o, (why(c), o))
used4 = fresh(); c = used4; [ex(c, fam=f) for f in "甲乙丙丁甲甲"]; a4 = answer(); RE = "## 使用済みの系統の再評価\n- 甲：評価の刻みを直したので，前の誤差の値は全て取り直しになる\n- 乙：評価の刻みを直したので，前の誤差の値は全て取り直しになる\n"
alt = GOOD.replace("- 乙：初期値への依存を避けられる\n- 丙：上限を直接に確かめられる\n", RE); no("（見直し）模型だけの見直しでは使用済みの系統の再評価を認めない", lambda: m.replan(c, R0, "RA", doc(fit(alt, a4))), "認められる再評価が 0 つ")
m.replan(c, R0, "RA", doc(fit(alt.replace("- 模型：損失", "- 評価指標：損失"), a4))); t("（見直し）全ての系統を使った後も，評価器を直した再評価で再開できる（監査 34-中6）", not why(c), why(c))
c = fresh(); m.exp_flag(c, R0, "RA", "評価器", "評価の指標が目的と逆に動く"); o = m.replan(c, R0, "RA", doc(fit(GOOD, answer()).replace("- 模型：損失", "- 目的：損失").replace("- 上限の概算：", "- 刻みを半分にする：") + "\n二\n"))
t("（見直し）旗も解ける．効率の低い選択と目的の変更に注意を出す", "RA" not in m.stagnant(c) and "注意" in o and "request-approval" in o, o)

# 7b. 監査 39：材料の前後にまたがって線へ届いた停滞は残す．同じ秒の材料を取り違えない．除いた節の子孫を載せない
def across(name, pre, last, word):  # 線の 1 つ手前で材料を作り，その後の 1 件で線へ届かせてから見直す
    global c
    c = fresh(); pre(); a = answer(); z = why(c); last(); w0 = why(c); o = m.replan(c, R0, "RA", doc(fit(GOOD, a) + f"\n{name}\n")); w1 = why(c)
    a = answer(); m.replan(c, R0, "RA", doc(fit(GOOD, a) + f"\n{name} 2\n")); t(f"（監査 39-重大1）{name}：材料の後に届いた停滞は残り，届いた後の材料なら解ける", not z and len(w0) == 1 and word in w0[0] and w1 == w0 and "止まったまま" in o and not why(c), (z, w0, w1, why(c)))
across("系統 3 回", lambda: [ex(c) for _ in range(2)], lambda: ex(c), "系統の中で連続 3 回")
across("同じ原因 2 回", lambda: ex(c, cause="発散した", learn="知見あ"), lambda: ex(c, cause="発散した", learn="知見い", fam="甲"), "同じ原因の失敗 2 回")
across("改善なし 5 回", lambda: [ex(c, learn=f"知見{x}") for x in "あいうえ"], lambda: ex(c, learn="知見お"), "改善なし")
across("知見なし 10 回", lambda: [ex(c, met=f"誤差:小={0.9 ** i}") for i in range(9)], lambda: ex(c, met=f"誤差:小={0.9 ** 9}"), "新しい知見なし")
c = fresh(); ex(c); ex(c); a = answer(); m.replan(c, R0, "RA", doc(fit(GOOD, a) + "\n早\n")); ex(c); t("（監査 39-重大1）陰性対照：見直しの後の 1 件は 1 回目と数える", not why(c), why(c))
c = fresh(); ex(c); ex(c); a1, a2 = answer(), answer(); ex(c); m.replan(c, R0, "RA", doc(fit(GOOD, a1) + "\n重1\n")); m.replan(c, R0, "RA", doc(fit(GOOD, a2) + "\n重2\n")); t("（監査 39-重大1）3 件目を見ていない材料を 2 つ続けて使っても解けない", len(why(c)) == 1, why(c))
dt0 = m.datetime; m.datetime = type("D", (), {"datetime": type("DD", (dt0.datetime,), {"now": classmethod(lambda k, tz=None: dt0.datetime(2026, 12, 27, 5, 0, 0))}), "timedelta": dt0.timedelta, "timezone": dt0.timezone})
try: b1, b2 = m.brief(c, R0, "RA"), m.brief(c, R0, "RA")
finally: m.datetime = dt0
t("（監査 39-中2）同じ秒に作った材料は別のファイルになる", b1 != b2 and os.path.getsize(b1) > 200 and os.path.getsize(b2) > 200, (b1, b2))
cp = os.path.join(R0, "governance", "CHARTER.md"); c0 = open(cp, encoding="utf-8").read()
open(cp, "w", encoding="utf-8").write("# 題\n## 目的\n性能を改善する\n### 現状の仮説\n漏れ甲\n#### 詳細\n漏れ乙\n##### さらに\n漏れ丙\n### 数値の目標\n目標の文\n   ### 原因\n漏れ丁\n## 制約\n制約の文\n```\n# 注記\n```\n枠の後の文\n# 付録の仮説\n漏れ戊\n### 詳細\n漏れ己\n")
z = "\n".join(m._charter_facts(R0)); open(cp, "w", encoding="utf-8").write(c0)
t("（監査 39-中1）除いた節の子孫と，別の最上位の節を載せない．後の節は載せる", "漏れ" not in z and all(x in z for x in ("性能を改善する", "目標の文", "制約の文", "枠の後の文")), z)
for nm, body in (("長い囲みの中の短い囲み", "````text\n```\n````\n"), ("別の記号", "~~~\n```\n~~~\n"), ("説明つきの行は閉じない", "```\n``` text\n```\n"), ("タブの付いた終わり", "~~~\n例\n~~~\t\n"), ("閉じない囲み", "```\n中身\n"), ("1 行の中の囲み", "```a``` の説明\n")):
    open(cp, "w", encoding="utf-8").write("# 題\n## 目的\n目的の文\n## 制約\n" + body + "## 現状の仮説\n漏れ\n## 資源\n後の文\n"); z = "\n".join(m._charter_facts(R0))
    t(f"（監査 40-中2）コード囲みの後の仮説を載せない：{nm}", "漏れ" not in z and "仮説" not in z and "目的の文" in z and "後の文" in z, z)
open(cp, "w", encoding="utf-8").write("# 題\n## 目的\n目的の文\n````\n```\n## 現状の仮説という見本\n````\n### 目標\n数値\n"); z = "\n".join(m._charter_facts(R0)); open(cp, "w", encoding="utf-8").write(c0)
t("（監査 40-中2）囲みの中の見出しの形の行は見出しとして扱わない", "見本" in z and "数値" in z, z)
open(cp, "w", encoding="utf-8").write("# 題\n## 目的\n目的の文\n### 判定\n漏れ甲\n### 得られた知見\n漏れ乙\n#### 詳細\n漏れ丙\n### 判定（12/20）\n漏れ丁\n## 成功条件\n### 判定基準\n基準の文\n### 判定の方法\n方法の文\n"); z = "\n".join(m._charter_facts(R0)); open(cp, "w", encoding="utf-8").write(c0)
t("（監査 41-中3）判定・知見の小見出しは載せず，判定の基準と方法は載せる", "漏れ" not in z and "基準の文" in z and "方法の文" in z, z)
for hd in ("### 判定 ###", "### 判定   ", "### 判定\t#", "### **判定**", "### 判定：甲案", "### 判定 12/20", "### 判定の結果 ##"):
    open(cp, "w", encoding="utf-8").write(f"# 題\n## 目的 ##\n目的の文\n{hd}\n漏れ\n## 成功条件\n### 判定基準 ###\n基準の文\n### 判定の方法  \n方法の文\n"); z = "\n".join(m._charter_facts(R0)); open(cp, "w", encoding="utf-8").write(c0)
    t(f"（監査 42-中2）見出しの書き方が違っても判定を載せない：{hd!r}", "漏れ" not in z and all(x in z for x in ("目的の文", "基準の文", "方法の文")), z)
for hd in ("### **判定**：甲案", "### **判定** 12/20", "### __判定__（甲）", "### `判定` の結果", "### [判定](x.md)：甲", "### [判定][decision]", "### [判定]", "### 判定 基準を満たした", "### 判定：基準を満たした"):
    open(cp, "w", encoding="utf-8").write(f"# 題\n## 目的\n目的の文\n{hd}\n漏れ\n## 成功条件\n### 判定 基準\n基準の文\n### **判定** 方法\n方法の文\n### 判定　の 条件（12/20）\n条件の文\n"); z = "\n".join(m._charter_facts(R0)); open(cp, "w", encoding="utf-8").write(c0)
    t(f"（監査 43-中1・中2）一部分だけ強調した判定を載せず，空白の入った判定の基準・方法は載せる：{hd!r}", "漏れ" not in z and all(x in z for x in ("目的の文", "基準の文", "方法の文", "条件の文")), z)

# 8. 俯瞰・設定・古い DB
c = fresh(); [ex(c, met=f"誤差:小={0.9 ** i}", learn=f"知見その{i}") for i in range(10)]
p = m.stag_probs(c); t("（俯瞰）停滞なしの 10 回で要対処に出すだけで止めない", len(p) == 1 and "俯瞰" in p[0] and not m.stagnant(c), p)
m.CFG["stagnation"] = {"same_family": 2, "no_gain": 0, "min_gain": True, "誤字": 3}; v, bad = m.stag_conf()
t("（設定）正しい値を使い，誤った値は既定に替えて知らせる", v["same_family"] == 2 and v["no_gain"] == 5 and v["min_gain"] == 0.01 and len(bad) == 3 and all(b in m.cfg_warnings() for b in bad), (v, bad))
c = fresh(); ex(c); ex(c); t("（設定）しきい値 2 が効く", "RA" in m.stagnant(c)); m.CFG.pop("stagnation")
t("（監査 42-中1）しきい値を後で緩めても，届いた停止は消えない", "RA" in m.stagnant(c) and "RB" not in m.stagnant(c), why(c))
ex(c, met="誤差:小=0.1", learn="停止の後の新しい知見"); t("（監査 42-中1）緩めた後に改善しても消えない", "RA" in m.stagnant(c), why(c))
c.execute("insert into replan(t,req_id,path,sha,last_exp,last_flag,max_exp) select 't','RA','p','s',min(id),0,max(id) from exp"); t("（監査 42-中1）停止の実験を見ていない見直しでは解けない", "RA" in m.stagnant(c), why(c))
c.execute("insert into replan(t,req_id,path,sha,last_exp,last_flag,max_exp) select 't','RA','q','u',max(id),0,max(id) from exp"); t("（監査 42-中1）停止の実験を材料に含む見直しで解ける", not m.stagnant(c), why(c))
od = os.path.join(base, "old.db"); q = sqlite3.connect(od, isolation_level=None); q.row_factory = sqlite3.Row
q.execute("create table task(id integer primary key, req_id text, title text, priority text, status text, depends text default '[]', until text, updated text)"); q.execute("insert into task(req_id,title,priority,status) values('RA','x','P1','ready')")
t("（古い DB）表が無くても票を渡す", len(m.ready(q)) == 1 and m.stagnant(q) == {}); q.close()

# 9. 命令の入口（別の処理で）
c = fresh(); a1 = m.add(c, R0, "RA", "P1", "入口の票", CH); c.close()
r = [run("exp", "RA", "甲", "H1", "支持", "誤差:小=1", "なし") for _ in range(3)]
t("（入口）3 回目で停滞の理由を表示", r[1].returncode == 0 and "停滞" not in r[1].stdout and r[2].returncode == 0 and "停滞" in r[2].stdout, [x.stdout + x.stderr for x in r])
r = run("next"); t("（入口）next は票なしと理由を分けて出す", r.stdout.strip() == "票なし" and "replan RA" in r.stderr, r.stdout + r.stderr)
t("（入口）NOW に手順が出る", "brief RA" in open(os.path.join(R0, "management", "NOW.md"), encoding="utf-8").read())
r = run("exp", "RA", "甲"); t("（入口）引数の不足は終了コード 2", r.returncode == 2 and "引数が足りない" in r.stderr, r.stderr)
r = run("brief", "RA"); t("（入口）brief が材料と渡し方を示す", r.returncode == 0 and "research-director" in r.stdout and "answer_RA_" in r.stdout, r.stdout + r.stderr)
t("（雛形）検討役の定義が入る", os.path.isfile(os.path.join(R0, ".claude", "agents", "research-director.md")))
print(f"合格 {sum(ok)}/{len(ok)}"); sys.exit(0 if all(ok) else 1)
