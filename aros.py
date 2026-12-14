"""AROS：テーマごとに写して使う自律研究開発の土台（LLM を使わない部分）．標準ライブラリだけで動く．
使い方（PY は Python 3.9 以上．最初に `PY -X utf8 aros.py setup` で導入先の環境を調べて ~/.aros/config.json を作る）
  PY -X utf8 aros.py setup [--chatgpt none|free|plus|pro|team] [--apply-hooks]  導入先の環境（OS・メモリ・Claude Code・Codex・git）を調べ，最良の構成を選んで保存
  PY -X utf8 aros.py init <フォルダ> --title <題>           テーマを作る．既存のファイルは残し，雛形は <名>.aros_template で置く
  PY -X utf8 aros.py [-p <フォルダ>] add <要求ID> <P0-4> <題> <完了判定のコマンド> [依存の票ID,..]
  PY -X utf8 aros.py [-p ..] next [--claim <所有者>]       次の票（--claim で原子的に取って doing にする）
  PY -X utf8 aros.py [-p ..] start <票> | done <票> | fail <票> <理由> | unstall <票> <理由> | status
  PY -X utf8 aros.py [-p ..] handoff <済み> <未解決> <次の一手> [判断と理由]
  PY -X utf8 aros.py [-p ..] lesson <分類> <観測した失敗> <根本原因> <一般原則> <強制の方法>
  PY -X utf8 aros.py [-p ..] check                         目的・要求の無断変更，雛形のままの目的，停滞，阻まれた票，古い doing，教訓の試験
  PY -X utf8 aros.py [-p ..] approve charter|requirements "<ユーザーの発言の原文の一部（8 字以上）>" [--session <会話ID>]
                                                           Claude Code の記録の中のユーザーの発言に実在する引用だけを承認の証拠として受け付ける
  PY -X utf8 aros.py [-p ..] now | report | telemetry | upgrade
  PY -X utf8 aros.py list                                  登録済みの全テーマの状態（恒久 ID・停止中か・次の票・最後の引継ぎ）
  PY -X utf8 aros.py [-p ..] pause "<理由>" | resume         テーマの停止・再開（停止中は next が票を渡さない）
  PY -X utf8 aros.py [-p ..] directive "<ユーザーの指示の原文>"  テーマ限りの指示を governance/USER_DIRECTIVES.md の先頭に日付つきで記録
  PY -X utf8 aros.py [-p ..] migrate <元のフォルダ>           過去の資産の目録（パス・大きさ・時刻・sha256）を archive/sources/ に作る．元は変えない
  PY -X utf8 aros.py [-p ..] promote <skill のフォルダ>        tests/ が合格した skill を共通の library/skills へ還元（出所を記録）
  PY -X utf8 aros.py lease <資源> <上限> [--ttl <分>] | release <資源> <札>   全テーマ共通の資源の貸出（同時の内部エージェント数など）
  PY -X utf8 aros.py session-start                         開始時の状況の表示（任意．通常はテーマの CLAUDE.md が @management/NOW.md を読む）
規則：要求ID の無い票・自明な完了判定（exit 0 など）・不在の依存は登録不可．完了は判定のコマンドの合格だけ．
同じ票の失敗 2 回で停滞．同じ要求で未解決の停滞 2 件なら check が階層的な見直し（仮説の判別→前提→評価指標→目的）を求める．"""
import sys, os, json, sqlite3, subprocess, datetime, hashlib, shutil, glob, re, tempfile, time
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
PRI = {"P0": 0, "P1": 1, "P2": 2, "P3": 3, "P4": 4}
TRIVIAL = re.compile(r"^\s*(exit\s+0|true|:|cmd\s*/c\s*exit\s+0)?\s*$", re.I)
STALE_HOURS = 12
CONFIG_PATH = os.environ.get("AROS_CONFIG") or os.path.join(os.path.expanduser("~"), ".aros", "config.json")


def _cfg():  # 導入先ごとの設定（setup が作る）．無ければ標準の場所を使う．優先順：環境変数 > 設定 > 既定
    if not os.path.exists(CONFIG_PATH): return {}
    try: return json.load(open(CONFIG_PATH, encoding="utf-8"))
    except Exception as e:  # 黙って既定へ切り替えると共有台帳が分裂するので止める（監査 G3）
        sys.stderr.write(f"AROS：設定 {CONFIG_PATH} が読めない（{e}）．直すか消してから `aros.py setup`\n"); sys.exit(2)


CFG = _cfg()
IS_BODY = os.path.isdir(os.path.join(HERE, "templates", "project"))
_DEF_HOME = HERE if IS_BODY else None  # テーマの写し（<テーマ>/.aros/aros.py）では設定の home を使う．init が設定の無い PC で設定を作る
AROS_HOME = os.environ.get("AROS_HOME") or CFG.get("home") or _DEF_HOME                                  # 本体（雛形・共通ライブラリ）
SHARED = os.environ.get("AROS_SHARED") or CFG.get("shared") or os.path.join(os.path.expanduser("~"), ".aros", "shared")  # 全テーマ共通の台帳（倉庫の外）
CTX_WINDOW = int(os.environ.get("AROS_CONTEXT_WINDOW", "200000"))         # 交代を勧める文脈の大きさの基準
CTX_SWITCH = float(os.environ.get("AROS_CONTEXT_SWITCH", "0.6"))
now = lambda: datetime.datetime.now().isoformat(timespec="seconds")


class Refuse(Exception):
    """利用者（LLM を含む）の誤った操作を拒否する．終了コード 2．"""


def sha_norm(path):  # 改行コード（CRLF/LF）に依らない指紋（監査 A7）
    return hashlib.sha256(open(path, "rb").read().replace(b"\r\n", b"\n")).hexdigest()


def write_atomic(path, text):  # 書き込みの途中で落ちても壊れた JSON を残さない（監査 A11）
    d = os.path.dirname(path); fd, tmp = tempfile.mkstemp(dir=d, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f: f.write(text)
    os.replace(tmp, path)


def jload(p): return json.load(open(p, encoding="utf-8"))
def jsave(p, o): write_atomic(p, json.dumps(o, ensure_ascii=False, indent=1) + "\n")


def root_of(start):
    d = os.path.abspath(start)
    while True:
        if os.path.isfile(os.path.join(d, ".aros", "project.json")): return d
        n = os.path.dirname(d)
        if n == d: return None
        d = n


def db(root):
    c = sqlite3.connect(os.path.join(root, "management", "state.db"), timeout=30, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("""create table if not exists task(id integer primary key, req_id text not null, title text, priority text,
      status text default 'ready', depends text default '[]', done_check text, attempts int default 0,
      max_attempts int default 2, note text, updated text)""")
    cols = {r[1] for r in c.execute("pragma table_info(task)")}
    for col in ("owner", "claimed"):
        if col not in cols: c.execute(f"alter table task add column {col} text")
    c.execute("create table if not exists log(t text, task int, event text, detail text)")
    return c


def ev(c, i, e, d=""): c.execute("insert into log values(?,?,?,?)", (now(), i, e, d))
def pj_path(root): return os.path.join(root, ".aros", "project.json")
def reqs(root): return {r["id"]: r for r in jload(os.path.join(root, "governance", "REQUIREMENTS.json"))["requirements"]}


def get(c, i):
    try: i = int(i)
    except ValueError: raise Refuse(f"票ID は整数：{i}")
    r = c.execute("select * from task where id=?", (i,)).fetchone()
    if not r: raise Refuse(f"票 {i} は無い")
    return r


# ---------- 作業票（状態機械：ready → doing → done，ready/doing → stalled → (unstall) → ready） ----------
def add(c, root, req_id, pri, title, check, deps=""):
    if pri not in PRI: raise Refuse("優先度は P0–P4")
    if req_id not in reqs(root): raise Refuse(f"要求ID {req_id} が REQUIREMENTS.json に無い（目的に結び付かない作業は登録しない）")
    if TRIVIAL.match(check or ""): raise Refuse("完了判定が自明（空・exit 0・true）．合否を本当に判定するコマンドにする")
    ds = []
    for x in deps.split(","):
        if not x.strip(): continue
        ds.append(get(c, x.strip())["id"])  # 不在の依存は拒否（既存の票にしか依存できないので循環は生じない）
    i = c.execute("insert into task(req_id,title,priority,done_check,depends,updated) values(?,?,?,?,?,?)",
                  (req_id, title, pri, check, json.dumps(ds), now())).lastrowid
    ev(c, i, "add"); return i


def deps_state(c, r):
    st = {x[0]: x[1] for x in c.execute("select id,status from task")}
    ds = json.loads(r["depends"])
    return [d for d in ds if st.get(d) != "done"], [d for d in ds if st.get(d) in (None, "stalled")]


def ready(c):
    rs = [r for r in c.execute("select * from task where status in ('ready','doing')") if not deps_state(c, r)[0]]
    return sorted(rs, key=lambda r: (r["status"] != "doing", PRI[r["priority"]], r["id"]))


def blocked(c):
    return [(r, deps_state(c, r)[1]) for r in c.execute("select * from task where status='ready'") if deps_state(c, r)[1]]


def claim(c, owner):
    root = root_of(c.execute("pragma database_list").fetchone()[2])
    if root and jload(pj_path(root)).get("state") == "paused": raise Refuse("停止中のテーマ（resume で再開）")
    c.execute("begin immediate")  # 2 つのスレッドが同じ票を取らない（監査 A11）
    try:
        mine = c.execute("select * from task where status='doing' and owner=? order by id", (owner,)).fetchone()
        if mine: c.execute("commit"); return mine
        rs = [r for r in ready(c) if r["status"] == "ready"]
        if not rs: c.execute("commit"); return None
        c.execute("update task set status='doing',owner=?,claimed=?,updated=? where id=?", (owner, now(), now(), rs[0]["id"]))
        ev(c, rs[0]["id"], "claim", owner); c.execute("commit")
        return get(c, rs[0]["id"])
    except Exception:
        try: c.execute("rollback")  # rollback 自体の失敗で元の原因を隠さない（監査 C23）
        except sqlite3.Error: pass
        raise


def start(c, i):
    r = get(c, i)
    if r["status"] != "ready": raise Refuse(f"票 {r['id']} は {r['status']}．start できるのは ready だけ")
    if deps_state(c, r)[0]: raise Refuse(f"票 {r['id']} の依存が未完了：{deps_state(c, r)[0]}")
    c.execute("update task set status='doing',claimed=?,updated=? where id=?", (now(), now(), r["id"])); ev(c, r["id"], "start")


def done(c, root, i):
    r = get(c, i)
    if r["status"] not in ("ready", "doing"): raise Refuse(f"票 {r['id']} は {r['status']}．done にできるのは ready・doing だけ")
    if deps_state(c, r)[0]: raise Refuse(f"票 {r['id']} の依存が未完了：{deps_state(c, r)[0]}（依存を飛ばした完了を記録しない）")
    try:
        p = subprocess.run(r["done_check"], shell=True, capture_output=True, text=True, cwd=root,
                           encoding="utf-8", errors="replace", timeout=600)  # 日本語の cp932 の出力でも落ちない（監査 A2）
        rc, out = p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        rc, out = -1, "完了判定が 600 秒で終わらない"
    if rc == 0:
        cur = c.execute("update task set status='done',updated=? where id=? and status=? and attempts=?", (now(), r["id"], r["status"], r["attempts"]))
        if cur.rowcount != 1: raise Refuse(f"票 {r['id']} の状態が判定の間に他の処理で変わった．status で確かめてやり直す")
        ev(c, r["id"], "done"); return True
    fail(c, r["id"], f"完了判定が不合格（終了コード {rc}）: " + out[-300:]); return False


def fail(c, i, why):
    r = get(c, i)
    if r["status"] not in ("ready", "doing"): raise Refuse(f"票 {r['id']} は {r['status']}．fail にできるのは ready・doing だけ")
    a = r["attempts"] + 1
    st = "stalled" if a >= r["max_attempts"] else "ready"
    cur = c.execute("update task set attempts=?,status=?,note=?,owner=null,updated=? where id=? and status=? and attempts=?", (a, st, why, now(), r["id"], r["status"], r["attempts"]))
    if cur.rowcount != 1: raise Refuse(f"票 {r['id']} の状態が他の処理で変わった．status で確かめてやり直す")
    ev(c, r["id"], "stalled" if st == "stalled" else "fail", why)


def unstall(c, i, why):
    r = get(c, i)
    if r["status"] != "stalled": raise Refuse(f"票 {r['id']} は停滞していない")
    if not why.strip(): raise Refuse("再開の理由（何を変えたか）が要る")
    c.execute("update task set status='ready',attempts=0,note=?,updated=? where id=?", ("再開：" + why, now(), r["id"])); ev(c, r["id"], "unstall", why)


# ---------- 承認（ユーザーの発言の原文に実在する引用だけを証拠にする：監査 A6） ----------
def transcripts_root(): return os.environ.get("AROS_TRANSCRIPTS") or os.path.expanduser("~/.claude/projects")


NEG = re.compile(r"(しない|しません|できない|できません|不可|却下|反対|保留|待って|やめ|だめ|ダメ|ません|ないで|not|no\b)", re.I)


def _ts(t):
    try: return datetime.datetime.fromisoformat(str(t).replace("Z", "+00:00")).timestamp()
    except Exception: return -1.0


def user_said(quote, root=None, days=60, session=None, after=None):
    """ユーザーの発言（Claude Code の記録の type=user の本文．調査係・要約・自動の注入は除く）に引用が実在するか．
    探すのはテーマのフォルダで開いたスレッドの記録だけ（全体は大きすぎて数分かかる）．別のフォルダで承認したときは
    session（会話の ID）を指定して，その 1 本だけを読む．行は引用の文字列で先に絞る．"""
    q = re.sub(r"\s+", "", quote)
    if len(q) < 8: raise Refuse("引用は 8 字以上（ユーザーの発言の原文の一部）")
    key = q[:6]; ekey = json.dumps(key)[1:-1]; lim = datetime.datetime.now().timestamp() - days * 86400; base = transcripts_root()
    own = [d for d in glob.glob(os.path.join(base, "*")) if root and (os.path.basename(d).lower() == proj_key(root).lower() or os.path.basename(d).lower().startswith(proj_key(root).lower() + "-"))]
    files = glob.glob(os.path.join(base, "*", session + ".jsonl")) if session else [f for d in own for f in glob.glob(os.path.join(d, "*.jsonl"))]
    stale = None
    for _ in (0,):
        for f in files:  # 調査係の記録（<session>/subagents/）は含めない
                if os.path.getmtime(f) < lim: continue
                with open(f, encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        if key not in line and ekey not in line: continue  # \\uXXXX で保存された記録も拾う（Codex 15）
                        try: o = json.loads(line)
                        except Exception: continue
                        if o.get("type") != "user" or o.get("isSidechain") or o.get("isMeta") or o.get("isCompactSummary"): continue
                        m = (o.get("message") or {}).get("content")
                        t = m if isinstance(m, str) else "".join(x.get("text", "") for x in m if isinstance(x, dict) and x.get("type") == "text") if isinstance(m, list) else ""
                        tn = re.sub(r"\s+", "", t); i = tn.find(q)
                        if i < 0: continue
                        if not session and os.path.basename(os.path.dirname(f)).lower() != proj_key(root).lower():  # 名前の似た兄弟テーマの記録を混ぜない（Codex 14）
                            cw = os.path.normcase(os.path.abspath(o.get("cwd") or ""))
                            if not cw.startswith(os.path.normcase(os.path.abspath(root))): continue
                        if NEG.search(tn[i:i + len(q) + 12]): continue  # 「承認しません」等の否定の発言は証拠にしない（Codex 1）
                        found = (os.path.basename(f)[:-6] + "@" + str(o.get("timestamp")), o.get("timestamp"))
                        if after is None or _ts(found[1]) >= after: return found[0]
                        stale = found
    if stale: raise Refuse("その引用の発言は対象の文書の最後の変更より前（古い承認の使い回しは不可）．変更を示した後のユーザーの承認の発言を引用する")
    return None


def req_core(root):
    return {k: [v.get("text"), v.get("parent"), v.get("acceptance")] for k, v in reqs(root).items()}


def approve(root, kind, quote, session=None):
    tgt = os.path.join(root, "governance", "CHARTER.md" if kind == "charter" else "REQUIREMENTS.json")
    if kind not in ("charter", "requirements"): raise Refuse("approve の対象は charter か requirements")
    src = user_said(quote, root, session=session, after=os.path.getmtime(tgt) - 2)  # 承認は対象の最後の変更より後の発言だけ（Codex 1）
    if not src: raise Refuse("その引用はユーザーの発言の記録に見つからない．承認はユーザーの発言の原文を引用して行う")
    pj = jload(pj_path(root))
    if kind == "charter": pj["charter_sha256"] = sha_norm(os.path.join(root, "governance", "CHARTER.md"))
    elif kind == "requirements": jsave(os.path.join(root, ".aros", "requirements_approved.json"), req_core(root))
    else: raise Refuse("approve の対象は charter か requirements")
    pj.setdefault("approvals", []).append({"t": now(), "kind": kind, "quote": quote, "source": src}); jsave(pj_path(root), pj)
    return src


# ---------- 検査 ----------
def check(c, root, run_tests=True):
    probs = []; pj = jload(pj_path(root))
    ch = os.path.join(root, "governance", "CHARTER.md"); t = open(ch, encoding="utf-8").read()
    kinds = {x.get("kind") for x in pj.get("approvals", [])}  # 一度も承認が無い＝雛形からの初回の記入（無断変更ではない）
    if kinds - {"charter", "requirements"}: kinds |= {"charter", "requirements"}  # 種類の無い・不明な古い記録は承認済みとみなし，厳しい側で検出する（監査 C24）
    if sha_norm(ch) != pj.get("charter_sha256"):
        probs.append("目的（CHARTER.md）が承認なしに変わった．ユーザーの承認の発言を引用して `approve charter \"<原文>\"`，または元に戻す" if "charter" in kinds else
                     "目的（CHARTER.md）は未承認（初回）：要約をユーザーに示して承認の一言を得たら `approve charter \"<原文>\"`．承認までも作業票は進めてよい")
    if "（ユーザーの言葉で" in t or re.search(r"^##[^\n]*\n-\s*$", t, re.M):
        probs.append("CHARTER.md が雛形のまま（目的・成功条件の空欄）．ユーザーの原文から書き，承認を得る")
    cm = os.path.join(root, "CLAUDE.md")
    if os.path.exists(cm) and "@management/NOW.md" not in open(cm, encoding="utf-8", errors="replace").read():
        probs.append("CLAUDE.md が management/NOW.md を読み込んでいない（開始時に状況が読まれない）．末尾に `@management/NOW.md` を足す")
    R = reqs(root); ap = os.path.join(root, ".aros", "requirements_approved.json")
    if os.path.exists(ap):
        old, cur = jload(ap), req_core(root)
        if "requirements" not in kinds and old != cur:
            probs.append("要求台帳（REQUIREMENTS.json）は未承認（初回）：要約をユーザーに示して承認の一言を得たら `approve requirements \"<原文>\"`．承認までも作業票は進めてよい"); old = {}
        for k in cur:
            if k not in old and old: probs.append(f"要求 {k} が承認なしに追加された")
        for k in old:
            if k not in cur: probs.append(f"承認済みの要求 {k} が削除された（承認なし）")
            elif old[k] != cur[k]: probs.append(f"承認済みの要求 {k} の文・親・合格基準が変わった（承認なし）")
    raw = [r.get("id") for r in jload(os.path.join(root, "governance", "REQUIREMENTS.json"))["requirements"]]
    for k in sorted({x for x in raw if raw.count(x) > 1}): probs.append(f"要求 ID {k} が重複している")
    for k, v in R.items():
        if v.get("parent") and v["parent"] not in R: probs.append(f"要求 {k} の親 {v['parent']} が台帳に無い")
        seen, p = {k}, v.get("parent")
        while p in R:
            if p in seen: probs.append(f"要求 {k} の親子が循環している"); break
            seen.add(p); p = R[p].get("parent")
    for r in c.execute("select id,req_id from task"):
        if r["req_id"] not in R: probs.append(f"票 {r['id']} の要求ID {r['req_id']} が要求台帳に無い")
    for rq, n in c.execute("select req_id,count(*) from task where status='stalled' group by req_id"):
        if n >= 2: probs.append(f"要求 {rq} で未解決の停滞 {n} 件：手法の付け替えをやめ，階層的な見直し（skill rules-research があれば従う）（仮説の判別・前提・評価指標・目的）を行う")
    for r, bad in blocked(c): probs.append(f"票 {r['id']} は依存 {bad} が停滞・不在のため永久に始まらない")
    if set(R) <= {"G0", "M0"} and c.execute("select count(*) from task").fetchone()[0] >= 3:
        probs.append("要求が G0・M0 だけで未分解．CHARTER の成功条件を測れる要求（R..）に分けて REQUIREMENTS.json に書き，承認を得る")
    lim = (datetime.datetime.now() - datetime.timedelta(hours=STALE_HOURS)).isoformat()
    for r in c.execute("select id,owner,claimed from task where status='doing' and claimed < ?", (lim,)):
        probs.append(f"票 {r['id']} が {STALE_HOURS} 時間以上 doing（所有者 {r['owner']}）．続けるか fail で戻す")
    if run_tests:
        for l in jload(os.path.join(root, "knowledge", "LESSONS.json"))["lessons"]:
            if l.get("status") == "approved" and l.get("test"):
                try: bad = subprocess.run(l["test"], shell=True, cwd=root, capture_output=True, timeout=300).returncode
                except subprocess.TimeoutExpired: bad = "時間切れ"
                if bad:
                    probs.append(f"教訓 {l['id']} の再発防止の試験が不合格（{l['principle'][:40]}）")
    return probs


# ---------- 引継ぎ・教訓 ----------
def clean(s): return re.sub(r"(^|\n)\s*#", r"\1＃", s.strip())  # 見出しの偽装で解析が壊れないように（監査 A13）


def handoff(root, done_s, open_s, nxt, why=""):
    blk = f"\n## {now()}\n- 済み：{clean(done_s)}\n- 未解決：{clean(open_s)}\n- 次の一手：{clean(nxt)}\n" + (f"- 判断と理由：{clean(why)}\n" if why else "")
    open(os.path.join(root, "management", "HANDOFF.md"), "a", encoding="utf-8").write(blk)


def last_handoff(root):
    p = os.path.join(root, "management", "HANDOFF.md")
    t = open(p, encoding="utf-8").read() if os.path.exists(p) else ""
    return t[t.rfind("\n## "):].strip() if "\n## " in t else ""


def lesson(root, cat, obs, cause, principle, enforce):
    p = os.path.join(root, "knowledge", "LESSONS.json"); L = jload(p)
    i = f"LESSON-{len(L['lessons']) + 1:03d}"
    L["lessons"].append({"id": i, "date": now(), "category": cat, "observed_failure": obs, "root_cause": cause,
                         "principle": principle, "enforcement": enforce, "test": "", "status": "candidate"})
    jsave(p, L); return i


# ---------- 計測：Claude Code の記録の usage（同じ応答の重複行を除く：監査 A1）と，ユーザーの発言の回数 ----------
def proj_key(path):  # ~/.claude/projects の命名：ASCII 英数字以外を全て -（日本語も 1 字 1 個）
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def usage_of(f):
    per = {}; prompts = 0; first = last = None
    for line in open(f, encoding="utf-8", errors="replace"):
        try: o = json.loads(line)
        except Exception: continue
        ts = o.get("timestamp"); first = first or ts; last = ts or last
        if o.get("type") == "user" and not (o.get("isSidechain") or o.get("isMeta") or o.get("isCompactSummary")):
            m = (o.get("message") or {}).get("content")
            if isinstance(m, str) or (isinstance(m, list) and any(isinstance(x, dict) and x.get("type") == "text" for x in m)): prompts += 1
        msg = o.get("message") or {}
        if o.get("type") == "assistant" and msg.get("usage"):
            per[msg.get("id") or line[:80]] = msg["usage"]  # 同じ id の行は最後の値を採る
    s = lambda k: sum(u.get(k, 0) or 0 for u in per.values())
    return dict(first=first, last=last, turns=len(per), prompts=prompts, input=s("input_tokens"), output=s("output_tokens"),
                cache_read=s("cache_read_input_tokens"), cache_write=s("cache_creation_input_tokens"))


def telemetry(c, root):
    key = proj_key(root).lower()
    dirs = [d for d in glob.glob(os.path.join(transcripts_root(), "*")) if os.path.basename(d).lower() == key or os.path.basename(d).lower().startswith(key + "-")]
    c.execute("drop table if exists usage")
    c.execute("create table usage(session text primary key, kind text, first text, last text, turns int, prompts int, input int, output int, cache_read int, cache_write int)")
    for d in dirs:
        for f in glob.glob(os.path.join(d, "*.jsonl")):
            sid = os.path.basename(f)[:-6]; u = usage_of(f)
            c.execute("insert or replace into usage values(?,?,?,?,?,?,?,?,?,?)", (sid, "main", u["first"], u["last"], u["turns"], u["prompts"], u["input"], u["output"], u["cache_read"], u["cache_write"]))
            for g in glob.glob(os.path.join(d, sid, "subagents", "*.jsonl")):
                u = usage_of(g)
                c.execute("insert or replace into usage values(?,?,?,?,?,?,?,?,?,?)", (sid + "/" + os.path.basename(g)[:-6], "subagent", u["first"], u["last"], u["turns"], 0, u["input"], u["output"], u["cache_read"], u["cache_write"]))
    return list(c.execute("select kind,count(*),sum(turns),sum(prompts),sum(input),sum(output),sum(cache_read),sum(cache_write) from usage group by kind"))


# ---------- 現在の状況（テーマの CLAUDE.md が @management/NOW.md で読む：公式の推奨） ----------
def head(p, n=600):
    if not os.path.exists(p): return ""
    t = open(p, encoding="utf-8").read().strip()
    return t[:n] + ("…" if len(t) > n else "")


def write_now(c, root):
    rs = ready(c)[:3]; st = list(c.execute("select id,req_id,title,note from task where status='stalled'"))
    bl = blocked(c); probs = check(c, root, run_tests=False)
    les = [l for l in jload(os.path.join(root, "knowledge", "LESSONS.json"))["lessons"] if l.get("status") == "approved"]
    pj = jload(pj_path(root))
    m = [f"# 現在の状況（aros.py が自動で書く．手で編集しない．{now()}）", f"テーマの恒久 ID：{pj.get('theme_id', '未登録（aros.py register）')}", ""]
    if pj.get("state") == "paused":
        m += [f"## 停止中（{pj.get('paused_at','')}：{pj.get('paused_why','')}）", "- ユーザーが再開を指示するまで作業票に着手しない．再開は `aros.py resume`．", ""]
    ctx = last_context(root)
    win = CTX_WINDOW if not ctx or ctx <= 200000 else max(CTX_WINDOW, 1000000)
    if ctx and ctx >= CTX_SWITCH * min(win, CTX_WINDOW):  # 窓の推定が増えても警告を解除しない（Codex 19）
        m += [f"## セッションの交代を推奨（直近の文脈 {ctx:,} トークン ≥ {CTX_SWITCH:.0%}×{win:,}）",
              "- ユーザーに頼まず自分で交代する：今の小さな区切りで `aros.py handoff` を書き，`aros.py rotate` で新しい会話を開いて続きを渡し，この会話では以後作業しない．", ""]
    m += ["## 次の作業票（確認を挟まず上から着手する）"]
    if rs: m += [f"- #{r['id']} {r['priority']} {r['req_id']} {r['title']}（{r['status']}．完了判定：`{r['done_check']}`）" for r in rs]
    elif bl or st: m += ["- 着手できる票なし：下の停滞・阻まれた票の解消が先"]
    else: m += ["- 票なし：governance/CHARTER.md と REQUIREMENTS.json から票を作る"]
    if st: m += ["", "## 停滞中の票（同じ手を繰り返さず，見直しの階層を上げる．再開は unstall <票> <何を変えたか>）"] + [f"- #{r[0]} {r[1]} {r[2]}：{r[3]}" for r in st]
    if bl: m += ["", "## 阻まれた票"] + [f"- #{r['id']} {r['title']}：依存 {b} が停滞・不在" for r, b in bl]
    if probs: m += ["", "## 要対処（他の作業より先に）"] + ["- " + p for p in probs]
    if les: m += ["", "## 承認済みの教訓（必ず守る）"] + [f"- {l['id']}：{l['principle']}" for l in les]
    for title, f in (("このテーマ限りのユーザーの指示", "governance/USER_DIRECTIVES.md"), ("現在の戦略", "knowledge/STRATEGY.md")):
        h = head(os.path.join(root, f))
        if h.count("\n") >= 1: m += ["", f"## {title}（{f} の冒頭）", h]
    m += ["", "## 前回の引継ぎ", last_handoff(root) or "なし"]
    write_atomic(os.path.join(root, "management", "NOW.md"), "\n".join(m) + "\n")
    try: dashboard()  # 状態が変わるたびに全テーマの表を作り直す（読むだけ．失敗しても作業は止めない）
    except Exception: pass


# ---------- 報告（正式な状態から即時に作る） ----------
def report(c, root):
    pj = jload(pj_path(root)); T = list(c.execute("select * from task order by id"))
    rows = []
    for k, v in reqs(root).items():
        ts = [t for t in T if t["req_id"] == k]
        s = "票なし" if not ts else "停滞あり" if any(t["status"] == "stalled" for t in ts) else "票は全て完了" if all(t["status"] == "done" for t in ts) else f"進行中（完了 {sum(t['status']=='done' for t in ts)}/{len(ts)}）"
        rows.append(f"- {k} {v.get('text','')[:40]}：{s}")
    probs = check(c, root)
    u = {r[0]: r for r in c.execute("select kind,count(*),sum(prompts),sum(input)+sum(cache_read)+sum(cache_write),sum(output) from usage group by kind")} if c.execute("select count(*) from sqlite_master where name='usage'").fetchone()[0] else {}
    L = [f"# {pj['title']}：状況報告（{now()}，自動生成）", "", "## 1. 要求ごとの状態（票から算出）"] + rows + \
        ["", f"## 2. 作業票：完了 {sum(t['status']=='done' for t in T)}，進行・待ち {sum(t['status'] in ('ready','doing') for t in T)}，停滞 {sum(t['status']=='stalled' for t in T)}",
         "", "## 3. 問題（check）"] + (["- " + x for x in probs] or ["- なし"]) + \
        ["", "## 4. 次の作業票"] + ([f"- #{r['id']} {r['priority']} {r['req_id']} {r['title']}" for r in ready(c)[:5]] or ["- なし"]) + \
        ["", "## 5. 前回の引継ぎ", last_handoff(root) or "なし", "", "## 6. 資源（telemetry の最終集計．重複行を除いた実測）"] + \
        [f"- {k}：記録 {v[1]}，ユーザーの発言 {v[2] or 0}，入力系 {v[3] or 0:,}，出力 {v[4] or 0:,} トークン" for k, v in u.items()]
    out = os.path.join(root, "reports", "STATUS_latest.md"); os.makedirs(os.path.dirname(out), exist_ok=True)
    write_atomic(out, "\n".join(L) + "\n"); return out


# ---------- 劣化の監視：直近の会話の最後の応答の文脈の大きさ ----------
def last_context(root):
    key = proj_key(root).lower()
    fs = [f for d in glob.glob(os.path.join(transcripts_root(), "*")) if os.path.basename(d).lower() == key for f in glob.glob(os.path.join(d, "*.jsonl"))]
    if not fs: return None
    f = max(fs, key=os.path.getmtime)
    with open(f, "rb") as h:
        h.seek(max(0, os.path.getsize(f) - 400000)); tail = h.read().decode("utf-8", "replace").splitlines()
    for line in reversed(tail):
        try: o = json.loads(line)
        except Exception: continue
        u = (o.get("message") or {}).get("usage") if o.get("type") == "assistant" and not o.get("isSidechain") else None
        if u: return (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
    return None


# ---------- 全テーマ共通の台帳（登録・資源の貸出）：SQLite の排他で読み・変更・書きを原子的に行う（監査 1・9） ----------
def shared(name): os.makedirs(SHARED, exist_ok=True); return os.path.join(SHARED, name)


def sdb():
    c = sqlite3.connect(shared("shared.db"), timeout=30, isolation_level=None); c.row_factory = sqlite3.Row
    c.execute("create table if not exists themes(id text primary key, path text, title text, registered text)")
    c.execute("create table if not exists leases(token text primary key, res text, holder text, until real)")
    return c


def time_now():
    import time; return time.time()


def norm(p): return os.path.normcase(os.path.abspath(p))


def register(root):
    pj = jload(pj_path(root)); root = os.path.abspath(root); note = ""
    c = sdb(); c.execute("begin immediate")
    try:
        tid = pj.get("theme_id")
        row = c.execute("select path from themes where id=?", (tid,)).fetchone() if tid else None
        if not tid or (row and norm(row["path"]) != norm(root) and os.path.isfile(pj_path(row["path"]))):
            # 恒久 ID が無い，または同じ ID の別のテーマが実在する（フォルダの複製）→ 新しい ID を付ける（監査 10）
            note = f"（複製を検出：{row['path']} が {tid} を使用中のため新しい ID を付けた）" if row else ""
            tid = "T" + datetime.date.today().strftime("%Y%m%d") + "-" + hashlib.sha256((root + now() + str(time_now())).encode()).hexdigest()[:6]
            pj["theme_id"] = tid; pj.setdefault("state", "active"); jsave(pj_path(root), pj)
        c.execute("insert into themes values(?,?,?,?) on conflict(id) do update set path=excluded.path, title=excluded.title", (tid, root, pj["title"], now()))
        c.execute("commit")
    except BaseException:
        c.execute("rollback"); raise
    return tid + note


def list_themes():
    out = []
    for t in sdb().execute("select * from themes order by id"):
        r = t["path"]
        try:
            if not os.path.exists(pj_path(r)): out.append(f"{t['id']} {t['title']}：フォルダが無い（{r}）"); continue
            pj = jload(pj_path(r)); nxt = "なし"
            dbp = os.path.join(r, "management", "state.db")
            if os.path.exists(dbp):  # 他のテーマの DB は読むだけ（監査 11）
                q = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True, timeout=5); q.row_factory = sqlite3.Row
                x = q.execute("select id,title from task where status='ready' order by priority,id limit 1").fetchone(); q.close()
                if x: nxt = f"#{x['id']} {x['title']}"
            lh = (last_handoff(r) or "").split("\n")[0][:60]
            out.append(f"{t['id']} [{pj.get('state','active')}] {pj['title']}：次 {nxt}｜引継ぎ {lh or 'なし'}｜{r}")
        except Exception as e:  # 1 テーマの破損で一覧全体を落とさない
            out.append(f"{t['id']} {t['title']}：読めない（{type(e).__name__}: {e}）｜{r}")
    return out


# ---------- ダッシュボード（構想の原文「進捗確認：Web ダッシュボード」．決定論的に HTML を作る） ----------
def _esc(x): return str(x).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def theme_rows():
    rows = []
    for t in sdb().execute("select * from themes order by id"):
        r = t["path"]; row = {"id": t["id"], "title": t["title"], "path": r}
        try:
            pj = jload(pj_path(r)); row.update(state=pj.get("state", "active"), ver=pj.get("aros_version"), rot=len(pj.get("rotations", [])), appr=len(pj.get("approvals", [])))
            dbp = os.path.join(r, "management", "state.db")
            if os.path.exists(dbp):
                q = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True, timeout=5); q.row_factory = sqlite3.Row
                row["tasks"] = {k: n for k, n in q.execute("select status,count(*) from task group by status")}
                x = q.execute("select id,title from task where status='ready' order by priority,id limit 1").fetchone()
                row["next"] = f"#{x['id']} {x['title']}" if x else "なし"
                dur = [x for x in q.execute("select l1.t,l2.t from log l1 join log l2 on l1.task=l2.task and l1.event='start' and l2.event='done'")]
                row["done_h"] = round(sum((datetime.datetime.fromisoformat(b) - datetime.datetime.fromisoformat(a)).total_seconds() for a, b in dur) / 3600, 1) if dur else 0
                q.close()
            R = reqs(r); row["reqs"] = dict(Counter(v.get("status", "open") for v in R.values()))
            lh = last_handoff(r) or ""; row["handoff"] = lh[:300]
            row["now_mtime"] = datetime.datetime.fromtimestamp(os.path.getmtime(os.path.join(r, "management", "NOW.md"))).isoformat(timespec="minutes") if os.path.exists(os.path.join(r, "management", "NOW.md")) else ""
        except Exception as e: row["error"] = f"{type(e).__name__}: {e}"
        rows.append(row)
    return rows


def dashboard():
    rows = theme_rows(); perf_p = shared(os.path.join("perf", "perf_latest.json"))
    perf = jload(perf_p) if os.path.exists(perf_p) else None
    body_ver = open(os.path.join(AROS_HOME, "VERSION"), encoding="utf-8").read().strip() if AROS_HOME and os.path.exists(os.path.join(AROS_HOME, "VERSION")) else "?"
    H = ["<!DOCTYPE html><html lang='ja'><head><meta charset='utf-8'><meta http-equiv='refresh' content='60'><title>AROS ダッシュボード</title>",
         "<style>body{font-family:'Yu Gothic UI',sans-serif;margin:24px;color:#222}table{border-collapse:collapse;margin:8px 0 20px}td,th{border:1px solid #ccc;padding:4px 8px;font-size:13px;vertical-align:top}"
         "th{background:#f3f3f3}.warn{color:#b00}.ok{color:#070}.muted{color:#777;font-size:12px}pre{white-space:pre-wrap;margin:0;font-size:12px}</style></head><body>",
         f"<h1>AROS ダッシュボード</h1><p class='muted'>生成 {now()}（60 秒ごとに再読込．aros.py が状態を変えるたびに作り直す）．本体の版 {body_ver}</p>",
         "<h2>テーマ</h2><table><tr><th>恒久 ID</th><th>題</th><th>状態</th><th>版</th><th>要求（状態別）</th><th>作業票</th><th>完了票の所要 h</th><th>次の票</th><th>交代</th><th>最後の引継ぎ</th></tr>"]
    for r in rows:
        if r.get("error"): H.append(f"<tr><td>{_esc(r['id'])}</td><td>{_esc(r['title'])}</td><td colspan='8' class='warn'>読めない：{_esc(r['error'])}</td></tr>"); continue
        old = r.get("ver") != body_ver
        H.append(f"<tr><td>{_esc(r['id'])}</td><td>{_esc(r['title'])}<div class='muted'>{_esc(r['path'])}</div></td><td>{_esc(r.get('state'))}</td>"
                 f"<td class='{'warn' if old else 'ok'}'>{_esc(r.get('ver'))}</td><td>{_esc(r.get('reqs'))}</td><td>{_esc(r.get('tasks', {}))}</td><td>{r.get('done_h', 0)}</td>"
                 f"<td>{_esc(r.get('next', ''))}</td><td>{r.get('rot', 0)}</td><td><pre>{_esc(r.get('handoff', ''))}</pre></td></tr>")
    H.append("</table>")
    if perf:
        H.append(f"<h2>性能（{_esc('，'.join(perf.get('days_counted', [])))}．{_esc(perf['generated'])}）</h2><table><tr><th></th><th>会話</th><th>応答</th><th>重み付きトークン</th><th>キャッシュの効き</th><th>実働 h</th></tr>")
        for k, n in (("main", "主管"), ("sub", "内部エージェント")):
            x = perf[k]; H.append(f"<tr><td>{n}</td><td>{x['sessions']}</td><td>{x['turns']:,}</td><td>{x['weighted']:,}</td><td>{x['cache_hit']}</td><td>{x['busy_h']}</td></tr>")
        H.append("</table><h3>警告</h3><ul>" + "".join(f"<li class='warn'>{_esc(f)}</li>" for f in perf["flags"]) + ("" if perf["flags"] else "<li class='ok'>なし</li>") + "</ul>")
        H.append("<h3>重い主管の会話</h3><table><tr><th>会話</th><th>場所</th><th>応答</th><th>重み付き</th><th>文脈の最大</th><th>目安超え</th><th>道具</th></tr>")
        for x in perf["top_main"]:
            H.append(f"<tr><td>{_esc(x['session'][:8])}</td><td>{_esc(os.path.basename(x['cwd'] or ''))}</td><td>{x['turns']}</td><td>{x['weighted']:,}</td><td>{x['ctx_max']:,}</td><td>{x['over_rot']}</td><td>{_esc(x.get('tools', ''))}</td></tr>")
        H.append("</table>")
    H.append("</body></html>")
    out = shared("dashboard.html"); write_atomic(out, "\n".join(H)); return out


def perf(days=1.0):  # 性能監査（env/perf_audit.py）を本体から呼び，結果を共有の perf/ に置いてダッシュボードを作り直す
    if not AROS_HOME: raise Refuse("本体の場所が分からない")
    pa = os.path.join(AROS_HOME, "env", "perf_audit.py"); outd = shared("perf")
    r = subprocess.run([sys.executable, "-X", "utf8", pa, "--days", str(days), "--out", outd, "--cache", os.path.join(outd, "cache.json")],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3600)
    if r.returncode: raise Refuse("性能監査が失敗：" + (r.stderr or "")[-500:])
    dashboard(); return r.stdout


# ---------- スレッドの交代（文脈が目安を超えたら，スレッド自身が新しい会話を開いて続きを渡す．headless は使わない） ----------
def open_uri(u):
    if os.environ.get("AROS_NO_OPEN"): return "（試験のため開かない）"
    if os.name == "nt": os.startfile(u)
    elif sys.platform == "darwin": subprocess.Popen(["open", u])
    else: subprocess.Popen(["xdg-open", u])
    return "開いた"


def rotate_file(path):  # AROS のテーマでない会話の交代：引継ぎのファイルを読ませる新しい会話を開く
    import urllib.parse
    path = os.path.abspath(path)
    if not os.path.isfile(path) or time.time() - os.path.getmtime(path) > 1800: raise Refuse("30 分以内に書いた引継ぎのファイルを指定する")
    prompt = f"前の会話は文脈が大きくなったため交代した．引継ぎ {path} を読み，作業フォルダ {os.getcwd()} で確認を挟まず次の一手に着手する．"
    tag = "交代票 " + hashlib.sha256((path + now()).encode()).hexdigest()[:8]; prompt += f"（{tag}）"
    t0 = time.time(); res = open_uri("vscode://anthropic.claude-code/open?prompt=" + urllib.parse.quote(prompt))
    if not handed_over(tag, t0): raise Refuse("交代は未成立（新しい会話が始まらない）．この会話で続け，次の区切りで再び試す")
    return res + "．新しい会話が始まった．この会話では以後作業しない"


def handed_over(marker, t0, wait=90):
    """交代先の会話が本当に始まったか：開いた後に，指示文を含む新しい記録が現れたかで確かめる（12/14：リモートデスクトップの切断中に開いても送信されなかった）"""
    if os.environ.get("AROS_NO_OPEN"): return True
    end = time.time() + wait
    while time.time() < end:
        for f in glob.glob(os.path.join(transcripts_root(), "*", "*.jsonl")):
            try:
                if os.path.getmtime(f) >= t0 and os.path.getctime(f) >= t0 - 5:
                    with open(f, encoding="utf-8", errors="replace") as h:
                        if marker in h.read(): return True  # 注入が長いと指示文は先頭から遠い（監査 0.4.0-3）
            except OSError: pass
        time.sleep(3)
    return False


def rotate(root, extra=""):
    import urllib.parse
    hp = os.path.join(root, "management", "HANDOFF.md")
    if not os.path.exists(hp) or time.time() - os.path.getmtime(hp) > 1800 or "- 次の一手：" not in open(hp, encoding="utf-8").read():
        raise Refuse("先に aros.py handoff で引継ぎを書く（30 分以内の引継ぎの項が要る）")
    prompt = (f"AROS テーマ「{jload(pj_path(root))['title']}」（{root}）の続き．このフォルダの CLAUDE.md・management/NOW.md・management/HANDOFF.md の最後の項を読み，"
              f"確認を挟まず次の一手に着手する．前の会話は文脈が大きくなったため交代した．{extra}").strip()
    tag = "交代票 " + hashlib.sha256((root + now()).encode()).hexdigest()[:8]; prompt += f"（{tag}）"
    u = "vscode://anthropic.claude-code/open?prompt=" + urllib.parse.quote(prompt)
    t0 = time.time(); res = open_uri(u); ok = handed_over(tag, t0)
    pj = jload(pj_path(root)); pj.setdefault("rotations", []).append([now(), res, "成立" if ok else "未成立"]); jsave(pj_path(root), pj)
    if not ok: raise Refuse("交代は未成立（新しい会話が 90 秒以内に始まらない．画面が切断中か，指示文が送信されていない）．この会話で作業を続け，次の区切りで再び rotate する")
    return res + "．新しい会話が始まった．この会話では以後作業しない．keep-running の印があれば外す"


# ---------- 最新版の自動配布 ----------
def _vt(v):
    try: return tuple(int(x) for x in str(v).split("."))
    except Exception: return (0,)


def body_version():
    p = os.path.join(AROS_HOME or "", "VERSION")
    return open(p, encoding="utf-8").read().strip() if AROS_HOME and os.path.exists(p) else None


def doctor(c, root, fix=False):
    """自己修復（R15）：壊れ・欠け・古さを検査し，--fix のとき安全なものだけ直す（既存のファイルは上書きしない）"""
    out = []
    ok = c.execute("pragma integrity_check").fetchone()[0]
    if ok != "ok": out.append(f"状態の DB が壊れている：{ok}（git の履歴から management/state.db を戻す）")
    tpl = os.path.join(AROS_HOME or "", "templates", "project")
    if AROS_HOME and os.path.isdir(tpl):
        for r_, _, fs in os.walk(tpl):
            for f in fs:
                rel = os.path.relpath(os.path.join(r_, f), tpl); d = os.path.join(root, rel)
                if not os.path.exists(d):
                    out.append(f"雛形のファイルが無い：{rel}" + ("（補った）" if fix else ""))
                    if fix: os.makedirs(os.path.dirname(d), exist_ok=True); shutil.copy2(os.path.join(r_, f), d)
    lim = (datetime.datetime.now() - datetime.timedelta(hours=STALE_HOURS)).isoformat()
    for r in c.execute("select id,owner,claimed from task where status='doing' and claimed < ?", (lim,)).fetchall():
        out.append(f"票 {r['id']} が {STALE_HOURS} 時間以上 doing（{r['owner']}）" + ("（ready に戻した）" if fix else ""))
        if fix: c.execute("update task set status='ready',owner=null,note=?,updated=? where id=? and status='doing'", ("doctor：放置の doing を戻した", now(), r["id"])); ev(c, r["id"], "doctor", "doing を ready に戻した")
    bv = body_version(); pv = jload(pj_path(root)).get("aros_version")
    if bv and _vt(bv) > _vt(pv):
        out.append(f"版が古い：{pv} < {bv}" + ("（更新した）" if fix else ""))
        if fix: upgrade_from_body(root)
    try: jload(os.path.join(root, "governance", "REQUIREMENTS.json")); jload(os.path.join(root, "knowledge", "LESSONS.json"))
    except Exception as e: out.append(f"台帳の JSON が読めない：{e}（git の履歴から戻す）")
    return out or ["問題なし"]


def upgrade_all():
    out = []
    for t in sdb().execute("select * from themes order by id"):
        try: o, n = upgrade(t["path"]); out.append(f"{t['id']}：{o} → {n}")
        except Exception as e: out.append(f"{t['id']}：失敗（{e}）")
    return out


def set_state(root, state, why=""):
    pj = jload(pj_path(root)); pj["state"] = state
    if state == "paused": pj["paused_at"] = now(); pj["paused_why"] = why
    pj.setdefault("state_log", []).append([now(), state, why]); jsave(pj_path(root), pj)


def paused(root): return jload(pj_path(root)).get("state") == "paused"


def commit_free_gb():  # 確保できる仮想記憶の余裕（Windows はコミット，Linux は MemAvailable＋空きスワップ．取れなければ None）．12/14 に上限へ達して会話が落ちたため
    if os.name != "nt":
        mi = _meminfo(); return (mi.get("MemAvailable", 0) + mi.get("SwapFree", 0)) / 2 ** 20 if mi.get("MemAvailable") else None
    try:
        import ctypes, ctypes.wintypes as W
        class MS(ctypes.Structure):
            _fields_ = [("l", W.DWORD), ("ld", W.DWORD)] + [(n, ctypes.c_ulonglong) for n in ("tp", "ap", "tf", "af", "tv", "av", "ae")]
        m = MS(); m.l = ctypes.sizeof(MS); ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)); return m.af / 2 ** 30
    except Exception: return None


def commit_total_gb():
    if os.name == "nt":
        try:
            import ctypes, ctypes.wintypes as W
            class MS(ctypes.Structure):
                _fields_ = [("l", W.DWORD), ("ld", W.DWORD)] + [(n, ctypes.c_ulonglong) for n in ("tp", "ap", "tf", "af", "tv", "av", "ae")]
            m = MS(); m.l = ctypes.sizeof(MS); ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)); return m.tf / 2 ** 30
        except Exception: return None
    mi = _meminfo(); return (mi.get("MemTotal", 0) + mi.get("SwapTotal", 0)) / 2 ** 20 if mi else None


def _meminfo():  # Linux の /proc/meminfo（kB）．他の OS では空
    try: return {l.split(":")[0]: int(l.split()[1]) for l in open("/proc/meminfo") if l.split()[1:] and l.split()[1].isdigit()}
    except Exception: return {}


def _min_commit_default():  # 下限は容量に比例（全体の 8 %，2〜4 GB）．小さい PC で常に拒否しない・大きい PC で甘くしない
    t = commit_total_gb()
    return 4.0 if not t else max(2.0, min(4.0, 0.08 * t))


MIN_COMMIT_GB = float(os.environ.get("AROS_MIN_COMMIT_GB") or CFG.get("min_commit_gb") or _min_commit_default())


def lease(res, limit, ttl_min, holder):
    cf = commit_free_gb()
    if res == "agents" and cf is not None and cf < MIN_COMMIT_GB:
        raise Refuse(f"PC のコミットの余裕 {cf:.1f} GB が {MIN_COMMIT_GB:g} GB 未満．内部エージェントを増やさず直列に処理する")
    try:
        limit = int(limit); ttl = float(ttl_min)
    except ValueError: raise Refuse("上限は整数，--ttl は分（数）で指定する")
    if limit < 1 or not (0 <= ttl <= 1440): raise Refuse("上限は 1 以上，--ttl は 0〜1440 分")
    c = sdb(); c.execute("begin immediate")
    try:
        c.execute("delete from leases where until<=?", (time_now(),))
        cur = list(c.execute("select holder from leases where res=?", (res,)))
        if len(cur) >= limit:
            c.execute("commit"); raise Refuse(f"資源 {res} は上限 {limit} に達している（貸出中 {len(cur)}：{[x['holder'] for x in cur]}）")
        tok = hashlib.sha256(f"{holder}{time_now()}{os.getpid()}".encode()).hexdigest()[:8]
        c.execute("insert into leases values(?,?,?,?)", (tok, res, holder, time_now() + 60 * ttl)); c.execute("commit")
    except Refuse: raise
    except BaseException:
        c.execute("rollback"); raise
    return tok


def release(res, tok):
    c = sdb()
    if c.execute("delete from leases where res=? and token=?", (res, tok)).rowcount == 0: raise Refuse("その札は貸出中に無い")


# ---------- 指示の取り込み・過去資産の目録・共通ライブラリへの還元 ----------
def directive(root, text):
    p = os.path.join(root, "governance", "USER_DIRECTIVES.md")
    lines = open(p, encoding="utf-8").read().replace("\r\n", "\n").split("\n") if os.path.exists(p) else ["# このテーマ限りのユーザーの指示（原文・日付・置換関係）"]
    lines.insert(1, f"- （{now()[:16]}）" + clean(text).replace("\r", "").replace("\n", " ／ "))  # 新しいものを先頭に．複数行は 1 項目に（監査 21）
    write_atomic(p, "\n".join(lines))


HASH_MAX_FILE = 50 * 2 ** 20; HASH_MAX_TOTAL = 2 * 2 ** 30
CLOUD_ONLY = 0x400000 | 0x40000 | 0x1000  # RECALL_ON_DATA_ACCESS・RECALL_ON_OPEN・OFFLINE（OneDrive 等のオンライン専用．読むとダウンロードが走る）


def inside(a, b):
    try: return os.path.commonpath([norm(a), norm(b)]) == norm(b)
    except ValueError: return False


def migrate(root, src):
    src = os.path.abspath(src)
    if not os.path.isdir(src): raise Refuse("元のフォルダが無い")
    if inside(root, src) or inside(src, root): raise Refuse("元とテーマが入れ子（別のフォルダを指定する）")  # 監査 5
    files = []; hashed = 0; skipped = 0
    for r, ds, fs in os.walk(src):
        ds[:] = [d for d in ds if d not in (".git", "__pycache__", "node_modules", ".venv") and not os.path.islink(os.path.join(r, d))
                 and not (hasattr(os.path, "isjunction") and os.path.isjunction(os.path.join(r, d)))]  # 循環を避ける（監査 6）
        for f in fs:
            q = os.path.join(r, f)
            try: st = os.stat(q, follow_symlinks=False)
            except OSError: continue
            h = None; cloud = bool(getattr(st, "st_file_attributes", 0) & CLOUD_ONLY)
            if not cloud and st.st_size <= HASH_MAX_FILE and hashed + st.st_size <= HASH_MAX_TOTAL:
                try:
                    hs = hashlib.sha256()
                    with open(q, "rb") as fh:
                        for blk in iter(lambda: fh.read(2 ** 20), b""): hs.update(blk)
                    h = hs.hexdigest(); hashed += st.st_size
                except OSError: pass
            else: skipped += 1
            files.append({"path": os.path.relpath(q, src).replace("\\", "/"), "bytes": st.st_size, "mtime": datetime.datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"), "sha256": h, "cloud_only": cloud})
    base = re.sub(r"[\\/:*?\"<>|]", "_", os.path.basename(src.rstrip("\\/")) or src[:1])
    name = f"{base}_{hashlib.sha256(norm(src).encode()).hexdigest()[:6]}"  # 同名の別フォルダで目録を上書きしない（監査 7）
    out = os.path.join(root, "archive", "sources", name + "_MANIFEST.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    jsave(out, {"source": src, "made": now(), "count": len(files), "bytes": sum(f["bytes"] for f in files), "hash_skipped": skipped, "files": files})
    k = os.path.join(root, "knowledge", "SOURCES.md")
    old = open(k, encoding="utf-8").read() if os.path.exists(k) else "# 過去の資産（元の場所は変えない．目録は archive/sources/）\n"
    if src not in old: old = old.rstrip("\n") + f"\n- {src}：{len(files)} ファイル（目録 archive/sources/{name}_MANIFEST.json，{now()[:10]}）\n"
    write_atomic(k, old)
    return out, len(files)


def promote(root, skill_dir):
    skill_dir = os.path.abspath(skill_dir)
    if not AROS_HOME: raise Refuse("本体の場所が分からない（~/.aros/config.json の home か環境変数 AROS_HOME）")
    lib = os.path.join(AROS_HOME, "library", "skills")
    if inside(skill_dir, lib): raise Refuse("共通ライブラリの中の技能は還元の元にできない")  # 監査 2
    if not os.path.isfile(os.path.join(skill_dir, "SKILL.md")): raise Refuse("SKILL.md の無いフォルダ")
    tests = sorted(glob.glob(os.path.join(skill_dir, "tests", "*.py")))
    if not tests: raise Refuse("tests/*.py が無い（回帰試験の無い技能は還元しない）")
    name = os.path.basename(skill_dir); os.makedirs(lib, exist_ok=True)
    stage = tempfile.mkdtemp(prefix=".promote_", dir=lib); new = os.path.join(stage, name); work = None
    try:
        shutil.copytree(skill_dir, new, ignore=shutil.ignore_patterns("__pycache__"))
        work = tempfile.mkdtemp(prefix="aros_promote_test_"); wcopy = os.path.join(work, name)
        shutil.copytree(new, wcopy)  # 試験は別の写しで走らせ，生成物を還元物に混ぜない（監査 3）
        for t in tests:
            try:
                r = subprocess.run([sys.executable, "-X", "utf8", os.path.join(wcopy, "tests", os.path.basename(t))], cwd=wcopy,
                                   capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
            except subprocess.TimeoutExpired: raise Refuse(f"試験 {os.path.basename(t)} が 600 s で終わらない")
            if r.returncode != 0: raise Refuse(f"試験 {os.path.basename(t)} が不合格：{(r.stdout + r.stderr)[-300:]}")
        shutil.rmtree(work, ignore_errors=True)
        dst = os.path.join(lib, name); old = dst + ".old"
        if os.path.exists(old): shutil.rmtree(old)
        if os.path.exists(dst): os.replace(dst, old)  # 旧版は退避してから入れ替える
        os.replace(new, dst)
        if os.path.exists(old): shutil.rmtree(old)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        if work: shutil.rmtree(work, ignore_errors=True)  # 不合格・時間切れでも消す（Codex 21）
    pv = os.path.join(AROS_HOME, "library", "PROVENANCE.json"); P = jload(pv) if os.path.exists(pv) else {}
    P[name] = {"from_theme": jload(pj_path(root)).get("theme_id"), "from": skill_dir, "at": now(), "tests": [os.path.basename(t) for t in tests]}; jsave(pv, P)
    return dst


# ---------- 新しいテーマ・更新 ----------
def git_setup(target):
    try:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=target, capture_output=True, text=True)
        if top.returncode != 0:
            subprocess.run(["git", "init", "-q"], cwd=target, check=True); top_dir = target
        else: top_dir = top.stdout.strip()
        if "onedrive" in os.path.abspath(top_dir).lower():  # OneDrive の削除確認の多発を防ぐ（rules-drive）．既存の倉庫にも入れる
            for k, v in (("gc.auto", "0"), ("gc.autoPackLimit", "0"), ("maintenance.auto", "false")):
                subprocess.run(["git", "config", k, v], cwd=top_dir, check=True)
        return top_dir
    except (OSError, subprocess.CalledProcessError) as e:
        return f"git の設定に失敗：{e}"


def init(target, title):
    tpl = os.path.join(HERE, "templates", "project")
    if not os.path.isdir(tpl): raise Refuse(f"雛形が無い．init は本体（{AROS_HOME}/aros.py）から実行する")
    target = os.path.abspath(target)
    if os.path.exists(pj_path(target)): raise Refuse("既に AROS のテーマ")
    kept = []
    for rel in ("management/NOW.md", ".aros/aros.py"):  # 雛形に無いが AROS が書くファイル：既存なら退避する（Codex 5）
        q = os.path.join(target, rel)
        if os.path.exists(q): shutil.move(q, q + ".pre_aros"); kept.append(rel + "（.pre_aros に退避）")
    for r, _, fs in os.walk(tpl):
        for f in fs:
            s = os.path.join(r, f); rel = os.path.relpath(s, tpl); d = os.path.join(target, rel)
            os.makedirs(os.path.dirname(d), exist_ok=True)
            if os.path.exists(d): d += ".aros_template"; kept.append(rel.replace("\\", "/"))  # 既存のファイルは上書きしない（監査 A8）
            shutil.copy2(s, d)
    os.makedirs(os.path.join(target, ".aros"), exist_ok=True)
    shutil.copy2(os.path.join(HERE, "aros.py"), os.path.join(target, ".aros", "aros.py"))
    ch = os.path.join(target, "governance", "CHARTER.md")
    if "governance/CHARTER.md" not in kept:
        write_atomic(ch, open(ch, encoding="utf-8").read().replace("{{TITLE}}", title))
    ver = open(os.path.join(HERE, "VERSION"), encoding="utf-8").read().strip()
    tid = "T" + datetime.date.today().strftime("%Y%m%d") + "-" + hashlib.sha256((target + now()).encode()).hexdigest()[:6]
    jsave(pj_path(target), {"theme_id": tid, "title": title, "aros_version": ver, "created": now(), "charter_sha256": sha_norm(ch), "kept_existing": kept, "state": "active"})
    try: register(target)
    except Exception as e: print(f"警告：共通の台帳に登録できない（{e}）．後で aros.py register を実行する", file=sys.stderr)
    jsave(os.path.join(target, ".aros", "requirements_approved.json"), req_core(target))
    c = db(target); write_now(c, target)
    if "CLAUDE.md" in kept: print("警告：既存の CLAUDE.md を残した．開始時に状況を読むよう，その末尾に `@management/NOW.md` の 1 行を足す（CLAUDE.md.aros_template を参照）", file=sys.stderr)
    return target, kept, git_setup(target)


# ---------- 導入先の環境の検出（汎用版：PC・契約・道具が人ごとに違っても，使えるもので最良の構成を選ぶ） ----------
def _ver(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
        return (r.stdout or r.stderr).strip().splitlines()[0] if r.returncode == 0 and (r.stdout or r.stderr).strip() else None
    except Exception: return None


def _which(n):
    p = shutil.which(n); return p.replace("\\", "/") if p else None


def _vtuple(v):
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", v or ""); return tuple(map(int, m.groups())) if m else None


def detect(chatgpt=None):
    claude = _ver([_which("claude"), "--version"]) if _which("claude") else None
    codex = _ver([_which("codex"), "--version"]) if _which("codex") else None
    tot, free = commit_total_gb(), commit_free_gb()
    cv = _vtuple(claude)
    arc_ok = bool(cv and cv >= (2, 1, 121))  # PostToolUse で出力を置き換えられる版（公式の文書）
    arc_have = bool(_which("onecomp-arc-hook") or os.path.isdir(os.path.join(os.path.expanduser("~"), ".onecomp-arc")))
    agents = 1 if free is None else max(1, min(4, int((free - MIN_COMMIT_GB) // 2.5)))  # 内部エージェント 1 つ約 2.5 GB（12/14 の実測の相場）
    rv = ["verifier（Claude Code の内部エージェント．経緯を渡さない独立監査．常に使う）"]
    if codex: rv.append("Codex（codex exec を読み取り専用で．別の系統のモデルによる査読）")
    cg = chatgpt or CFG.get("chatgpt") or "unknown"
    if cg in ("plus", "pro", "team"): rv.append(f"ChatGPT {cg}（成果物の ZIP を人が渡す査読．自動の画面操作はしない）")
    elif cg == "free": rv.append("ChatGPT free（短い文書だけ．上限が小さいので主の査読にしない）")
    return {"os": f"{sys.platform}", "python": sys.version.split()[0], "cpu": os.cpu_count(),
            "commit_total_gb": round(tot, 1) if tot else None, "commit_free_gb": round(free, 1) if free else None,
            "git": _ver(["git", "--version"]) if _which("git") else None, "gh": bool(_which("gh")),
            "claude_code": claude, "codex": codex, "chatgpt": cg,
            "recommend": {"min_commit_gb": round(MIN_COMMIT_GB, 1), "max_parallel_agents": agents,
                          "arc": "導入済み" if arc_have and arc_ok else ("可（env/arc_setup.py install．出力 8,000 字超の置き換え）" if arc_ok else "不可（Claude Code 2.1.121 以上が要る）"),
                          "reviewers": rv,
                          "headless": "使わない（ユーザーが開いたスレッドだけで作業する）"}}


def hook_entries(home):
    py = sys.executable.replace("\\", "/"); mg = os.path.join(home, "env", "mem_guard.py").replace("\\", "/")
    cg = os.path.join(home, "env", "ctx_guard.py").replace("\\", "/")
    # UserPromptSubmit：発言ごとに 1 回（道具ごとの起動の費用を避ける）
    return {"UserPromptSubmit": {"hooks": [{"type": "command", "command": f'"{py}" -I -S "{cg}"', "timeout": 15}]}, "PreToolUse": {"matcher": "^(Agent|Task)$", "hooks": [{"type": "command", "command": f'"{py}" -I -S "{mg}" agent', "timeout": 30}]},
            "SessionStart": {"hooks": [{"type": "command", "command": f'"{py}" -I -S "{mg}" start', "timeout": 30}]}}


def apply_hooks(home):  # メモリの見張りを利用者の settings.json に足す．先に複製を取り，既にあれば足さない
    sp = os.path.join(os.path.expanduser("~"), ".claude", "settings.json")
    d = jload(sp) if os.path.exists(sp) else {}; m0 = os.path.getmtime(sp) if os.path.exists(sp) else None
    added = []; bkp = None
    for ev_, ent in hook_entries(home).items():
        L = d.setdefault("hooks", {}).setdefault(ev_, [])
        mark = "ctx_guard.py" if ev_ == "UserPromptSubmit" else "mem_guard.py"
        if any(mark in h.get("command", "") for e in L for h in e.get("hooks", [])): continue
        L.append(ent); added.append(ev_)
    if added:
        if m0 and os.path.getmtime(sp) != m0: raise Refuse("settings.json が読み込みの後に変わった．やり直す")
        if m0:  # 変更するときだけ複製を取る
            bk = os.path.join(os.path.dirname(CONFIG_PATH), "backup"); os.makedirs(bk, exist_ok=True)
            shutil.copy2(sp, os.path.join(bk, "settings_" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + ".json"))
        os.makedirs(os.path.dirname(sp), exist_ok=True); jsave(sp, d)
    return added


def setup(a):
    cg = a[a.index("--chatgpt") + 1] if "--chatgpt" in a and a.index("--chatgpt") + 1 < len(a) else None
    if cg and cg not in ("none", "free", "plus", "pro", "team", "unknown"): raise Refuse("--chatgpt は none|free|plus|pro|team")
    info = detect(cg)
    if not IS_BODY and not CFG.get("home"): raise Refuse("setup は本体（templates/ のある aros.py）から実行する")
    c = dict(CFG)
    if IS_BODY: c.setdefault("home", HERE.replace("\\", "/")); c.setdefault("shared", SHARED.replace("\\", "/"))
    if cg: c["chatgpt"] = cg
    c["detected"] = {k: v for k, v in info.items() if k != "recommend"}; c["recommend"] = info["recommend"]; c["setup_at"] = now()
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True); jsave(CONFIG_PATH, c)
    out = ["導入先の環境：" + json.dumps(c["detected"], ensure_ascii=False), "推奨の構成：" + json.dumps(info["recommend"], ensure_ascii=False), f"保存：{CONFIG_PATH}"]
    if not info["claude_code"]: out.append("注意：Claude Code が見つからない．AROS の帳簿は使えるが，テーマのスレッドは Claude Code で開く")
    if "--apply-hooks" in a: out.append(f"settings.json に足した hook：{apply_hooks(c['home']) or 'なし（既にある）'}")
    else: out.append("メモリの見張り（内部エージェントの起動を余裕の不足で止める）と文脈の見張り（目安を超えたら自分で交代させる）を入れるには --apply-hooks")
    return "\n".join(out)


def ensure_config():  # 設定の無い PC で init したとき，本体の場所を記録する（テーマの写しが本体を見つけるため）
    if not os.path.exists(CONFIG_PATH) and os.path.isdir(os.path.join(HERE, "templates", "project")):
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        jsave(CONFIG_PATH, {"home": HERE.replace("\\", "/"), "shared": SHARED.replace("\\", "/"), "setup_at": now()})


def upgrade_from_body(root):  # 構文を検査し，一時ファイルから原子的に入れ替え，旧版を .bak に残す（監査 0.4.0-2）
    import py_compile
    src = os.path.join(AROS_HOME, "aros.py"); dst = os.path.join(root, ".aros", "aros.py")
    py_compile.compile(src, cfile=os.path.join(tempfile.gettempdir(), "aros_check.pyc"), doraise=True)
    tmp = dst + ".new"; shutil.copy2(src, tmp)
    if os.path.exists(dst): shutil.copy2(dst, dst + ".bak")
    os.replace(tmp, dst)
    pj = jload(pj_path(root)); old = pj.get("aros_version"); pj["aros_version"] = body_version()
    pj.setdefault("upgrades", []).append([now(), old, pj["aros_version"], "自動"]); jsave(pj_path(root), pj)


def upgrade(root):
    dst = os.path.join(root, ".aros", "aros.py")
    if os.path.abspath(dst) == os.path.abspath(__file__): raise Refuse("upgrade は本体から実行する")
    shutil.copy2(os.path.join(HERE, "aros.py"), dst)
    pj = jload(pj_path(root)); old = pj.get("aros_version")
    pj["aros_version"] = open(os.path.join(HERE, "VERSION"), encoding="utf-8").read().strip()
    pj.setdefault("upgrades", []).append([now(), old, pj["aros_version"]]); jsave(pj_path(root), pj)
    return old, pj["aros_version"]


def session_start(stdin_text):
    try: j = json.loads(stdin_text or "{}")
    except Exception: j = {}
    root = root_of(j.get("cwd") or os.getcwd())
    if not root: return ""
    pinned = os.path.join(root, ".aros", "aros.py"); warn = ""
    if os.path.isfile(pinned) and os.path.abspath(pinned) != os.path.abspath(__file__):
        r = subprocess.run([sys.executable, "-X", "utf8", pinned, "session-start"], input=json.dumps(j), capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode == 0 and r.stdout.strip(): return r.stdout
        warn = f"[AROS 警告] テーマに固定した版 .aros/aros.py が失敗した（終了コード {r.returncode}：{(r.stderr or '')[-200:]}）．本体の版で表示する．`aros.py upgrade` を検討．\n"
    c = db(root); write_now(c, root)
    return warn + open(os.path.join(root, "management", "NOW.md"), encoding="utf-8").read()


MUTATING = {"register", "pause", "resume", "directive", "migrate", "add", "next", "start", "done", "fail", "unstall", "handoff", "lesson", "approve", "now", "upgrade", "rotate", "doctor"}


def main(a):
    if not a or a[0] in ("-h", "--help"): print(__doc__); return 0
    if a[0] == "setup": print(setup(a)); return 0
    if a[0] == "init":
        ensure_config()
        if len(a) < 2: raise Refuse("init <フォルダ> --title <題>")
        t = a[a.index("--title") + 1] if "--title" in a and a.index("--title") + 1 < len(a) else os.path.basename(os.path.abspath(a[1]))
        tg, kept, g = init(a[1], t)
        print("作成：", tg); print("既存のため残したファイル（雛形は .aros_template）：", kept or "なし"); print("git：", g); return 0
    if a[0] == "session-start": sys.stdout.write(session_start(sys.stdin.read())); return 0
    if a[0] == "list": print("\n".join(list_themes()) or "登録なし"); return 0
    if a[0] == "dashboard": print("作成：", dashboard()); return 0
    if a[0] == "rotate-file":
        if len(a) < 2: raise Refuse("rotate-file <引継ぎのファイル>")
        print("交代：", rotate_file(a[1])); return 0
    if a[0] == "perf": print(perf(float(a[a.index("--days") + 1]) if "--days" in a else 1.0)); return 0
    if a[0] == "upgrade-all":
        if not IS_BODY: raise Refuse("upgrade-all は本体から実行する")
        print("\n".join(upgrade_all()) or "登録なし"); return 0
    if a[0] == "lease":
        if len(a) < 3: raise Refuse("lease <資源> <上限> [--ttl <分>]")
        ttl = a[a.index("--ttl") + 1] if "--ttl" in a else "120"
        print(lease(a[1], a[2], ttl, os.path.basename(os.getcwd()))); return 0
    if a[0] == "release":
        if len(a) < 3: raise Refuse("release <資源> <札>")
        release(a[1], a[2]); print("返却"); return 0
    proj = os.getcwd()
    if a[0] == "-p":
        i = 0
        if i + 1 >= len(a): raise Refuse("-p <フォルダ>")
        proj = a[i + 1]; a = a[:i] + a[i + 2:]
    if not a: raise Refuse("命令が無い")
    root = root_of(proj)
    if not root: raise Refuse("AROS のテーマのフォルダではない（aros.py init で作る）")
    bv = body_version(); pv = jload(pj_path(root)).get("aros_version")
    if not IS_BODY and bv and _vt(bv) > _vt(pv) and not os.environ.get("AROS_UPGRADED") and not os.environ.get("AROS_NO_AUTOUPGRADE"):
        upgrade_from_body(root)  # テーマの写しが古ければ本体の新しい版に自分で入れ替えて，同じ命令をやり直す（最新版の常時配布）
        print(f"AROS を {pv} → {bv} に自動で更新した", file=sys.stderr)
        r = subprocess.run([sys.executable, "-X", "utf8", os.path.join(root, ".aros", "aros.py")] + sys.argv[1:], env=dict(os.environ, AROS_UPGRADED="1"))
        return r.returncode
    c = db(root); cmd = a[0]; rc = 0
    need = {"directive": 2, "migrate": 2, "promote": 2, "add": 5, "start": 2, "done": 2, "fail": 3, "unstall": 3, "handoff": 4, "lesson": 6, "approve": 3}
    if cmd in need and len(a) < need[cmd]: raise Refuse(f"{cmd} の引数が足りない（使い方は aros.py --help）")
    if cmd == "add": print(add(c, root, a[1], a[2], a[3], a[4], a[5] if len(a) > 5 else ""))
    elif cmd in ("next", "start") and paused(root): raise Refuse("停止中のテーマ（resume で再開）")
    elif cmd == "next":
        r = claim(c, a[a.index("--claim") + 1]) if "--claim" in a and a.index("--claim") + 1 < len(a) else (ready(c) or [None])[0]
        print(json.dumps(dict(r), ensure_ascii=False) if r else "票なし")
    elif cmd == "start": start(c, a[1])
    elif cmd == "done": ok = done(c, root, a[1]); print("完了" if ok else "不合格"); rc = 0 if ok else 1
    elif cmd == "fail": fail(c, a[1], a[2])
    elif cmd == "unstall": unstall(c, a[1], a[2])
    elif cmd == "status":
        for r in c.execute("select id,priority,status,req_id,title,attempts,owner from task order by status,id"): print(tuple(r))
    elif cmd == "handoff": handoff(root, *a[1:5])
    elif cmd == "lesson": print(lesson(root, *a[1:6]))
    elif cmd == "check": p = check(c, root); print("\n".join(p) or "問題なし"); rc = 1 if p else 0
    elif cmd == "approve": print("承認を記録：", approve(root, a[1], a[2], a[a.index("--session") + 1] if "--session" in a and a.index("--session") + 1 < len(a) else None))
    elif cmd == "report": print(open(report(c, root), encoding="utf-8").read())
    elif cmd == "telemetry":
        for r in telemetry(c, root): print("種別・記録数・応答・ユーザーの発言・入力・出力・キャッシュ読み・キャッシュ書き：", tuple(r))
    elif cmd == "upgrade": print("更新：", upgrade(root))
    elif cmd == "doctor": print("\n".join(doctor(c, root, "--fix" in a)))
    elif cmd == "rotate": print("交代：", rotate(root, a[1] if len(a) > 1 else ""))
    elif cmd == "now": pass
    elif cmd == "register": print("登録：", register(root))
    elif cmd == "pause": set_state(root, "paused", a[1] if len(a) > 1 else ""); print("停止")
    elif cmd == "resume": set_state(root, "active"); print("再開")
    elif cmd == "directive": directive(root, a[1]); print("記録")
    elif cmd == "migrate": print("目録：", *migrate(root, a[1]))
    elif cmd == "promote": print("還元：", promote(root, a[1]))
    else: print(__doc__); return 2
    if cmd in MUTATING: write_now(c, root)
    return rc


if __name__ == "__main__":
    try: sys.exit(main(sys.argv[1:]))
    except Refuse as e:
        print("拒否：" + str(e), file=sys.stderr); sys.exit(2)
