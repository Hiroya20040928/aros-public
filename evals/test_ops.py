"""運用の試験（運用要求 1〜20 の 20：複数の独立環境で，隔離・停止・資源競合・交代・継承・指示の取り込み・還元を確かめる）．
本番の aros.py を別プロセスで動かし，共通の台帳・記録・本体の場所は全て一時フォルダに差し替える（本物には触れない）．"""
import os, sys, json, subprocess, tempfile, hashlib, re
os.environ.pop("CLAUDE_CODE_SESSION_ID", None)  # 会話の中から走らせても擬似の会話の名乗りだけで試す（監査 merge20261223-5）
PYX = os.environ.get("AROS_PY", sys.executable)
A = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "aros.py")
base = tempfile.mkdtemp(prefix="aros_ops_")
os.environ.update(AROS_MIN_COMMIT_GB="0", AROS_SHARED=os.path.join(base, "shared"), AROS_TRANSCRIPTS=os.path.join(base, "projects"), AROS_HOME=os.path.join(base, "home"), AROS_CONFIG=os.path.join(base, "cfg", "config.json"), AROS_STATE_DIR=os.path.join(base, "state"))  # 本物の ~/.aros に触れない
ok = []
def run(*a, cwd=None):
    return subprocess.run([PYX, "-X", "utf8", A, *a], capture_output=True, text=True, cwd=cwd, encoding="utf-8", errors="replace")
def t(name, cond, info=""): ok.append(bool(cond)); print(("合格 " if cond else "不合格 ") + name, "" if cond else str(info)[:300])
TA, TB = os.path.join(base, "研究A"), os.path.join(base, "研究B")
ra, rb = run("init", TA, "--title", "研究A"), run("init", TB, "--title", "研究B")
t("2 つのテーマを作れる（要求 1）", ra.returncode == 0 and rb.returncode == 0, ra.stderr + rb.stderr)
pa = json.load(open(os.path.join(TA, ".aros", "project.json"), encoding="utf-8")); pb = json.load(open(os.path.join(TB, ".aros", "project.json"), encoding="utf-8"))
t("恒久 ID が別々に付く（要求 10）", pa["theme_id"] != pb["theme_id"] and pa["theme_id"].startswith("T"))
t("内部エージェントの定義が入る（要求 6〜8）", all(os.path.isfile(os.path.join(TA, ".claude", "agents", f + ".md")) for f in ("researcher", "implementer", "verifier")))
L = run("list").stdout
t("全テーマの一覧に両方が出る（要求 11）", pa["theme_id"] in L and pb["theme_id"] in L, L)
x = run("-p", TA, "add", "G0", "P1", "A の票", "exit 1").stdout.strip()
t("票は他のテーマに漏れない（要求 13）", "A の票" not in run("-p", TB, "status").stdout and "A の票" in run("-p", TA, "status").stdout)
t("状態の DB は別々（要求 5・13）", os.path.isfile(os.path.join(TA, "management", "state.db")) and os.path.isfile(os.path.join(TB, "management", "state.db")))
run("-p", TA, "pause", "ユーザーの指示で停止")
r = run("-p", TA, "next", "--claim", "s1")
t("停止中は票を渡さない（要求 16・17）", r.returncode == 2 and "停止中" in r.stderr, r.stdout + r.stderr)
now_a = open(os.path.join(TA, "management", "NOW.md"), encoding="utf-8").read()
t("停止中が NOW.md の冒頭に出る", "## 停止中" in now_a)
t("停止は他のテーマに及ばない", run("-p", TB, "next", "--claim", "s2").returncode == 0)
run("-p", TA, "resume")
t("再開で票を取れる", "A の票" in run("-p", TA, "next", "--claim", "s1").stdout)
run("-p", TA, "directive", "古い指示")
run("-p", TA, "directive", "新しい指示：図は全て日本語")
ud = open(os.path.join(TA, "governance", "USER_DIRECTIVES.md"), encoding="utf-8").read().split("\n")
t("指示は新しいものが先頭に記録される（要求 12）", "新しい指示" in ud[1] and "古い指示" in ud[2], ud[:3])
t("新しい指示は全文が CLAUDE.md から読み込まれる（切り捨てない．査読 K07）", "新しい指示" in open(os.path.join(TA, "governance", "USER_DIRECTIVES.md"), encoding="utf-8").read() and "@governance/USER_DIRECTIVES.md" in open(os.path.join(TA, "CLAUDE.md"), encoding="utf-8").read())
k1 = run("lease", "agents", "2").stdout.strip(); k2 = run("lease", "agents", "2", cwd=TB).stdout.strip()
r3 = run("lease", "agents", "2")
t("資源の上限を超える貸出を拒否（要求 14）", k1 and k2 and r3.returncode == 2 and "上限" in r3.stderr, (k1, k2, r3.stderr))
run("release", "agents", k1)
t("返却の後は借りられる", run("lease", "agents", "2").returncode == 0)
t("期限切れの貸出は数えない", run("lease", "gpu", "1", "--ttl", "0").returncode == 0 and run("lease", "gpu", "1").returncode == 0)
src = os.path.join(base, "過去の資産"); os.makedirs(os.path.join(src, "sub")); open(os.path.join(src, "a.txt"), "w", encoding="utf-8").write("過去の結果")
open(os.path.join(src, "sub", "b.csv"), "w").write("1,2\n")
h0 = hashlib.sha256(open(os.path.join(src, "a.txt"), "rb").read()).hexdigest()
r = run("-p", TA, "migrate", src)
import glob as _g; man = (_g.glob(os.path.join(TA, "archive", "sources", "過去の資産_*_MANIFEST.json")) or ["無し"])[0]
m = json.load(open(man, encoding="utf-8")) if os.path.exists(man) else {}
t("過去の資産の目録を作る（要求 3・19）", m.get("count") == 2 and any(f["path"] == "sub/b.csv" for f in m.get("files", [])), r.stdout + r.stderr)
t("元の資産は変えない", hashlib.sha256(open(os.path.join(src, "a.txt"), "rb").read()).hexdigest() == h0 and sorted(os.listdir(src)) == ["a.txt", "sub"])
t("SOURCES.md に目録が載る", "過去の資産" in open(os.path.join(TA, "knowledge", "SOURCES.md"), encoding="utf-8").read())
t("テーマの中を元にした目録は拒否", run("-p", TA, "migrate", TA).returncode == 2)
sk = os.path.join(TA, ".claude", "skills", "csv-check"); os.makedirs(os.path.join(sk, "tests"))
open(os.path.join(sk, "SKILL.md"), "w", encoding="utf-8").write("---\nname: csv-check\ndescription: 試験用\n---\n本文")
open(os.path.join(sk, "tests", "test_x.py"), "w").write("import sys; sys.exit(1)")
t("試験が不合格の技能は還元しない（要求 15）", run("-p", TA, "promote", sk).returncode == 2)
open(os.path.join(sk, "tests", "test_x.py"), "w").write("print('ok')")
r = run("-p", TA, "promote", sk)
pv = os.path.join(base, "home", "library", "PROVENANCE.json")
t("試験が合格の技能は共通ライブラリへ還元し出所を残す", r.returncode == 0 and json.load(open(pv, encoding="utf-8"))["csv-check"]["from_theme"] == pa["theme_id"], r.stdout + r.stderr)
xd = os.path.join(base, "projects", re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(TB))); os.makedirs(xd)
sys.path.insert(0, os.path.join(os.path.dirname(A), "env")); import ctx_guard as G  # 大きさは門の既定の目安・上限から決める
open(os.path.join(xd, "s9.jsonl"), "w", encoding="utf-8").write(json.dumps({"type": "assistant", "message": {"id": "m1", "usage": {"input_tokens": 10, "cache_read_input_tokens": G.limits({})[0] + 20000, "cache_creation_input_tokens": 0}}}) + "\n")
run("-p", TB, "now")
t("文脈が大きいとセッションの交代を勧める（要求 8・9）", "セッションの交代" in open(os.path.join(TB, "management", "NOW.md"), encoding="utf-8").read())
t("小さいテーマには交代を勧めない", "セッションの交代を推奨" not in open(os.path.join(TA, "management", "NOW.md"), encoding="utf-8").read())
run("-p", TB, "handoff", "票 1 を完了", "なし", "票 2 に着手", "交代のため")
t("引継ぎが NOW.md に載り，新しいスレッドが再開できる（要求 9）", "票 2 に着手" in open(os.path.join(TB, "management", "NOW.md"), encoding="utf-8").read())
t("テーマの CLAUDE.md が NOW.md を読み込む", "@management/NOW.md" in open(os.path.join(TB, "CLAUDE.md"), encoding="utf-8").read())
# ---- 独立監査（12/14）の指摘の回帰 ----
import shutil
run("-p", TB, "pause", "試験"); r = run("-p", TB, "next")
t("--claim なしの next も停止中は拒否（監査 4）", r.returncode == 2, r.stdout + r.stderr); run("-p", TB, "resume")
t("不正な ttl・上限は拒否（終了コード 2．監査 8）", run("lease", "x", "abc").returncode == 2 and run("lease", "x", "1", "--ttl", "inf").returncode == 2 and run("lease", "x", "0").returncode == 2)
sib = TA + "2"; os.makedirs(sib); open(os.path.join(sib, "c.txt"), "w").write("x")
t("接頭辞だけ一致する別フォルダは目録にできる（監査 5）", run("-p", TA, "migrate", sib).returncode == 0)
sib2 = os.path.join(base, "別", "過去の資産"); os.makedirs(sib2); open(os.path.join(sib2, "d.txt"), "w").write("y")
run("-p", TA, "migrate", sib2)
t("同名の別フォルダの目録で上書きしない（監査 7）", len([f for f in os.listdir(os.path.join(TA, "archive", "sources")) if f.startswith("過去の資産_")]) == 2)
lib_sk = os.path.join(base, "home", "library", "skills", "csv-check")
r = run("-p", TA, "promote", lib_sk)
t("共通ライブラリ自身からの還元は拒否し，元を失わない（監査 2）", r.returncode == 2 and os.path.isfile(os.path.join(lib_sk, "SKILL.md")), r.stderr)
open(os.path.join(sk, "tests", "test_x.py"), "w").write("open('gomi.txt','w').write('x'); print('ok')")
r = run("-p", TA, "promote", sk)
t("再還元で旧版を置き換え，試験の生成物を混ぜない（監査 3）", r.returncode == 0 and not os.path.exists(os.path.join(lib_sk, "gomi.txt")) and not os.path.exists(os.path.join(sk, "gomi.txt")), r.stdout + r.stderr)
TC = os.path.join(base, "研究Aの複製"); shutil.copytree(TA, TC)
r = run("-p", TC, "register")
pc = json.load(open(os.path.join(TC, ".aros", "project.json"), encoding="utf-8"))
L = run("list").stdout
t("複製のフォルダには新しい ID が付き，元の登録は残る（監査 10）", pc["theme_id"] != pa["theme_id"] and pa["theme_id"] in L and pc["theme_id"] in L, r.stdout + L)
open(os.path.join(TB, ".aros", "project.json"), "w").write("{壊れた")
L = run("list")
t("壊れたテーマが 1 つあっても一覧は出る（監査 11）", L.returncode == 0 and pa["theme_id"] in L.stdout and "読めない" in L.stdout, L.stdout + L.stderr)
open(os.path.join(TB, ".aros", "project.json"), "w", encoding="utf-8").write(json.dumps(pb, ensure_ascii=False))
run("-p", TA, "directive", "一行目\n二行目")
t("複数行の指示は 1 項目に収める（監査 21）", "一行目 ／ 二行目" in open(os.path.join(TA, "governance", "USER_DIRECTIVES.md"), encoding="utf-8").read())
t("引数の -p を誤解釈しない（監査 22）", run("-p", TA, "directive", "-p を含む指示").returncode == 0)
os.environ["AROS_MIN_COMMIT_GB"] = "100000"
r = run("lease", "agents", "9")
t("コミットの余裕が足りないと内部エージェントの貸出を拒否（12/14 のメモリ枯渇）", r.returncode == 2 and "コミット" in r.stderr, r.stderr)
os.environ["AROS_MIN_COMMIT_GB"] = "0"
# 汎用版（12/14）：導入先の検出と設定
cfgp = os.environ["AROS_CONFIG"]
t("設定の無い PC で init すると本体の場所を設定に記録する", os.path.isfile(cfgp) and json.load(open(cfgp, encoding="utf-8")).get("home"), cfgp)
r = run("setup", "--chatgpt", "plus"); C = json.load(open(cfgp, encoding="utf-8"))
t("setup が検出結果と推奨を保存し，既存の設定を残す", r.returncode == 0 and C.get("chatgpt") == "plus" and "recommend" in C and C.get("home") and C["detected"].get("python"), r.stdout + r.stderr)
t("推奨の内部エージェント数は 1〜4", 1 <= C["recommend"]["max_parallel_agents"] <= 4, C["recommend"])
t("setup は不正な契約名を拒否", run("setup", "--chatgpt", "gold").returncode == 2)
e = dict(os.environ); e.pop("AROS_SHARED"); e["AROS_CONFIG"] = os.path.join(base, "cfg2.json")
json.dump({"shared": os.path.join(base, "shared_by_cfg")}, open(e["AROS_CONFIG"], "w", encoding="utf-8"))
subprocess.run([PYX, "-X", "utf8", A, "register"], cwd=TA, env=e, capture_output=True)
t("共有台帳の場所は設定ファイルから決まる（環境変数が無いとき）", os.path.isfile(os.path.join(base, "shared_by_cfg", "shared.db")))
e3 = dict(os.environ); e3["AROS_CONFIG"] = os.path.join(base, "broken.json"); open(e3["AROS_CONFIG"], "w").write("{壊れた")
r3 = subprocess.run([PYX, "-X", "utf8", A, "list"], env=e3, capture_output=True, text=True, encoding="utf-8", errors="replace")
t("壊れた設定は黙って既定に切り替えず止める（監査 G3）", r3.returncode == 2 and "読めない" in r3.stderr, r3.stderr)
import importlib.util; sp = importlib.util.spec_from_file_location("arosmod", A); M = importlib.util.module_from_spec(sp); sp.loader.exec_module(M)
f = M.commit_free_gb()
t("メモリの余裕を測れる（Windows・Linux）か，測れない OS では None", (f is None and sys.platform == "darwin") or (f is not None and f > 0), f)
# 0.4.0：ダッシュボード・交代・自動配布・性能監査・文脈の見張り
os.environ["AROS_NO_OPEN"] = "1"
r = run("dashboard"); dp = os.path.join(base, "shared", "dashboard.html")
t("ダッシュボードに全テーマが載る（構想の原文の進捗確認）", r.returncode == 0 and os.path.isfile(dp) and pa["theme_id"] in open(dp, encoding="utf-8").read() and pb["theme_id"] in open(dp, encoding="utf-8").read(), r.stderr)
# 票 10：作成資料の一覧（文書は全件・図や数値は置き場所ごとの件数とフォルダへのリンク・deliverables の置き場所も載る）
os.makedirs(os.path.join(TB, "reports", "fig"), exist_ok=True); os.makedirs(os.path.join(TB, "07_記録 復元"), exist_ok=True)
for i in range(45): open(os.path.join(TB, "reports", f"報告{i:02d}.md"), "w", encoding="utf-8").write("x")
for i in range(5): open(os.path.join(TB, "reports", "fig", f"g{i}.png"), "wb").write(b"x")
open(os.path.join(TB, "07_記録 復元", "設計書.docx"), "wb").write(b"x")
_pjp = M.pj_path(TB) if hasattr(M, "pj_path") else os.path.join(TB, ".aros", "project.json")
_pj = json.load(open(_pjp, encoding="utf-8")); _pj["deliverables"] = ["07_記録 復元"]; json.dump(_pj, open(_pjp, "w", encoding="utf-8"), ensure_ascii=False)
r = run("dashboard"); _h = open(dp, encoding="utf-8").read()
_docs, _aux = M.theme_docs(TB, _pj)
t("資料一覧：文書は 40 件で切らず全件（45 md + deliverables の docx）", len(_docs) == 46 and "報告00.md" in _h and "%E8%A8%AD%E8%A8%88%E6%9B%B8.docx" in _h, (len(_docs), r.stderr))
t("資料一覧：png は 1 行の置き場所（件数 5・フォルダへのリンク）にまとめ，個別には載せない", [(a[0], a[2]) for a in _aux] == [(os.path.join("reports", "fig"), 5)] and "g0.png" not in _h and "<td>5</td>" in _h, _aux)
# 12/16：利用制限で止まった会話の検出（各作業フォルダの最新の会話だけ．解除の時刻は記録の resetsAt．後に発言があれば対象外）
_TR = os.path.join(base, "tr"); os.makedirs(os.path.join(_TR, "e------x"), exist_ok=True); os.environ["AROS_TRANSCRIPTS"] = _TR
_W1, _W2 = os.path.join(base, "磁気"), os.path.join(base, "灯火"); os.makedirs(_W1, exist_ok=True); os.makedirs(_W2, exist_ok=True)
_lim = '{"type":"assistant","message":{"content":[{"type":"text","text":"You\'ve hit your 5-hour limit"}]},"apiError":"usage_limit_reached","apiErrorParams":{"rate_limit_info":{"resetsAt":1797346800,"rateLimitType":"five_hour"}}}\n'
def _mk(sid, cwd, tail, age):
    q = os.path.join(_TR, "e------x", sid + ".jsonl"); open(q, "w", encoding="utf-8").write(json.dumps({"type": "user", "cwd": cwd, "message": {"content": "x"}}, ensure_ascii=False) + "\n" + tail); os.utime(q, (_tm.time() - age,) * 2) if False else None
    import time as __t; os.utime(q, (__t.time() - age, __t.time() - age)); return q
_mk("11111111-1111-1111-1111-111111111111", _W1, _lim, 100)          # 磁気の最新：止まっている → 対象
_mk("22222222-2222-2222-2222-222222222222", _W1, _lim, 900)          # 磁気の古い会話 → 対象外（同じ置き場所の名前でもフォルダで分ける）
_mk("33333333-3333-3333-3333-333333333333", _W2, _lim + '{"type":"user","message":{"content":"続き"}}\n', 50)  # 灯火：制限の後に発言 → 対象外
_lt = M.limit_targets()
t("利用制限：各フォルダの最新で，最後の発言が制限の拒否の会話だけを，解除の時刻つきで拾う", [(x["sid"][:8], x["reset"], x["kind"]) for x in _lt] == [("11111111", 1797346800, "five_hour")], _lt)
# 監査 V19-M5：週の制限は 12 時間より古い記録も拾う（解除が未来か直近のものだけ．とうに解除された放置の会話は再開しない）
import time as __t2
_W3, _W4 = os.path.join(base, "週A"), os.path.join(base, "週B"); os.makedirs(_W3, exist_ok=True); os.makedirs(_W4, exist_ok=True)
_wk = lambda r: _lim.replace("1797346800", str(int(r))).replace("five_hour", "seven_day")
_mk("44444444-4444-4444-4444-444444444444", _W3, _wk(__t2.time() + 86400), 3 * 86400)   # 3 日前に週の制限，解除は明日 → 対象
_mk("55555555-5555-5555-5555-555555555555", _W4, _wk(__t2.time() - 2 * 86400), 3 * 86400)  # 解除は 2 日前 → 対象外
_lt2 = {x["sid"][:8]: x["kind"] for x in M.limit_targets()}
t("利用制限：週の制限は 12 時間より古い記録も拾い，とうに解除された古い会話は拾わない（監査 V19-M5）", _lt2.get("44444444") == "seven_day" and "55555555" not in _lt2, _lt2)
del os.environ["AROS_TRANSCRIPTS"]
TC = os.path.join(base, "研究C"); run("init", TC, "--title", "研究C")
t("引継ぎが古い・無いと交代を拒否", run("-p", TC, "rotate").returncode == 2)
run("-p", TB, "handoff", "済み", "未解決", "次の一手")
import time as _tm
RD = os.path.join(base, "state", "rotations")
def rot_start(env_extra):
    return subprocess.Popen([PYX, "-X", "utf8", A, "-p", TB, "rotate"], env=dict(os.environ, **env_extra), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
def pending_tag(timeout=1800):  # 12/26：CPU 100 % の時に 20 秒では票が現れず，後の試験が None で落ちた
    end = _tm.time() + timeout
    while _tm.time() < end:
        dead = pr.poll() is not None  # 票を見る前に確かめる：発行の直後に終わった場合も票を読んでから判断する
        for f in (os.listdir(RD) if os.path.isdir(RD) else []):  # 票（*.json）だけ読む：錠 _issue.lock は PID の整数で，読むと AttributeError（Codex 監査）
            if not f.endswith(".json"): continue
            try: o = json.load(open(os.path.join(RD, f), encoding="utf-8"))
            except (OSError, ValueError): continue
            if isinstance(o, dict) and o.get("status") == "pending": return f[:-5]
        if dead: raise SystemExit(f"不合格 交代の命令が票を出さずに終わった：{pr.communicate()}")  # 待ち続けず理由を出す（2027-01-01）
        _tm.sleep(0.3)
pr = rot_start({"AROS_SESSION": "old-sess", "AROS_ROTATE_WAIT": "4"}); o, e = pr.communicate(timeout=3600)
t("交代先が受領しなければ交代は未成立で，交代票は失効（査読 A03・B12）", pr.returncode == 2 and "未成立" in e and all(json.load(open(os.path.join(RD, f), encoding="utf-8"))["status"] == "expired" for f in os.listdir(RD) if f.endswith(".json")), e)
_ex = [f[:-5] for f in os.listdir(RD) if f.endswith(".json")][0]; _gn = os.path.join(base, "state", "ctx_guard"); os.makedirs(_gn, exist_ok=True)
_np = os.path.join(_gn, "old-sess.n"); open(_np, "w").write("1"); _xt = json.load(open(os.path.join(RD, _ex + ".json"), encoding="utf-8"))["expired_t"]
os.utime(_np, (_xt + 60, _xt + 60)); _r1 = subprocess.run([PYX, "-X", "utf8", A, "takeover", _ex], env=dict(os.environ, AROS_SESSION="late-sess"), capture_output=True, text=True, encoding="utf-8", errors="replace")
os.utime(_np, (_xt - 1, _xt - 1)); _r2 = subprocess.run([PYX, "-X", "utf8", A, "takeover", _ex], env=dict(os.environ, AROS_SESSION="late-sess"), capture_output=True, text=True, encoding="utf-8", errors="replace")
_rr = json.load(open(os.path.join(RD, _ex + ".json"), encoding="utf-8"))
t("失効した交代票：交代元が失効の後に動いていれば受領を拒み，止まったままなら遅れた受領を認める（12/15 R177455be）", _r1.returncode == 2 and _r2.returncode == 0 and _rr["status"] == "accepted" and _rr.get("late") is True, (_r1.stderr, _r2.stderr))
_now = _tm.time(); json.dump({"tag": "Ridle0001", "from": "idle-sess", "status": "expired", "t": _now - 3000, "expired_t": _now - 2900}, open(os.path.join(RD, "Ridle0001.json"), "w", encoding="utf-8"))
_ip = os.path.join(_gn, "idle-sess.n"); open(_ip, "w").write("1"); os.utime(_ip, (_now - 1200, _now - 1200))
_r3 = subprocess.run([PYX, "-X", "utf8", A, "takeover", "Ridle0001"], env=dict(os.environ, AROS_SESSION="idle-new"), capture_output=True, text=True, encoding="utf-8", errors="replace")
json.dump({"tag": "Ridle0002", "from": "busy-sess", "status": "expired", "t": _now - 3000, "expired_t": _now - 2900}, open(os.path.join(RD, "Ridle0002.json"), "w", encoding="utf-8"))
_bp = os.path.join(_gn, "busy-sess.n"); open(_bp, "w").write("1"); os.utime(_bp, (_tm.time(),) * 2)
_r4 = subprocess.run([PYX, "-X", "utf8", A, "takeover", "Ridle0002"], env=dict(os.environ, AROS_SESSION="busy-new"), capture_output=True, text=True, encoding="utf-8", errors="replace")
t("失効した交代票：交代元が失効の後に動いても，10 分以上止まっていれば受領し，動いていれば拒む（12/15 R0187ef45：交代元が別の交代を試して止まり，手で送った指示文の受領が拒まれた）", _r3.returncode == 0 and _r4.returncode == 2, (_r3.stderr, _r4.stderr))
json.dump({"tag": "Ridle0003", "from": "idle-sess", "status": "expired", "t": _now - 3100, "expired_t": _now - 3000}, open(os.path.join(RD, "Ridle0003.json"), "w", encoding="utf-8"))
_r5 = subprocess.run([PYX, "-X", "utf8", A, "takeover", "Ridle0003"], env=dict(os.environ, AROS_SESSION="idle-new2"), capture_output=True, text=True, encoding="utf-8", errors="replace")
t("失効した交代票：交代元が別の票で既に交代していれば受領を拒む（二重の交代先を作らない．監査 V10-S1）", _r5.returncode == 2 and "既に交代" in _r5.stderr, _r5.stderr)
for _f in ("Ridle0001.json", "Ridle0002.json", "Ridle0003.json"): os.remove(os.path.join(RD, _f))
run("-p", TB, "handoff", "済み", "未解決", "次の一手")  # 過負荷では前の引継ぎから 30 分を超え，本体が交代を正しく拒否する（12/31 の配布前検査）
pr = rot_start({"AROS_SESSION": "old-sess2", "AROS_ROTATE_WAIT": "3600", "AROS_ROTATE_TOTAL": "3600", "AROS_ROTATE_DEADLINE": "3600"}); tag = pending_tag()
sys.path.insert(0, os.path.join(os.path.dirname(A), "env")); import ctx_guard as G
import io, contextlib
def gate(ev, sid, tool, inp, tp=""):
    buf = io.BytesIO()
    class W: buffer = buf
    old = G.sys.stdout; G.sys.stdout = W(); W.flush = lambda *a: None
    try: (G.pre if ev == "PreToolUse" else G.post)({"hook_event_name": ev, "session_id": sid, "tool_name": tool, "tool_input": inp, "cwd": TB, "transcript_path": tp})
    finally: G.sys.stdout = old
    return buf.getvalue().decode("utf-8")
gate("PreToolUse", "long-sess", "Bash", {"command": "echo " + "x" * 3000 + " && python aros.py takeover Rzz"})
t("門の命令の記録：2000 字を超える複合命令でも末尾の aros.py の呼び出しを残す（12/15 受領で会話を特定できなかった）", json.load(open(os.path.join(base, "state", "calls", "long-sess.json"), encoding="utf-8"))["cmd"].endswith("takeover Rzz"))
NT = os.path.join(base, "new.jsonl"); open(NT, "w", encoding="utf-8").write(json.dumps({"type": "user", "message": {"content": f"続き（交代票 {tag}）"}}, ensure_ascii=False) + "\n")
t("門：交代先は受領まで読み取りと takeover 以外を拒否（査読 A05）", '"deny"' in gate("PreToolUse", "new-sess", "Edit", {"file_path": "x"}, NT) and gate("PreToolUse", "new-sess", "Read", {"file_path": "x"}, NT) == "" and gate("PreToolUse", "new-sess", "Bash", {"command": f"python aros.py takeover {tag}"}, NT) == "")
r = subprocess.run([PYX, "-X", "utf8", A, "takeover", tag], env=dict(os.environ, AROS_SESSION="old-sess2", AROS_ROTATE_TOTAL="3600"), capture_output=True, text=True, encoding="utf-8", errors="replace")
t("交代元は自分の交代票を受領できない", r.returncode == 2, r.stderr)
r = subprocess.run([PYX, "-X", "utf8", A, "takeover", tag], env=dict(os.environ, AROS_SESSION="new-sess", AROS_ROTATE_TOTAL="3600"), capture_output=True, text=True, encoding="utf-8", errors="replace")
o, e = pr.communicate(timeout=3600)
t("交代先の takeover で交代が成立し，記録が残る（査読 A03）", r.returncode == 0 and pr.returncode == 0 and "成立" in o and any("成立" in str(x) for x in json.load(open(os.path.join(TB, ".aros", "project.json"), encoding="utf-8")).get("rotations", [])), (r.stderr, e))
t("門：受領の後は交代元の道具を拒否し，印の削除と状況の参照だけ通す（査読 A04・A05）", '"deny"' in gate("PreToolUse", "old-sess2", "Bash", {"command": "ls"}) and '"deny"' in gate("PreToolUse", "old-sess2", "Edit", {"file_path": "a"}) and gate("PreToolUse", "old-sess2", "Bash", {"command": "rm E:/x/keep-running"}) == "" and '"deny"' in gate("PreToolUse", "old-sess2", "Bash", {"command": "rm E:/x/keep-running; rm -rf /"}) and gate("PreToolUse", "new-sess", "Edit", {"file_path": "a"}) == "")  # 擬似パス（公開の走査の対象外）
os.makedirs(os.path.join(base, "state", "ctx_guard"), exist_ok=True); open(os.path.join(base, "state", "ctx_guard", "big.ctx"), "w").write(str(G.limits({})[1] + 10000)); open(os.path.join(base, "state", "ctx_guard", "big.n"), "w").write("1")
t("門：文脈が上限を超えたら交代に要る道具以外を拒否（査読 C01・C02）", '"deny"' in gate("PreToolUse", "big", "Edit", {"file_path": "src.py"}) and '"deny"' not in gate("PreToolUse", "big", "Bash", {"command": 'python -X utf8 ".aros/aros.py" handoff a b c'}) and '"deny"' not in gate("PreToolUse", "big", "Write", {"file_path": "x/HANDOFF_note.md"}))
open(os.path.join(base, "state", "ctx_guard", "brk.ctx"), "w").write(str(G.limits({})[1] + 10000)); open(os.path.join(base, "state", "ctx_guard", "brk.n"), "w").write("1")
json.dump({"tag": "Rbrk0001", "from": "brk", "status": "expired", "t": _tm.time() - 300, "expired_t": _tm.time() - 200}, open(os.path.join(RD, "Rbrk0001.json"), "w", encoding="utf-8"))
_b1 = gate("PreToolUse", "brk", "Edit", {"file_path": "src.py"})
json.dump({"tag": "Rbrk0002", "from": "brk", "status": "expired", "t": _tm.time() - 100, "expired_t": _tm.time() - 50}, open(os.path.join(RD, "Rbrk0002.json"), "w", encoding="utf-8"))
_b2 = gate("PreToolUse", "brk", "Edit", {"file_path": "src.py"})
open(os.path.join(base, "state", "ctx_guard", "brk.ctx"), "w").write(str(int(G.limits({})[1] * 1.15) + 6000)); _b4 = gate("PreToolUse", "brk", "Edit", {"file_path": "src.py"})
open(os.path.join(base, "state", "ctx_guard", "brk.ctx"), "w").write(str(G.limits({})[1] + 10000))
t("門：交代の不成立による解除は上限の 1.15 倍まで（監査 V10-M2）", '"deny"' in _b4, _b4)
json.dump({"tag": "Rbrk0003", "from": "brk", "status": "accepted", "t": _tm.time() - 10, "accepted_t": _tm.time() - 5, "to": "brk-new"}, open(os.path.join(RD, "Rbrk0003.json"), "w", encoding="utf-8"))
_b3 = gate("PreToolUse", "brk", "Grep", {"pattern": "x"})
t("門：上限を超えても交代が 2 回続けて不成立なら拒否を警告に落とし（1 回では拒否），受領の後は交代元を拒否（12/15 交代 5 回不成立で調査も修正もできず停止）", '"deny"' in _b1 and '"deny"' not in _b2 and "不成立" in _b2 and '"deny"' in _b3, (_b1, _b2, _b3))
for _f in ("Rbrk0001.json", "Rbrk0002.json", "Rbrk0003.json"): os.remove(os.path.join(RD, _f))
open(os.path.join(base, "state", "ctx_guard", "big2.ctx"), "w").write(str(G.limits({})[1] + 10000)); open(os.path.join(base, "state", "ctx_guard", "big2.n"), "w").write("1")
os.makedirs(os.path.join(base, "cfg"), exist_ok=True); json.dump({"ctx_enforce": "warn"}, open(os.environ["AROS_CONFIG"], "w"))
_w = gate("PreToolUse", "big2", "Edit", {"file_path": "src.py"}); t("門：ctx_enforce=warn では拒否せず交代の警告だけ（段階適用）", '"deny"' not in _w and "AROS 交代" in _w, _w)
os.remove(os.environ["AROS_CONFIG"])
run("-p", TB, "pause", "試験")
t("門：停止中のテーマでは書き込みを拒否し，読み取りと aros.py は通す（査読 A09）", '"deny"' in gate("PreToolUse", "p1", "Write", {"file_path": "a"}) and gate("PreToolUse", "p1", "Read", {"file_path": "a"}) == "" and gate("PreToolUse", "p1", "Bash", {"command": "python .aros/aros.py resume"}) == "")
run("-p", TB, "resume")
gate("PreToolUse", "c1", "Bash", {"command": "python .aros/aros.py status"})
t("門：aros.py の呼び出しを記録し，呼び出し元を特定できる（査読 I02）", json.load(open(os.path.join(base, "state", "calls", "c1.json"), encoding="utf-8"))["sid"] == "c1")
t("閾値は 1 か所：門と aros.py が同じ値（査読 C03）", G.limits({}) == (180000, 225000) and G.limits({"rotate_tokens": 90000}) == (90000, 120000))
H = os.environ["AROS_HOME"]; os.makedirs(H, exist_ok=True); import shutil as _sh; _sh.copy2(A, os.path.join(H, "aros.py")); _sh.copytree(os.path.join(os.path.dirname(A), "env"), os.path.join(H, "env"), ignore=_sh.ignore_patterns("__pycache__"), dirs_exist_ok=True); open(os.path.join(H, "VERSION"), "w").write("9.9.9")
r = subprocess.run([PYX, "-X", "utf8", os.path.join(TA, ".aros", "aros.py"), "status"], cwd=TA, capture_output=True, text=True, encoding="utf-8", errors="replace")
t("回帰試験の合格の記録が無い版は自動で配らない（査読 E02）", r.returncode == 0 and "自動で更新" not in r.stderr and json.load(open(os.path.join(TA, ".aros", "project.json"), encoding="utf-8"))["aros_version"] != "9.9.9", r.stderr[-300:])
json.dump({"9.9.9": {"ok": True, "sha": M.sha_norm(os.path.join(H, "aros.py")), "gates": M.gate_shas(os.path.join(H, "env"))}}, open(os.path.join(base, "shared", "releases.json"), "w"))
r = subprocess.run([PYX, "-X", "utf8", os.path.join(TA, ".aros", "aros.py"), "status"], cwd=TA, capture_output=True, text=True, encoding="utf-8", errors="replace")
t("テーマの写しは本体の新しい版に自分で更新し，同じ命令をやり直す（常時配布）", r.returncode == 0 and "自動で更新" in r.stderr and json.load(open(os.path.join(TA, ".aros", "project.json"), encoding="utf-8"))["aros_version"] == "9.9.9", r.stderr[-300:])
os.remove(os.path.join(H, "VERSION"))
PD = os.path.join(base, "perfproj"); os.makedirs(os.path.join(PD, "p", "s1", "subagents"))
import datetime as _dt; T0 = _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(seconds=400)  # 過去の時刻（未来の時刻は窓の外）
def U(i, ctx, sub=False): return json.dumps({"type": "assistant", "cwd": TA, "timestamp": (T0 + _dt.timedelta(seconds=10 * i)).isoformat().replace("+00:00", "Z"), "message": {"id": f"m{i}{sub}", "model": "claude-sonnet-5-5" if sub else "claude-opus-5-5", "usage": {"input_tokens": 10, "cache_read_input_tokens": ctx, "cache_creation_input_tokens": 0, "output_tokens": 100}, "content": [{"type": "tool_use", "name": "Read", "input": {"file_path": "a.txt"}}]}}, separators=(",", ":"))  # 実物の記録と同じ，空白の無い書式
open(os.path.join(PD, "p", "s1.jsonl"), "w", encoding="utf-8").write("\n".join(U(i, 200000) for i in range(30)) + "\n")
open(os.path.join(PD, "p", "s1", "subagents", "a1.jsonl"), "w", encoding="utf-8").write("\n".join(U(i, 1000, True) for i in range(5)) + "\n")
PA = os.path.join(os.path.dirname(A), "env", "perf_audit.py")
r = subprocess.run([PYX, "-X", "utf8", PA, "--days", "1", "--root", PD, "--json", "--cache", os.path.join(base, "pc.json")], capture_output=True, text=True, encoding="utf-8")
J = json.loads(r.stdout) if r.returncode == 0 else {}
t("性能監査：主管と内部を分け，応答・重み付きを数える", J and J["main"]["turns"] == 30 and J["sub"]["turns"] == 5 and J["main"]["weighted"] == round(30 * (10 + 0.05 * 200000 + 500)), (r.stderr, J.get("main")))
t("性能監査：主管の肥大化と重複読み込みを警告", J and any("肥大化" in f for f in J["flags"]) and any("重複読み込み" in f for f in J["flags"]), J.get("flags"))
open(os.path.join(PD, "p", "s1.jsonl"), "a", encoding="utf-8").write(U(31, 200000) + "\n")
r2 = subprocess.run([PYX, "-X", "utf8", PA, "--days", "1", "--root", PD, "--json", "--cache", os.path.join(base, "pc.json")], capture_output=True, text=True, encoding="utf-8")
t("性能監査：2 回目は増えた分だけ読み，結果が一致", json.loads(r2.stdout)["main"]["turns"] == 31 and json.loads(r2.stdout)["cache_reused"] >= 2, r2.stderr)
PE = os.path.join(base, "perfedge"); os.makedirs(os.path.join(PE, "p"))
def U2(sec_ago, mid, out): return json.dumps({"type": "assistant", "cwd": TA, "timestamp": (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(seconds=sec_ago)).isoformat().replace("+00:00", "Z"), "message": {"id": mid, "model": "m", "usage": {"input_tokens": 1, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0, "output_tokens": out}, "content": []}})
open(os.path.join(PE, "p", "e.jsonl"), "w", encoding="utf-8").write("\n".join([U2(30 * 3600, "old", 1000), U2(600, "dup", 10), U2(590, "dup", 70), json.dumps({"type": "assistant", "timestamp": (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(seconds=500)).isoformat().replace("+00:00", "Z"), "requestId": "rq1", "message": {"usage": {"input_tokens": 1, "output_tokens": 5}, "content": []}})]) + "\n")
J2 = json.loads(subprocess.run([PYX, "-X", "utf8", PA, "--days", "1", "--root", PE, "--json"], capture_output=True, text=True, encoding="utf-8").stdout)
t("性能監査：24 時間より前を数えず，同じ応答は最後の値，ID の欠けた応答も数える（査読 M01・M04・M05）", J2["main"]["turns"] == 2 and J2["main"]["output"] == 75, J2["main"])
sys.path.insert(0, os.path.join(os.path.dirname(A), "env")); import ctx_guard as G
raw = json.dumps({"hook_event_name": "PreToolUse", "session_id": "f1", "tool_name": "Read", "tool_input": {"file_path": "C:\\a\\b"}, "cwd": base, "transcript_path": os.path.join(PD, "p", "s1.jsonl")}, ensure_ascii=False).encode()  # 擬似パス（公開の走査の対象外）
t("門の速い経路：json を使わずに会話 ID・パスを取り，文脈を測る", G.field(raw, b"cwd") == base and G.field(b'{"x":"C:\\\\u\\\\v"}', b"x") == "C:\\u\\v" and G.ctx_fast(os.path.join(PD, "p", "s1.jsonl")) == 200010, (G.field(raw, b"cwd"), G.ctx_fast(os.path.join(PD, "p", "s1.jsonl"))))  # 擬似パス（公開の走査の対象外）
_ = [x for x in os.listdir(RD)] and [os.remove(os.path.join(RD, x)) for x in os.listdir(RD)]
t("門の速い経路：目安を超えた会話は遅い経路（警告・拒否）へ回し，aros.py の呼び出しも遅い経路で記録する", G.fast(raw) is False and G.fast(raw.replace(b"Read", b"Bash").replace(b"file_path", b"command").replace(b"C:", b"aros.py status C:")) is False)
G._imp(); t("門：aros.py を直接呼ぶ 1 文だけを認め，連結・別の命令の引数の中の aros.py は認めない（監査 0.5-4）", G.AROS_CMD.search("git diff -- aros.py env") is None and G.AROS_CMD.search("rm -rf x; python aros.py status") is None and G.AROS_CMD.search('python -X utf8 ".aros/aros.py" handoff a b c').group(1) == "handoff" and '"deny"' in gate("PreToolUse", "big", "Bash", {"command": "rm -rf x; python aros.py status"}))
_spc = ['python -X utf8 "/opt/One Drive - 大学/T/.aros/aros.py" ', "python -X utf8 '/opt/One Drive/T/.aros/aros.py' ", "python -X utf8 .aros/aros.py "]
t("門：空白を含むフォルダの絶対パスの takeover・handoff を認め，引用符の外の空白・連結は認めない（12/18 テレメトリの受領の拒否）", all((G.AROS_CMD.search(c + v + " R1") or [0, 0])[1] == v for c in _spc for v in ("takeover", "handoff")) and G.AROS_CMD.search('python "/opt/a b/x.py" aros.py takeover R1') is None and G.AROS_CMD.search(_spc[0] + "takeover R1; rm x") is None)
t("文脈の見張り：目安を超えたら交代の手順を返し，下回れば何もしない", G.advice({"transcript_path": os.path.join(PD, "p", "s1.jsonl"), "cwd": TA}) and "rotate" in G.advice({"transcript_path": os.path.join(PD, "p", "s1.jsonl"), "cwd": TA}) and G.advice({"transcript_path": os.path.join(PD, "p", "s1", "subagents", "a1.jsonl")}) is None)
os.remove(os.path.join(TC, "knowledge", "DEAD_ENDS.md"))
_sh.copytree(os.path.join(os.path.dirname(A), "templates"), os.path.join(H, "templates"), dirs_exist_ok=True)
r = run("-p", TC, "doctor"); r2 = run("-p", TC, "doctor", "--fix")
t("自己修復：欠けた雛形を検出し，--fix で補う（R15）", "DEAD_ENDS" in r.stdout and os.path.isfile(os.path.join(TC, "knowledge", "DEAD_ENDS.md")) and "問題なし" in run("-p", TC, "doctor").stdout, r.stdout + r2.stdout)
t("hook の登録：門は全ての道具の前後，メモリの見張りは起動と開始（査読 C02・X01）", sorted((e, m, x.get("matcher")) for e, m, x in M.hook_entries("H")) == [("PreToolUse", "ctx_guard.py", ""), ("PreToolUse", "mem_guard.py", "^(Agent|Task)$"), ("SessionStart", "mem_guard.py", None), ("Stop", "ctx_guard.py", None)])
def _raises(f):
    try: f(); return False
    except Exception: return True
_gd = M.GATE_D; _w = M.install_gates(os.path.join(os.path.dirname(A), "env"))
t("門の写し：合格した版を状態の env へ写し，hook はそこを指す（作業ツリーを直接指さない．監査 A06）", _gd.startswith(os.path.join(base, "state")) and all(os.path.isfile(os.path.join(_gd, g)) for g in M.GATES) and all(_gd.replace("\\", "/") in x["hooks"][0]["command"] for _, _, x in M.hook_entries("H")) and M.install_gates(os.path.join(os.path.dirname(A), "env")) == [], _w)
_uh = os.path.join(base, "userhome"); os.makedirs(os.path.join(_uh, ".claude"), exist_ok=True); _oh = (os.environ.get("USERPROFILE"), os.environ.get("HOME"))
os.environ["USERPROFILE"] = os.environ["HOME"] = _uh
json.dump({"hooks": {"PreToolUse": [{"matcher": "", "hooks": [{"type": "command", "command": '"py.exe" -I -S "/opt/work/AROS/env/ctx_guard.py"'}]}, {"matcher": "^(Agent|Task)$", "hooks": [{"type": "command", "command": '"py.exe" -I -S "/home/u/.claude/hooks/mem_guard.py" agent'}]}]}}, open(os.path.join(_uh, ".claude", "settings.json"), "w", encoding="utf-8"))
_ad = M.apply_hooks("H"); _sj = json.load(open(os.path.join(_uh, ".claude", "settings.json"), encoding="utf-8"))
_cmds = [h["command"] for L in _sj["hooks"].values() for e in L for h in e["hooks"]]
t("hook の移し替え：作業ツリー・~/.claude/hooks を指す既存の門を写しへ移し，引数を保ち，二重に足さない", sum("ctx_guard.py" in h["command"] for e in _sj["hooks"]["PreToolUse"] for h in e["hooks"]) == 1 and sum("ctx_guard.py" in h["command"] for e in _sj["hooks"].get("Stop", []) for h in e["hooks"]) == 1 and all(_gd.replace("\\", "/") in c for c in _cmds) and any(c.endswith(" agent") for c in _cmds) and M.apply_hooks("H") == [], (_ad, _cmds))
for _k, _v in zip(("USERPROFILE", "HOME"), _oh):
    if _v is None: os.environ.pop(_k, None)
    else: os.environ[_k] = _v
_cd = os.path.join(base, "state", "calls"); os.makedirs(_cd, exist_ok=True)
json.dump({"sid": "s-old", "cmd": "python aros.py takeover R0", "t": __import__("time").time() - 30}, open(os.path.join(_cd, "s-old.json"), "w", encoding="utf-8"))
json.dump({"sid": "s-new", "cmd": "python aros.py takeover R9", "t": __import__("time").time() - 30}, open(os.path.join(_cd, "s-new.json"), "w", encoding="utf-8"))
_av = sys.argv; sys.argv = ["aros.py", "takeover", "R9"]; _cs = M.caller_session(); sys.argv = _av
t("呼び出し元の会話の特定：起動が 10 秒を超えても見つけ，交代票まで照合して別の会話と取り違えない（12/15 R3fd4fdba の受領の失敗）", _cs == "s-new", _cs)
json.dump({"sid": "s-18", "cmd": "python aros.py done 18", "t": __import__("time").time() - 5}, open(os.path.join(_cd, "s-18.json"), "w", encoding="utf-8"))
json.dump({"sid": "s-8", "cmd": 'python -X utf8 "x/.aros/aros.py" done 8', "t": __import__("time").time() - 40}, open(os.path.join(_cd, "s-8.json"), "w", encoding="utf-8"))
sys.argv = ["aros.py", "done", "8"]; _c8 = M.caller_session(); sys.argv = ["aros.py", "-p"]; _cp = M.caller_session(); sys.argv = _av
t("呼び出し元の特定：語の並びで照合し『done 8』を『done 18』と取り違えない．引数の無い -p は特定しない（監査 V05b-5）", _c8 == "s-8" and _cp is None, (_c8, _cp))
json.dump({"sid": "s-a", "cmd": "python aros.py status", "t": __import__("time").time() - 3, "cwd": "Z:/a"}, open(os.path.join(_cd, "s-a.json"), "w", encoding="utf-8"))  # 擬似パス（公開の走査の対象外）
json.dump({"sid": "s-b", "cmd": "python aros.py status", "t": __import__("time").time() - 1, "cwd": "Z:/b"}, open(os.path.join(_cd, "s-b.json"), "w", encoding="utf-8"))  # 擬似パス（公開の走査の対象外）
sys.argv = ["aros.py", "status"]; _ca = M.caller_session(); sys.argv = _av
t("呼び出し元の特定：別の会話が同じ命令を重ねたら取り違えず特定しない（監査 V06-01）", _ca is None, _ca)
json.dump({"sid": "s-p", "cmd": 'python -X utf8 "x/aros.py" -p "C:/One Drive - w/t" done 77;echo x', "t": __import__("time").time() - 2}, open(os.path.join(_cd, "s-p.json"), "w", encoding="utf-8"))  # 擬似パス（公開の走査の対象外）
sys.argv = ["aros.py", "-p", "C:/One Drive - w/t", "done", "77"]; _cq = M.caller_session(); sys.argv = _av  # 擬似パス（公開の走査の対象外）
t("呼び出し元の特定：空白入りの -p の値と ; の連結を語に正しく分ける（監査 V06-04）", _cq == "s-p", _cq)
_hc = [e for e in M.hook_entries("H") if e[1] == "ctx_guard.py"][0][2]["hooks"][0]["command"].replace(M.GATE_D.replace("\\", "/") + "/ctx_guard.py", os.path.join(base, "nothing.py").replace("\\", "/"))
_hr = subprocess.run(_hc, shell=True, input='{"hook_event_name":"PreToolUse"}', capture_output=True, text=True)
t("門の写しが無くても道具を止めない（exit 0．監査 V06-05）", _hr.returncode == 0, (_hc, _hr.returncode, _hr.stderr[-200:]))
import shutil as _sh2; _bad = os.path.join(base, "badenv"); _sh2.copytree(os.path.join(os.path.dirname(A), "env"), _bad)
open(os.path.join(_bad, "ctx_guard.py"), "a", encoding="utf-8").write("\n# 変更\n"); open(os.path.join(_bad, "mem_guard.py"), "a", encoding="utf-8").write("\ndef (:\n")
_before = open(os.path.join(_gd, "ctx_guard.py"), "rb").read()
t("門の写し：1 つでも構文が壊れていれば 1 つも置き換えず，試験した指紋と違えば拒否する（監査 V05b-2・3）", _raises(lambda: M.install_gates(_bad)) and open(os.path.join(_gd, "ctx_guard.py"), "rb").read() == _before and _raises(lambda: M.install_gates(os.path.join(os.path.dirname(A), "env"), {"ctx_guard.py": "x"})))
_jw = {"session_id": "s-w", "cwd": base}; _sm = lambda a, b: bool(a) and os.path.samefile(a, b)
G.note_theme(_jw, f'python -X utf8 "{TA}/.aros/aros.py" status'); _w1 = G.work_theme(_jw)
G.note_theme(_jw, "git -C x diff -- aros.py"); G.note_theme(_jw, "grep -n foo aros.py"); G.note_theme(_jw, 'git commit -m "aros.py を直す"'); _w2 = G.work_theme(_jw)
_wn = G.work_theme({"session_id": "s-none", "cwd": TA})
t("交代の案内は会話が直接呼んだ aros.py のテーマを指し，git・grep の引数の aros.py では変わらない（12/15 磁気のフォルダの会話．監査 V07-1）", _sm(_w1, TA) and _sm(_w2, TA) and _sm(_wn, TA), (_w1, _w2, _wn))
_jr = {"session_id": "s-r", "cwd": os.path.dirname(TA)}; G.note_theme(_jr, f"cd {os.path.basename(TA)} && python -X utf8 .aros/aros.py status")
t("相対の aros.py は cd の先から解く（監査 V07-2）", _sm(G.work_theme(_jr), TA), G.work_theme(_jr))
open(os.path.join(G.D, "s-bad.theme"), "wb").write(b"\xff\xfe"); _wb = G.work_theme({"session_id": "s-bad", "cwd": TA})
t("記録が壊れていても作業フォルダのテーマに落ちる（監査 V07-3）", _sm(_wb, TA), _wb)
t("窓の題名の照合：フォルダ名の欄の完全一致・● ・(Workspace)・「 - 」入りの名に対応し，AROS2 を AROS と取らない（監査 V07-6）",
  M._title_has("x - AROS - Visual Studio Code", "AROS") and not M._title_has("x - AROS2 - Visual Studio Code", "AROS") and M._title_has("● a.py - AROS (Workspace) - Visual Studio Code", "AROS") and M._title_has("Claude Code - One - Two - Visual Studio Code", "One - Two"))
_lk = os.path.join(M.STATE_DIR, "release-check.lock"); open(_lk, "w").write(str(os.getpid()))  # 生きている PID（偽の PID 1 は死と判定され，試験の中で本物の release-check が走り入れ子が無限に増えた．12/17）
_rc0 = os.environ.pop("AROS_RELEASE_CHECK", None)  # 錠の判定そのものを確かめる（入れ子の防止で先に拒否されないように）
try: _rl = _raises(lambda: M.release_check()) if M.IS_BODY else True; _kept = os.path.exists(_lk) and open(_lk).read() == str(os.getpid())
finally:
    if _rc0 is not None: os.environ["AROS_RELEASE_CHECK"] = _rc0
os.remove(_lk)
os.environ["AROS_RELEASE_CHECK"] = "1"; _rn = _raises(lambda: M.release_check()) if M.IS_BODY else True; _rnk = not os.path.exists(_lk)
if _rc0 is None: os.environ.pop("AROS_RELEASE_CHECK", None)
t("release-check の試験の中では release-check を走らせない（入れ子の無限の増殖．12/17）", _rn and _rnk, (_rn, _rnk))
t("release-check の同時実行は拒否し，他者の錠を消さない（監査 V06-08）", _rl and _kept, (_rl, _kept))
_gd2 = os.path.join(base, "gd2"); os.makedirs(_gd2, exist_ok=True); _GD0 = M.GATE_D; M.GATE_D = _gd2
for _g in M.GATES: open(os.path.join(_gd2, _g), "w", encoding="utf-8").write("# old\n")
_src = os.path.join(base, "src2"); os.makedirs(_src, exist_ok=True)
for _g in M.GATES: open(os.path.join(_src, _g), "w", encoding="utf-8").write("# new\n")
_rep = os.replace; _cnt = [0]
def _frep(a, b):
    if a.endswith(".new"):
        _cnt[0] += 1
        if _cnt[0] == 2: raise OSError("模擬の失敗")
    return _rep(a, b)
M.os.replace = _frep
try: _ok2 = _raises(lambda: M.install_gates(_src))
finally: M.os.replace = _rep; M.GATE_D = _GD0
_after = [open(os.path.join(_gd2, _g), encoding="utf-8").read() for _g in M.GATES]
t("門の写しの更新が途中で失敗したら全て旧版に戻し，.new を残さない（監査 V06-05）", _ok2 and all(x == "# old\n" for x in _after) and not [f for f in os.listdir(_gd2) if f.endswith((".new", ".old"))], (_after, os.listdir(_gd2)))
bk = os.listdir(os.path.join(TA, ".aros", "backups")) if os.path.isdir(os.path.join(TA, ".aros", "backups")) else []
t("自動更新は旧版を版ごとに残す（査読 E05・E06）", len(bk) == 1 and bk[0].startswith("aros_"), bk)
r = run("-p", TA, "rollback")
t("rollback で直前の版へ戻し，自動の更新を止める（査読 E05）", r.returncode == 0 and json.load(open(os.path.join(TA, ".aros", "project.json"), encoding="utf-8")).get("autoupgrade") is False, r.stderr)
print(f"合格 {sum(ok)}/{len(ok)}"); sys.exit(0 if all(ok) else 1)
