"""AROS：テーマごとに写して使う自律研究開発の土台（LLM を使わない部分）．標準ライブラリだけで動く．
使い方（PY は Python 3.9 以上．最初に `PY -X utf8 aros.py setup` で導入先の環境を調べて ~/.aros/config.json を作る）
  PY -X utf8 aros.py setup [--chatgpt none|free|plus|pro|team] [--apply-hooks]  導入先の環境（OS・メモリ・Claude Code・Codex・git）を調べ，最良の構成を選んで保存
  PY -X utf8 aros.py init <フォルダ> --title <題>           テーマを作る．既存のファイルは残し，雛形は <名>.aros_template で置く
  PY -X utf8 aros.py [-p <フォルダ>] add <要求ID> <P0-4> <題> <完了判定のコマンド> [依存の票ID,..]
  PY -X utf8 aros.py [-p ..] next [--claim <所有者>]       次の票（--claim で原子的に取って doing にする）
  PY -X utf8 aros.py [-p ..] start <票> | done <票> | fail <票> <理由> | unstall <票> <理由> | supersede <票> <置き換え先の票> <理由> | status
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
STATE_DIR = os.environ.get("AROS_STATE_DIR") or os.path.join(os.path.expanduser("~"), ".aros")  # 会話ごとの状態（門の記録・交代票．試験で差し替える）
SHARED = os.environ.get("AROS_SHARED") or CFG.get("shared") or os.path.join(os.path.expanduser("~"), ".aros", "shared")  # 全テーマ共通の台帳（倉庫の外）
DEF_SOFT, DEF_HARD_RATIO = 120000, 4 / 3  # env/ctx_guard.py の limits() と同じ（evals が一致を確かめる．査読 C03）
MAX_UNSTALL = 2  # 同じ票の再開の上限（査読 I03）
CALL_WINDOW = 60  # 門の呼び出しの記録から呼び出し元の会話を特定する窓（秒）
AGENTS_MAX_DEFAULT = 4  # 全テーマで同時に動かす内部エージェントの上限の既定（config の max_agents．査読 I08）


def ctx_limits():
    soft = int(os.environ.get("AROS_ROTATE_TOKENS") or CFG.get("rotate_tokens") or DEF_SOFT)
    hard = int(os.environ.get("AROS_BLOCK_TOKENS") or CFG.get("block_tokens") or round(soft * DEF_HARD_RATIO))
    return soft, max(hard, soft)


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


class locked:  # ファイルの排他（読む→変える→書くを 1 つの処理だけが行う．査読 I05・X08・S12）．固まった錠は 60 秒で破る
    def __init__(self, p, wait=30): self.lk = p + ".lock"; self.wait = wait
    def __enter__(self):
        end = time.time() + self.wait
        while True:
            try: self.fd = os.open(self.lk, os.O_CREAT | os.O_EXCL | os.O_WRONLY); os.write(self.fd, str(os.getpid()).encode()); return self
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(self.lk) > 60: os.remove(self.lk); continue
                except OSError: continue
                if time.time() > end: raise Refuse(f"{self.lk} の排他を {self.wait} 秒で取れない（他の処理が更新中）．やり直す")
                time.sleep(0.05)
    def __exit__(self, *e):
        os.close(self.fd)
        try: os.remove(self.lk)
        except OSError: pass


def jupdate(p, fn):  # 排他の中で読み，fn(o) で変え，書く．fn の返り値を返す
    with locked(p):
        o = jload(p); r = fn(o); jsave(p, o); return r


def _words(cmd):
    """シェルの命令を語に分ける：引用の中の空白を保ち，; & | を区切りにする（監査 V06-04）"""
    import shlex
    try: return shlex.split(re.sub(r"[;&|]", " ", cmd.replace("\\", "/")))
    except ValueError: return [x.strip("\"'") for x in cmd.split()]


def caller_session():
    """呼び出し元の会話 ID（票の所有者の照合に使う．査読 I02）．ctx_guard が aros.py を呼ぶシェルの命令を記録しているので，
    10 秒以内の記録のうち，この命令（argv）を含むものが 1 つだけなら，その会話．環境変数 AROS_SESSION が優先．特定できなければ None"""
    if os.environ.get("AROS_SESSION"): return os.environ["AROS_SESSION"]
    sub = sys.argv[1:3] if sys.argv[1:2] != ["-p"] else sys.argv[3:5]  # 命令と最初の引数（票の番号・交代票）を語の並びで照合する（監査 V05b-5）
    if not sub: return None
    hits = []
    for f in glob.glob(os.path.join(STATE_DIR, "calls", "*.json")):
        try:
            r = json.load(open(f, encoding="utf-8"))
            # 窓は 60 秒：負荷時は門の記録から本体の起動までに 10 秒を超え，交代の受領が会話を特定できず失敗した（12/15 R3fd4fdba）
            if time.time() - r.get("t", 0) >= CALL_WINDOW or "aros.py" not in r.get("cmd", ""): continue
            w = _words(r["cmd"])
            if any(w[i:i + len(sub)] == sub and w[i - 1].endswith("aros.py") or w[i:i + len(sub)] == sub and i >= 3 and w[i - 3].endswith("aros.py") and w[i - 2] == "-p" for i in range(1, len(w))): hits.append((r.get("t", 0), r["sid"], r.get("cwd")))
        except Exception: pass
    sids = {h[1] for h in hits}
    if len(sids) > 1:  # 別の会話が同じ命令を窓の中で呼んだ：作業フォルダで絞り，なお複数なら特定しない（監査 V06-01）
        cw = os.path.normcase(os.path.abspath(os.getcwd()))
        sids = {h[1] for h in hits if os.path.normcase(os.path.abspath(h[2] or "")) == cw}
    return next(iter(sids)) if len(sids) == 1 else None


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
    for col in ("owner", "claimed", "criteria", "watch", "done_fp", "evidence"):  # 評価基準・監視するファイルの指紋と合格の証拠（査読 Q04・Q05・Q07）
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


def fingerprint(root, paths):  # 相対パス → 改行に依らない sha256（無いものは "無い"）
    return {p: (sha_norm(os.path.join(root, p)) if os.path.isfile(os.path.join(root, p)) else "無い") for p in sorted(paths)}


def criteria_files(root, check):  # 完了判定の命令に現れる，テーマの中の実在のファイル（評価基準．査読 Q07・S02）
    out = set()
    for tok in re.findall(r"[\w./\\:-]+\.(?:py|sh|ps1|js|cjs|json|txt|md|csv)", check or ""):
        p = os.path.normpath(os.path.join(root, tok)) if not os.path.isabs(tok) else os.path.normpath(tok)
        if os.path.isfile(p) and inside(p, root): out.add(os.path.relpath(p, root).replace("\\", "/"))
    return out


def watched(root, globs):
    fs = set()
    for g in globs:
        for p in glob.glob(os.path.join(root, g), recursive=True):
            if os.path.isfile(p): fs.add(os.path.relpath(p, root).replace("\\", "/"))
    return fs


# ---------- 作業票（状態機械：ready → doing → done →（監視するファイルが変われば）stale → ready，ready/doing → stalled → (unstall) → ready） ----------
def add(c, root, req_id, pri, title, check, deps="", watch=""):
    if pri not in PRI: raise Refuse("優先度は P0–P4")
    if req_id not in reqs(root): raise Refuse(f"要求ID {req_id} が REQUIREMENTS.json に無い（目的に結び付かない作業は登録しない）")
    if TRIVIAL.match(check or ""): raise Refuse("完了判定が自明（空・exit 0・true）．合否を本当に判定するコマンドにする")
    ds = []
    for x in deps.split(","):
        if not x.strip(): continue
        ds.append(get(c, x.strip())["id"])  # 不在の依存は拒否（既存の票にしか依存できないので循環は生じない）
    crit = fingerprint(root, criteria_files(root, check)); wg = [g.strip() for g in watch.split(",") if g.strip()]
    i = c.execute("insert into task(req_id,title,priority,done_check,depends,updated,criteria,watch) values(?,?,?,?,?,?,?,?)",
                  (req_id, title, pri, check, json.dumps(ds), now(), json.dumps(crit, ensure_ascii=False), json.dumps(wg, ensure_ascii=False))).lastrowid
    ev(c, i, "add", json.dumps({"criteria": crit, "watch": wg}, ensure_ascii=False)); return i


def deps_state(c, r, st=None):
    st = st if st is not None else {x[0]: x[1] for x in c.execute("select id,status from task")}
    ds = json.loads(r["depends"])
    return [d for d in ds if st.get(d) != "done"], [d for d in ds if st.get(d) in (None, "stalled")]


def ready(c):  # 優先度が先，同じ優先度なら着手中が先（P0 の新しい票は着手中の P4 に割り込む．査読 P04）
    st = {x[0]: x[1] for x in c.execute("select id,status from task")}
    rs = [r for r in c.execute("select * from task where status in ('ready','doing')") if not deps_state(c, r, st)[0]]
    return sorted(rs, key=lambda r: (PRI[r["priority"]], r["status"] != "doing", r["id"]))


def blocked(c):
    st = {x[0]: x[1] for x in c.execute("select id,status from task")}
    return [(r, deps_state(c, r, st)[1]) for r in c.execute("select * from task where status='ready'") if deps_state(c, r, st)[1]]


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


def start(c, i, owner=None):  # 状態の確認と更新を 1 つの条件つき更新で行う（査読 I01）
    r = get(c, i)
    if deps_state(c, r)[0]: raise Refuse(f"票 {r['id']} の依存が未完了：{deps_state(c, r)[0]}")
    cur = c.execute("update task set status='doing',owner=?,claimed=?,updated=? where id=? and status='ready'", (owner, now(), now(), r["id"]))
    if cur.rowcount != 1: raise Refuse(f"票 {r['id']} は {get(c, i)['status']}．start できるのは ready だけ")
    ev(c, r["id"], "start", owner or "")


def own_check(r, caller, force):  # 所有者の照合（査読 I02）．呼び出し元が特定でき，所有者と違えば拒否（--force "<理由>" で記録して通す）
    if r["owner"] and caller and r["owner"] != caller and not force:
        raise Refuse(f"票 {r['id']} の所有者は {r['owner'][:8]}（呼び出し元 {caller[:8]}）．他の会話の票は完了・失敗にしない（理由があれば --force \"<理由>\"）")


def done(c, root, i, caller=None, force=""):
    r = get(c, i)
    if r["status"] not in ("ready", "doing", "stale"): raise Refuse(f"票 {r['id']} は {r['status']}．done にできるのは ready・doing・stale だけ")
    own_check(r, caller, force)
    if deps_state(c, r)[0]: raise Refuse(f"票 {r['id']} の依存が未完了：{deps_state(c, r)[0]}（依存を飛ばした完了を記録しない）")
    crit = json.loads(r["criteria"] or "{}")
    if crit and fingerprint(root, crit) != crit:
        bad = [k for k, v in fingerprint(root, crit).items() if v != crit[k]]
        raise Refuse(f"票 {r['id']} の評価基準のファイル {bad} が登録の後に変わった．基準を変えて合格させない：変更が正当なら `criteria-reset {r['id']} \"<理由>\"` で記録してから done（記録は報告に出る）")
    try:
        p = subprocess.run(r["done_check"], shell=True, capture_output=True, text=True, cwd=root,
                           encoding="utf-8", errors="replace", timeout=600)  # 日本語の cp932 の出力でも落ちない（監査 A2）
        rc, out = p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        rc, out = -1, "完了判定が 600 秒で終わらない"
    if rc == 0:
        fp = json.dumps(fingerprint(root, watched(root, json.loads(r["watch"] or "[]"))), ensure_ascii=False)
        evd = json.dumps({"t": now(), "out_sha": hashlib.sha256(out.encode()).hexdigest()[:16], "out_tail": out[-400:], "by": caller, "force": force}, ensure_ascii=False)
        cur = c.execute("update task set status='done',updated=?,done_fp=?,evidence=? where id=? and status=? and attempts=?", (now(), fp, evd, r["id"], r["status"], r["attempts"]))
        if cur.rowcount != 1: raise Refuse(f"票 {r['id']} の状態が判定の間に他の処理で変わった．status で確かめてやり直す")
        ev(c, r["id"], "done", evd); return True
    fail(c, r["id"], f"完了判定が不合格（終了コード {rc}）: " + out[-300:], caller, force); return False


def criteria_reset(c, root, i, why):
    r = get(c, i)
    if not why.strip(): raise Refuse("理由が要る")
    crit = fingerprint(root, json.loads(r["criteria"] or "{}"))
    c.execute("update task set criteria=?,updated=? where id=?", (json.dumps(crit, ensure_ascii=False), now(), r["id"])); ev(c, r["id"], "criteria-reset", why)


def stale_scan(c, root):  # 合格の後に監視するファイルが変わった票を stale に戻す（査読 Q05）
    out = []
    for r in c.execute("select * from task where status='done' and watch is not null and watch!='[]'").fetchall():
        fp = json.dumps(fingerprint(root, watched(root, json.loads(r["watch"]))), ensure_ascii=False)
        if fp != r["done_fp"]:
            c.execute("update task set status='stale',updated=? where id=? and status='done'", (now(), r["id"])); ev(c, r["id"], "stale", "監視するファイルが合格の後に変わった"); out.append(r["id"])
    return out


def fail(c, i, why, caller=None, force=""):
    r = get(c, i)
    if r["status"] not in ("ready", "doing", "stale"): raise Refuse(f"票 {r['id']} は {r['status']}．fail にできるのは ready・doing・stale だけ")
    own_check(r, caller, force)
    a = r["attempts"] + 1
    st = "stalled" if a >= r["max_attempts"] else "ready"
    cur = c.execute("update task set attempts=?,status=?,note=?,owner=null,updated=? where id=? and status=? and attempts=?", (a, st, why, now(), r["id"], r["status"], r["attempts"]))
    if cur.rowcount != 1: raise Refuse(f"票 {r['id']} の状態が他の処理で変わった．status で確かめてやり直す")
    ev(c, r["id"], "stalled" if st == "stalled" else "fail", why)


def supersede(c, i, j, why):
    """完了判定が仮（exit 1 など）・誤りの票を，正しい判定を持つ同じ要求の票へ置き換える．元の票は superseded にし，
    元の票に依存する票の依存を新しい票へ付け替える．元の失敗の記録は消さない（check の停滞の集計に残る：置き換えで停滞を隠さない）．"""
    r, n = get(c, i), get(c, j)
    if not why.strip(): raise Refuse("置き換えの理由が要る")
    if r["id"] == n["id"]: raise Refuse("同じ票には置き換えられない")
    if r["status"] not in ("ready", "doing", "stale", "stalled"): raise Refuse(f"票 {r['id']} は {r['status']}．置き換えられるのは ready・doing・stale・stalled だけ")
    if n["status"] == "superseded": raise Refuse(f"置き換え先の票 {n['id']} 自体が置き換え済み")
    if n["req_id"] != r["req_id"]: raise Refuse(f"置き換え先は同じ要求の票にする（{r['req_id']} と {n['req_id']}）")
    if r["id"] in json.loads(n["depends"]): raise Refuse(f"置き換え先の票 {n['id']} が元の票に依存している")
    cur = c.execute("update task set status='superseded',owner=null,note=?,updated=? where id=? and status=?", (f"→#{n['id']}：{why}", now(), r["id"], r["status"]))
    if cur.rowcount != 1: raise Refuse(f"票 {r['id']} の状態が他の処理で変わった．status で確かめてやり直す")
    for t in c.execute("select id,depends from task").fetchall():
        ds = json.loads(t["depends"])
        if r["id"] in ds: c.execute("update task set depends=?,updated=? where id=?", (json.dumps(sorted(set(n["id"] if d == r["id"] else d for d in ds))), now(), t["id"]))
    ev(c, r["id"], "superseded", f"→#{n['id']}：{why}")


def unstall(c, i, why):
    r = get(c, i)
    if r["status"] != "stalled": raise Refuse(f"票 {r['id']} は停滞していない")
    if not why.strip(): raise Refuse("再開の理由（何を変えたか）が要る")
    n = c.execute("select count(*) from log where task=? and event='unstall'", (r["id"],)).fetchone()[0]
    if n >= MAX_UNSTALL: raise Refuse(f"票 {r['id']} は既に {n} 回再開した（累積の上限 {MAX_UNSTALL}）．同じ票の再試行をやめ，要求・前提・評価指標の見直しを handoff に書いてから別の手法の票を作る")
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
    key = max(quote.split(), key=len)[:6]; ekey = json.dumps(key)[1:-1]; lim = datetime.datetime.now().timestamp() - days * 86400; base = transcripts_root()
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
                        if "交代票 R" in line or "（交代票" in line: continue  # 交代の指示文はエージェントが書く（承認の偽装の経路．監査 0.5-3）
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
    return {k: [v.get("text"), v.get("parent"), v.get("acceptance")] + ([v["acceptance_check"]] if v.get("acceptance_check") else []) for k, v in reqs(root).items()}  # 合格基準のコマンドも承認の対象（監査 0.5-5）


def target_sha(root, kind):
    if kind == "charter": return sha_norm(os.path.join(root, "governance", "CHARTER.md"))
    if kind == "requirements": return hashlib.sha256(json.dumps(req_core(root), ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    raise Refuse("承認の対象は charter か requirements")


def request_approval(root, kind):
    """承認の依頼（査読 S03・S04）：対象の今の指紋に結び付いた依頼番号を作る．ユーザーがその番号を含めて承認と書いた発言だけを証拠にする"""
    sha = target_sha(root, kind); aid = "AP-" + hashlib.sha256(f"{kind}{sha}{now()}".encode()).hexdigest()[:6].upper()
    def f(pj):
        pj.setdefault("approval_requests", []).append({"id": aid, "kind": kind, "sha": sha, "t": now(), "ts": time.time()})
    jupdate(pj_path(root), f)
    return aid, sha


def approve(root, kind, quote, session=None):
    if kind not in ("charter", "requirements"): raise Refuse("approve の対象は charter か requirements")
    pj = jload(pj_path(root)); reqs_ = [r for r in pj.get("approval_requests", []) if r["kind"] == kind and r["id"] in quote]
    if not reqs_: raise Refuse(f"引用に承認の依頼番号が無い．先に `request-approval {kind}` で番号を作り，変更の要約とともにユーザーに示し，その番号を含む承認の発言（例：「AP-XXXXXX 承認」）を引用する")
    rq = reqs_[-1]
    if target_sha(root, kind) != rq["sha"]: raise Refuse(f"依頼 {rq['id']} の後に {kind} が変わった．依頼を作り直してユーザーに示す")
    if not re.search(r"(承認|了承|ok|OK|はい|それで|良い|よい|進めて)", quote): raise Refuse("引用に承認の意思の語（承認・了承・OK など）が無い")
    src = user_said(quote, root, session=session, after=rq["ts"] - 2)
    if not src: raise Refuse("その引用（依頼番号を含む）はユーザーの発言の記録に見つからない．承認はユーザーの発言の原文を引用して行う")
    def f(pj):
        if kind == "charter": pj["charter_sha256"] = rq["sha"]
        pj.setdefault("approvals", []).append({"t": now(), "kind": kind, "quote": quote, "source": src, "request": rq["id"], "sha": rq["sha"]})
        pj["approval_requests"] = [r for r in pj.get("approval_requests", []) if r["id"] != rq["id"]]
    if kind == "requirements": jsave(os.path.join(root, ".aros", "requirements_approved.json"), req_core(root))
    jupdate(pj_path(root), f)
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
    cmt = open(cm, encoding="utf-8", errors="replace").read() if os.path.exists(cm) else ""
    if cmt and "@management/NOW.md" not in cmt:
        probs.append("CLAUDE.md が management/NOW.md を読み込んでいない（開始時に状況が読まれない）．末尾に `@management/NOW.md` を足す")
    ud = os.path.join(root, "governance", "USER_DIRECTIVES.md")
    if cmt and os.path.exists(ud) and "@governance/USER_DIRECTIVES.md" not in cmt:
        probs.append("CLAUDE.md がユーザーの指示の全文（@governance/USER_DIRECTIVES.md）を読み込んでいない（指示が切り捨てられる．`doctor --fix` で足す）")
    if os.path.exists(ud) and os.path.getsize(ud) > 24000:
        probs.append(f"ユーザーの指示（USER_DIRECTIVES.md）が {os.path.getsize(ud):,} バイト．置き換えられた古い指示を「（置換済み）」の節へ移して統合する（全文は毎回読まれる）")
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
    for rq, n in c.execute("select t.req_id,count(*) from log l join task t on t.id=l.task where l.event in ('fail','stalled') and t.status!='done' group by t.req_id"):
        if n >= 6: probs.append(f"要求 {rq} で票をまたいだ失敗が累積 {n} 回：票の付け替えで反復の上限を逃れない．要求・前提・評価指標を見直す（査読 P06）")
    for r in c.execute("select id,title from task where status='stale'"): probs.append(f"票 {r['id']}（{r['title'][:30]}）は合格の後に監視するファイルが変わった（stale）．done で判定をやり直す")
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
    def f(L):
        i = f"LESSON-{len(L['lessons']) + 1:03d}"
        L["lessons"].append({"id": i, "date": now(), "category": cat, "observed_failure": obs, "root_cause": cause,
                             "principle": principle, "enforcement": enforce, "test": "", "status": "candidate"})
        return i
    return jupdate(os.path.join(root, "knowledge", "LESSONS.json"), f)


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
            m = (o.get("message") or {}).get("content")  # 発言の定義は env/perf_audit.py の is_prompt と同じ（査読 M11）
            if isinstance(m, str) or (isinstance(m, list) and any(isinstance(x, dict) and x.get("type") == "text" for x in m) and not any(isinstance(x, dict) and x.get("type") == "tool_result" for x in m)): prompts += 1
        msg = o.get("message") or {}
        if o.get("type") == "assistant" and msg.get("usage"):
            per[msg.get("id") or o.get("requestId") or o.get("uuid") or str(hash(line))] = msg["usage"]  # 同じ id の行は最後の値を採る（perf_audit と同じ．査読 M04・M05）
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
    ctx = last_context(root); soft, hard = ctx_limits()
    if ctx and ctx >= soft:
        m += [f"## セッションの交代（直近の文脈 {ctx:,} トークン ≥ 目安 {soft:,}．{hard:,} を超えると門が交代以外の道具を拒否する）",
              "- ユーザーに頼まず自分で交代する：今の小さな区切りで `aros.py handoff` を書き，`aros.py rotate` で新しい会話を開く．新しい会話が `takeover` で受領すると，この会話の道具は門が拒否する．", ""]
    m += ["## 次の作業票（確認を挟まず上から着手する）"]
    if rs: m += [f"- #{r['id']} {r['priority']} {r['req_id']} {r['title']}（{r['status']}．完了判定：`{r['done_check']}`）" for r in rs]
    elif bl or st: m += ["- 着手できる票なし：下の停滞・阻まれた票の解消が先"]
    else: m += ["- 票なし：governance/CHARTER.md と REQUIREMENTS.json から票を作る"]
    if st: m += ["", "## 停滞中の票（同じ手を繰り返さず，見直しの階層を上げる．再開は unstall <票> <何を変えたか>）"] + [f"- #{r[0]} {r[1]} {r[2]}：{r[3]}" for r in st]
    if bl: m += ["", "## 阻まれた票"] + [f"- #{r['id']} {r['title']}：依存 {b} が停滞・不在" for r, b in bl]
    if probs: m += ["", "## 要対処（他の作業より先に）"] + ["- " + p for p in probs]
    if les: m += ["", "## 承認済みの教訓（必ず守る）"] + [f"- {l['id']}：{l['principle']}" for l in les]
    h = head(os.path.join(root, "knowledge", "STRATEGY.md"), 1500)  # ユーザーの指示は CLAUDE.md が全文を読み込む（切り捨てない．査読 K07）
    if h.count("\n") >= 1: m += ["", "## 現在の戦略（knowledge/STRATEGY.md の冒頭 1500 字．全文はそのファイル）", h]
    m += ["", "## 前回の引継ぎ", last_handoff(root) or "なし"]
    write_atomic(os.path.join(root, "management", "NOW.md"), "\n".join(m) + "\n")
    try: dashboard()  # 状態が変わるたびに全テーマの表を作り直す（読むだけ．失敗しても作業は止めない）
    except Exception: pass


# ---------- 報告（正式な状態から即時に作る） ----------
def report(c, root):
    pj = jload(pj_path(root)); T = list(c.execute("select * from task order by id"))
    rows = []
    for k, v in reqs(root).items():
        ts = [t for t in T if t["req_id"] == k and t["status"] != "superseded"]  # 置き換え済みの票は数えない
        s = "票なし" if not ts else "停滞あり" if any(t["status"] == "stalled" for t in ts) else "票は全て完了" if all(t["status"] == "done" for t in ts) else f"進行中（完了 {sum(t['status']=='done' for t in ts)}/{len(ts)}）"
        ac = v.get("acceptance_check")  # 要求そのものの合格（票の完了とは別．査読 P08・Q03）
        if ac:
            try: rc = subprocess.run(ac, shell=True, cwd=root, capture_output=True, timeout=600).returncode
            except subprocess.TimeoutExpired: rc = "時間切れ"
            a_s = "要求の合格基準：合格" if rc == 0 else f"要求の合格基準：不合格（{rc}）"
        else: a_s = "要求の合格基準のコマンドなし（票が全て完了しても要求の達成は未検証）"
        rows.append(f"- {k} {v.get('text','')[:40]}：{s}．{a_s}")
    def _forced(d):
        try: return bool(json.loads(d or "{}").get("force"))
        except Exception: return False
    rows += ["", "### 基準の変更・強制の記録（査読 Q07．監査で確かめる）"] + ([f"- 票 {r[0]} {r[1]}：{r[2][:120]}" for r in c.execute("select task,event,detail from log where event in ('criteria-reset','done')") if r[1] == "criteria-reset" or _forced(r[2])] or ["- なし"])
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
                x = (ready(q) or [None])[0]  # 依存と優先度を反映した次の票（査読 I12）
                row["next"] = f"#{x['id']} {x['title']}" if x else "なし"
                dur = list(q.execute("select min(case when event in ('start','claim') then t end),max(case when event='done' then t end) from log group by task having count(case when event='done' then 1 end)>0 and count(case when event in ('start','claim') then 1 end)>0"))
                row["done_h"] = round(sum((datetime.datetime.fromisoformat(b) - datetime.datetime.fromisoformat(a)).total_seconds() for a, b in dur if a and b and b > a) / 3600, 1) if dur else 0  # 票ごとに最初の着手から最後の完了まで（二重計上・claim の取りこぼしを直す．H05・I13）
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


ROT_D = os.path.join(STATE_DIR, "rotations")


def _rotation(root, prompt_head, extra=""):
    """交代票を置いて新しい会話を開き，交代先が `takeover <票>` で受領するまで待つ（査読 A03〜A05）．
    受領の前は，交代先の道具は門（env/ctx_guard.py）が読み取りと takeover 以外を拒否し，受領の後は交代元の道具を拒否する"""
    import urllib.parse
    frm = caller_session()
    if not frm and not os.environ.get("AROS_NO_OPEN"): raise Refuse("呼び出し元の会話を特定できない（文脈と交代の門 env/ctx_guard.py が PreToolUse に無い）．`aros.py setup --apply-hooks` を先に行う")
    tag = "R" + hashlib.sha256(f"{root}{now()}{os.getpid()}".encode()).hexdigest()[:8]
    me = os.path.join(root, ".aros", "aros.py") if root and os.path.isfile(os.path.join(root, ".aros", "aros.py")) else os.path.abspath(__file__)
    rec = {"tag": tag, "from": frm, "root": root, "t": time.time(), "status": "pending", "aros": me.replace("\\", "/")}
    os.makedirs(ROT_D, exist_ok=True); rp = os.path.join(ROT_D, tag + ".json"); jsave(rp, rec)
    for q in glob.glob(os.path.join(ROT_D, "*.json")):  # 門が毎回読む票を減らす：失効は 1 日，受領は 8 日で消す（監査 V06-10）
        try:
            o = jload(q); a = time.time() - max(o.get("t", 0), o.get("accepted_t", 0))
            if (o.get("status") == "expired" and a > 86400) or (o.get("status") == "accepted" and a > 8 * 86400): os.remove(q)
        except Exception: pass
    prompt = (f"{prompt_head}最初に `python -X utf8 \"{rec['aros']}\" takeover {tag}` を実行して引継ぎを受領する（受領まで他の道具は拒否される）．{extra}（交代票 {tag}）").strip()
    try:
        ok_, fmsg = focus_folder(root)
        if not ok_:  # 別テーマの窓に指示文を入れない（監査 V07-4）
            with locked(rp):
                r = jload(rp); r["status"] = "expired"; r["expired_t"] = time.time(); r["why"] = fmsg; jsave(rp, r)
            raise Refuse(f"交代は未成立（{fmsg}）．交代票は失効させた．この会話で続け，次の区切りで再び rotate する")
        res = fmsg + "．" + open_uri("vscode://anthropic.claude-code/open?prompt=" + urllib.parse.quote(prompt))
        res += "．" + autosend(tag, folder=root)
    finally: gui_release()
    # 交代先の起動と読み込みに約 100 秒（12/15 実測）．全体（窓の切替・送信を含む）を予算 AROS_ROTATE_TOTAL（既定 340 秒）に収め，
    # 呼び出しの Bash の timeout 360000 より前に失効の処理まで終える（監査 V07-5）
    wait = float(os.environ.get("AROS_ROTATE_WAIT", "300"))
    end = min(time.time() + wait, rec["t"] + float(os.environ.get("AROS_ROTATE_TOTAL", "340"))); wait = end - rec["t"]
    while time.time() < end:
        r = jload(rp)
        if r.get("status") == "accepted": return tag, r
        time.sleep(2)
    with locked(rp):
        r = jload(rp)
        if r.get("status") == "accepted": return tag, r  # 期限の直前の受領を失効で上書きしない（監査 0.5-7）
        r["status"] = "expired"; r["expired_t"] = time.time(); jsave(rp, r)
    raise Refuse(f"交代は未成立（{wait:.0f} 秒以内に新しい会話が takeover で受領しない．画面の切断か，指示文が送信されていない）．交代票は失効させた．この会話で続け，次の区切りで再び rotate する")


def focus_folder(root):
    """URI は前面の VS Code の窓で新しい会話を開く（12/15：交代先が別テーマのフォルダで開き，別テーマの CLAUDE.md を読んだ）．
    先に `code <テーマのフォルダ>` でそのフォルダの窓を前面にする（開いていなければ新しい窓）．テーマが無い交代・試験では何もしない"""
    """返り値 (前面にできたか, 説明)．画面の錠（gui_lock）を取り，autosend の後に gui_release で放す（監査 V07-7）"""
    if not root or os.environ.get("AROS_NO_OPEN"): return True, "窓は今のまま"
    if not gui_acquire("AROS 交代の窓の切替と送信", minutes=5): return False, f"画面は {jload(_gui_lk()).get('owner')} が使用中"
    import shutil
    exe = shutil.which("code") or shutil.which("code.cmd")
    if not exe: return False, "code コマンドが無く，テーマのフォルダの窓を前面にできない"
    name = os.path.basename(root.rstrip("/\\"))
    try: had = os.name == "nt" and _has_window(name)
    except Exception: had = False
    try: subprocess.run([exe, root], timeout=30, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e: return False, f"窓の切替に失敗（{e}）"
    if os.name != "nt": time.sleep(float(os.environ.get("AROS_FOCUS_WAIT", "8"))); return True, "テーマのフォルダの窓を開いた（前面の確認なし）"
    # 12/15：新しい窓は 8 秒では読み込みが終わらず URI が届かなかった．前面の題名にフォルダ名が出るまで待ち，新しい窓なら拡張の起動を待つ
    end = time.time() + float(os.environ.get("AROS_FOCUS_TIMEOUT", "90"))
    while time.time() < end:
        t = _fg_title()
        if "Visual Studio Code" in t and _title_has(t, name): break
        time.sleep(0.5)
    else: return False, f"窓「{name}」が {os.environ.get('AROS_FOCUS_TIMEOUT', '90')} 秒で前面に来ない"
    time.sleep(float(os.environ.get("AROS_FOCUS_SETTLE", "2" if had else "25")))
    return True, "テーマのフォルダの窓を前面にした" + ("" if had else "（新しい窓．拡張の起動を待った）")


def _gui_lk(): return CFG.get("gui_lock") or os.path.join(STATE_DIR, "gui_lock.json")


def gui_acquire(purpose, minutes=5):
    """画面の錠を取る．他の会話の期限内なら False．自分のものは期限を延ばす"""
    me = caller_session() or "aros"; lk = _gui_lk()
    with locked(lk):
        try:
            j = jload(lk)
            if j.get("owner") not in (None, me) and datetime.datetime.fromisoformat(j.get("until", "2000-01-01")) > datetime.datetime.now(): return False
        except Exception: pass
        jsave(lk, {"owner": me, "purpose": purpose, "until": (datetime.datetime.now() + datetime.timedelta(minutes=minutes)).isoformat(timespec="seconds")})
    return True


def gui_release():
    """自分の錠だけを消す（他の会話が取り直した錠は消さない．監査 V07-7）"""
    me = caller_session() or "aros"; lk = _gui_lk()
    try:
        with locked(lk):
            if os.path.exists(lk) and jload(lk).get("owner") == me: os.remove(lk)
    except Exception: pass


def _title_has(t, name):
    """VS Code の題名「[●] … - <フォルダ名>[ (Workspace)] - Visual Studio Code[ [管理者]]」のフォルダ名の欄と一致するか
    （部分一致で AROS2 を AROS と取らない）．フォルダ名に「 - 」を含むときは連続する欄の結合でも照合する"""
    s = [x.strip().lstrip("● ").strip() for x in t.split(" - ")]
    cand = {x for x in s} | {x[:-len(" (Workspace)")] for x in s if x.endswith(" (Workspace)")}
    cand |= {" - ".join(s[i:k]) for i in range(len(s)) for k in range(i + 2, len(s) + 1)}
    return name in cand


def _has_window(name):
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32; found = []
    P = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    u.EnumWindows.argtypes = [P, wintypes.LPARAM]; u.IsWindowVisible.argtypes = [wintypes.HWND]
    u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    def cb(h, _):
        if u.IsWindowVisible(h):
            b = ctypes.create_unicode_buffer(512); u.GetWindowTextW(h, b, 512)
            if "Visual Studio Code" in b.value and _title_has(b.value, name): found.append(h)
        return True
    u.EnumWindows(P(cb), 0)
    return bool(found)


def _last_call(sid):
    """会話の最後の道具の呼び出しの時刻：主管の .n と内部エージェントの .alive の新しい方（監査 V06-03）"""
    ts = [os.path.getmtime(p) for p in (os.path.join(STATE_DIR, "ctx_guard", f"{sid}{e}") for e in (".n", ".alive")) if sid and os.path.exists(p)]
    return max(ts) if ts else 0.0


def _fg_title():
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32; u.GetForegroundWindow.restype = wintypes.HWND; u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    h = u.GetForegroundWindow(); b = ctypes.create_unicode_buffer(512); u.GetWindowTextW(h, b, 512); return b.value


def autosend(tag, wait=20, folder=None):
    """URI は指示文を新しいタブの入力欄に入れるだけで送信しない（12/15 実測）．前面が Claude Code のタブになったら Enter を送る．
    画面の排他（config の gui_lock，既定 ~/.aros/gui_lock.json）が他の会話の期限内なら送らない．Windows 以外・試験では何もしない"""
    if os.environ.get("AROS_NO_OPEN") or os.name != "nt" or CFG.get("rotate_autosend") is False: return "送信は手動"
    import ctypes
    if not gui_acquire(f"AROS 交代 {tag} の送信", minutes=2): return f"画面は {jload(_gui_lk()).get('owner')} が使用中のため送信しない"
    try:
        end = time.time() + wait
        while time.time() < end:
            t = _fg_title()
            if t.startswith("Claude Code") and "Visual Studio Code" in t and (not folder or _title_has(t, os.path.basename(folder.rstrip("/\\")))):  # 別テーマの窓に送らない（監査 V06-06）
                time.sleep(1.0)
                if _fg_title() != t: continue
                u = ctypes.windll.user32; u.keybd_event(0x0D, 0, 0, 0); u.keybd_event(0x0D, 0, 2, 0)
                return f"新しいタブ「{t[:40]}」で送信した"
            time.sleep(0.5)
        return "新しいタブが前面に来ないため送信しない"
    finally: gui_release()


def takeover(tag):
    """交代先の会話が引継ぎを受領する：交代票を accepted にし，交代元の作業を門が止める．目的・現状・引継ぎの要点を表示する"""
    rp = os.path.join(ROT_D, re.sub(r"[^A-Za-z0-9]", "", tag) + ".json")
    if not os.path.exists(rp): raise Refuse(f"交代票 {tag} が無い")
    me = caller_session()
    with locked(rp):
        r = jload(rp)
        lim = float(os.environ.get("AROS_ROTATE_WAIT", "300")) + 60
        stale = r.get("status") == "expired" or (r.get("status") == "pending" and time.time() - r.get("t", 0) > lim)  # 交代元の rotate が殺され pending のまま残った票も同じ扱い（監査 V06-02）
        late = stale and bool(r.get("from")) and _last_call(r.get("from")) <= r.get("expired_t", r.get("t", 0) + lim) + 1
        # 失効の後でも，交代元が失効から一度も道具を使っていなければ（止まったまま）受領する（12/15：送信が遅れ 6 時間後に届いた）
        if r.get("status") != "pending" and not late: raise Refuse(f"交代票 {tag} は {r.get('status')}（受領できるのは pending か，失効の後に交代元が動いていないものだけ）")
        if not me: raise Refuse("受領する会話を特定できない（門 env/ctx_guard.py が PreToolUse に無い）．`aros.py setup --apply-hooks` の後にやり直す")
        if me == r.get("from"): raise Refuse("交代元の会話は自分の交代票を受領できない")
        r.update(status="accepted", to=me, accepted_t=time.time(), late=late); jsave(rp, r)
    out = [f"受領：交代票 {tag}（交代元 {str(r.get('from'))[:8]} の道具は以後拒否される）"]
    if r.get("from"): out.append(spawn_archive(r["from"]))
    root = r.get("root")
    if root:
        def f(pj): pj.setdefault("rotations", []).append([now(), tag, str(r.get("from"))[:8], str(me)[:8], "成立"])
        jupdate(pj_path(root), f)
        c = db(root)
        if me: c.execute("update task set owner=? where status='doing' and owner=?", (me, r.get("from"))); ev(c, 0, "takeover", f"{tag} {r.get('from')}→{me}")
        write_now(c, root)
        out += ["", "## 目的（governance/CHARTER.md の冒頭）", head(os.path.join(root, "governance", "CHARTER.md"), 1200), "", open(os.path.join(root, "management", "NOW.md"), encoding="utf-8").read()]
    return "\n".join(out)


UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def _accepted_from(sid):
    for q in glob.glob(os.path.join(ROT_D, "*.json")):
        try:
            if jload(q).get("from") == sid and jload(q).get("status") == "accepted": return True
        except Exception: pass
    return False


def archive_session(sid, idle=180.0, timeout=3600.0):
    """交代元の会話を VS Code の Claude Code の一覧でアーカイブする．拡張は <記録の親>/<会話 ID>/archived.json（{"archived": true, "at": 時刻}）を読み，
    その時刻より後に記録へ書き込みが無ければ一覧から隠す．したがって記録が idle 秒だけ静止してから書き，書いた後に書き込みが入れば書き直す
    （12/15 LESSON-006：手で起動する前提で閉じ残った）．受領済みの交代票の交代元だけを対象にする（監査 V09-2：誤った会話を隠さない）"""
    sid = str(sid).lower()
    if not UUID_RE.match(sid): return f"アーカイブしない：会話 ID の形でない（{sid[:40]}）"
    if not _accepted_from(sid): return f"アーカイブしない：{sid[:8]} を交代元とする受領済みの交代票が無い"
    js = glob.glob(os.path.join(transcripts_root(), "*", sid + ".jsonl"))
    if len(js) != 1: return f"アーカイブしない：記録が {len(js)} 件（{sid[:8]}）"
    end = time.time() + timeout; af = os.path.join(os.path.dirname(js[0]), sid, "archived.json"); wrote = 0.0
    while time.time() < end:
        q = time.time() - os.path.getmtime(js[0])
        if q < idle: time.sleep(min(10, idle - q + 0.1)); continue
        if wrote and os.path.getmtime(js[0]) <= wrote: return f"アーカイブした：{sid[:8]}"
        os.makedirs(os.path.dirname(af), exist_ok=True); wrote = time.time()
        jsave(af, {"archived": True, "at": datetime.datetime.now().astimezone().isoformat(timespec="milliseconds")})
        time.sleep(min(idle, max(0.0, end - time.time())))  # 書いた後に交代元が最後の報告を書けば，静止を待って書き直す（監査 V09-3）
    return f"アーカイブした：{sid[:8]}" if wrote and os.path.getmtime(js[0]) <= wrote else f"アーカイブしない：記録が静止しない（{sid[:8]}）"


def spawn_archive(sid):
    """受領の時点で交代元のアーカイブ待ちを切り離して起動する（LLM の手順の記憶に頼らない．交代元の rotate が殺されても走る）"""
    if os.environ.get("AROS_NO_ARCHIVE"): return "（交代元のアーカイブは無効：AROS_NO_ARCHIVE）"
    if not UUID_RE.match(str(sid).lower()): return f"（交代元 {str(sid)[:20]} は会話 ID の形でないのでアーカイブしない）"
    base = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == "nt" else 0
    for fl in ((base | 0x01000000, base) if os.name == "nt" else (0,)):  # 0x01000000＝CREATE_BREAKAWAY_FROM_JOB：Bash のジョブの終了で殺されない（監査 V09-1）
        try:
            subprocess.Popen([sys.executable, "-X", "utf8", os.path.abspath(__file__), "archive-wait", str(sid)], creationflags=fl, start_new_session=(os.name != "nt"),
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
            return f"交代元 {str(sid)[:8]} は記録が静止した後に一覧からアーカイブする"
        except OSError as e: err = e
    return f"交代元のアーカイブの起動に失敗：{err}"


def rotate_file(path):  # AROS のテーマでない会話の交代
    path = os.path.abspath(path)
    if not os.path.isfile(path) or time.time() - os.path.getmtime(path) > 1800: raise Refuse("30 分以内に書いた引継ぎのファイルを指定する")
    tag, _ = _rotation(None, f"前の会話は文脈が大きくなったため交代した．引継ぎ {path} を読み，作業フォルダ {os.getcwd()} で確認を挟まず次の一手に着手する．")
    return f"成立（交代票 {tag}）．この会話の道具は以後拒否される．"


def rotate(root, extra=""):
    hp = os.path.join(root, "management", "HANDOFF.md")
    if not os.path.exists(hp) or time.time() - os.path.getmtime(hp) > 1800 or "- 次の一手：" not in open(hp, encoding="utf-8").read():
        raise Refuse("先に aros.py handoff で引継ぎを書く（30 分以内の引継ぎの項が要る）")
    head_ = (f"AROS テーマ「{jload(pj_path(root))['title']}」（{root}）の続き．前の会話は文脈が大きくなったため交代した．"
             f"このフォルダの CLAUDE.md・management/NOW.md・management/HANDOFF.md の最後の項を読み，確認を挟まず次の一手に着手する．")
    try: tag, r = _rotation(root, head_, extra)
    except Refuse:
        jupdate(pj_path(root), lambda pj: pj.setdefault("rotations", []).append([now(), "未成立"])); raise
    return f"成立（交代票 {tag}，交代先 {str(r.get('to'))[:8]}）．この会話の道具は以後拒否される．keep-running の印があれば外す"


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
    cm = os.path.join(root, "CLAUDE.md")
    if os.path.exists(cm) and os.path.exists(os.path.join(root, "governance", "USER_DIRECTIVES.md")) and "@governance/USER_DIRECTIVES.md" not in open(cm, encoding="utf-8").read():
        out.append("CLAUDE.md がユーザーの指示の全文を読み込んでいない" + ("（@governance/USER_DIRECTIVES.md を足した）" if fix else ""))
        if fix:
            t = open(cm, encoding="utf-8").read(); t = t.replace("@management/NOW.md", "@management/NOW.md\n@governance/USER_DIRECTIVES.md", 1) if "@management/NOW.md" in t else t + "\n@governance/USER_DIRECTIVES.md\n"
            write_atomic(cm, t)
    lim = (datetime.datetime.now() - datetime.timedelta(hours=STALE_HOURS)).isoformat()
    for r in c.execute("select id,owner,claimed from task where status='doing' and claimed < ?", (lim,)).fetchall():
        hb = os.path.join(STATE_DIR, "ctx_guard", f"{r['owner']}.n") if r["owner"] else ""
        if hb and os.path.exists(hb) and time.time() - os.path.getmtime(hb) < 1800:
            out.append(f"票 {r['id']} は {STALE_HOURS} 時間以上 doing だが所有者の会話は 30 分以内に動いている（長い作業として残す）"); continue  # 査読 I04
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
    def f(pj):
        pj["state"] = state
        if state == "paused": pj["paused_at"] = now(); pj["paused_why"] = why
        pj.setdefault("state_log", []).append([now(), state, why])
    jupdate(pj_path(root), f)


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
    cap = (CFG.get("lease_caps") or {}).get(res) or (int(CFG.get("max_agents") or AGENTS_MAX_DEFAULT) if res == "agents" else None)
    if cap: limit = min(limit, int(cap))  # 呼び出し側の値は設定の上限を超えられない（査読 I08）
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


GATES = ("ctx_guard.py", "mem_guard.py")  # 門：本体の作業ツリーでなく，回帰試験に合格した版の写し（~/.aros/env）を動かす（監査 A06）
GATE_D = os.path.join(STATE_DIR, "env")


def gate_shas(src_dir): return {g: sha_norm(os.path.join(src_dir, g)) for g in GATES}


def install_gates(src_dir, expect=None):
    """合格した版の門を GATE_D へ写す（監査 V05b）：expect（releases.json の指紋）と一致するものだけを，全件の構文を先に確かめてから .new に置き，
    まとめて置き換える．置き換えは読み中の衝突に備えて再試行し，途中で失敗したら旧版へ戻す．arc の門は arc_setup.py の担当なので触れない"""
    import py_compile
    if expect is not None and gate_shas(src_dir) != expect: raise Refuse("門の作業ツリーが試験した版と違う（試験の後に編集された）．release-check をやり直す")
    os.makedirs(GATE_D, exist_ok=True); bk = os.path.join(STATE_DIR, "backup", "env_" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f"))
    todo = [(os.path.join(src_dir, g), os.path.join(GATE_D, g)) for g in GATES]
    todo = [(s_, d) for s_, d in todo if not (os.path.exists(d) and open(s_, "rb").read() == open(d, "rb").read())]
    fd, cf = tempfile.mkstemp(suffix=".pyc"); os.close(fd)
    try:
        for s_, _ in todo: py_compile.compile(s_, cfile=cf, doraise=True)
    finally: os.remove(cf)
    for s_, d in todo: shutil.copy2(s_, d + ".new")
    done = []
    try:
        for s_, d in todo:
            if os.path.exists(d): os.makedirs(bk, exist_ok=True); shutil.copy2(d, os.path.join(bk, os.path.basename(d)))
            for k in range(40):
                try: os.replace(d + ".new", d); break
                except PermissionError:
                    if k == 39: raise
                    time.sleep(0.1)
            done.append(d)
    except Exception:  # 巻き戻しも一時ファイルから os.replace で原子的に，読み中の衝突は再試行する（監査 V06-05）
        bad = []
        for d in done:
            b_ = os.path.join(bk, os.path.basename(d))
            if not os.path.exists(b_): continue
            try:
                shutil.copy2(b_, d + ".old")
                for k in range(40):
                    try: os.replace(d + ".old", d); break
                    except PermissionError:
                        if k == 39: raise
                        time.sleep(0.1)
            except Exception: bad.append(d)
        for s_, d in todo:
            try: os.remove(d + ".new")
            except OSError: pass
        if bad: raise Refuse(f"門の更新に失敗し，巻き戻しも {bad} で失敗した．旧版は {bk} にある．手で戻す")
        raise
    return [d.replace("\\", "/") for d in done]


def hook_entries(home):
    """登録する hook：(event, 目印, 項目)．文脈と交代の門は全ての道具の前後（自律の作業中も効く．査読 C01・C02・X01）．
    門は GATE_D の写し（release-check の合格でだけ更新）を指す．作業ツリーの編集は全会話に即時には効かない（監査 A06）"""
    py = sys.executable.replace("\\", "/"); mg = os.path.join(GATE_D, "mem_guard.py").replace("\\", "/")
    cg = os.path.join(GATE_D, "ctx_guard.py").replace("\\", "/")
    # 写しが消えても全会話の道具を止めない（python は無いファイルで exit 2＝拒否になる．監査 V06-05）：ファイル名を保ったまま有無を確かめて実行する
    gate = {"type": "command", "command": f'"{py}" -I -S -c "import os,runpy,sys;p=sys.argv[1];os.path.isfile(p) and runpy.run_path(p,run_name=chr(95)*2+chr(109)+chr(97)+chr(105)+chr(110)+chr(95)*2)" "{cg}"', "timeout": 15}
    return [("PreToolUse", "ctx_guard.py", {"matcher": "", "hooks": [gate]}),  # 1 回の起動で測定・警告・拒否（道具ごとの費用を半分に）
            ("PreToolUse", "mem_guard.py", {"matcher": "^(Agent|Task)$", "hooks": [{"type": "command", "command": f'"{py}" -I -S "{mg}" agent', "timeout": 30}]}),
            ("SessionStart", "mem_guard.py", {"hooks": [{"type": "command", "command": f'"{py}" -I -S "{mg}" start', "timeout": 30}]})]


def apply_hooks(home):  # メモリの見張りを利用者の settings.json に足す．先に複製を取り，既にあれば足さない
    sp = os.path.join(os.path.expanduser("~"), ".claude", "settings.json")
    d = jload(sp) if os.path.exists(sp) else {}; m0 = os.path.getmtime(sp) if os.path.exists(sp) else None
    added = []; bkp = None
    if not all(os.path.exists(os.path.join(GATE_D, g)) for g in GATES):  # 門の写しが無ければ，合格した版からだけ作る
        if not (IS_BODY and release_ok()): raise Refuse(f"門の写し {GATE_D} が無く，本体の版 {body_version()} に回帰試験の合格の記録も無い．本体で `aros.py release-check` を先に行う")
        g = jload(shared("releases.json"))[body_version()].get("gates")
        if not g: raise Refuse(f"版 {body_version()} の合格の記録に門の指紋が無い（旧い記録）．本体で `aros.py release-check` をやり直す")  # 監査 V06-08
        install_gates(os.path.join(HERE, "env"), g)
    for ev_, mark, ent in hook_entries(home):
        L = d.setdefault("hooks", {}).setdefault(ev_, [])
        want = ent["hooks"][0]["command"]; tail = os.path.join(GATE_D, mark).replace("\\", "/")
        nm = lambda m: "" if m in (None, "", "*") else m  # "*" と空は同じ（監査 V05b-6）
        mine = [h for e in L for h in e.get("hooks", []) if re.search(r"[/\\\\]" + re.escape(mark) + r'"?(\s|$)', h.get("command", "")) and nm(e.get("matcher")) == nm(ent.get("matcher"))]
        if mine:  # 既にある：作業ツリー・~/.claude/hooks の門を指していれば写しへ移す（引数と python は保つ）
            for h in mine:
                c0 = h["command"]
                if tail not in c0.replace("\\", "/"):
                    c1 = re.sub(r'"[^"]*' + re.escape(mark) + '"', lambda _: f'"{tail}"', c0)
                    h["command"] = c1 if tail in c1 else want; added.append(f"{ev_}:{mark} を写しへ移した")
            continue
        L.append(ent); added.append(f"{ev_}:{mark}")
    up = d.get("hooks", {}).get("UserPromptSubmit", [])  # 0.4 の発言ごとの見張りは門に置き換えた（二重に測らない）
    for e in up:
        n0 = len(e.get("hooks", [])); e["hooks"] = [h for h in e.get("hooks", []) if "ctx_guard.py" not in h.get("command", "")]
        if len(e["hooks"]) != n0: added.append("UserPromptSubmit:ctx_guard を除いた")
    if "UserPromptSubmit" in d.get("hooks", {}): d["hooks"]["UserPromptSubmit"] = [e for e in up if e.get("hooks")]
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


def release_ok():
    """本体の今の aros.py が回帰試験に合格しているか（shared/releases.json の版と指紋が一致）．合格した版だけを配る（査読 E02）"""
    rp = shared("releases.json"); bv = body_version()
    if not AROS_HOME or not os.path.exists(rp): return False
    r = jload(rp).get(bv or "")
    return bool(r and r.get("ok") and r.get("sha") == sha_norm(os.path.join(AROS_HOME, "aros.py")))


def release_check():
    """本体の全ての回帰試験（evals/test_*.py）を走らせ，全て合格なら版と指紋を記録する（自動配布の門）"""
    if not IS_BODY: raise Refuse("release-check は本体から実行する")
    # 同時実行の排他（監査 V06-08）：試験は数分かかるため 60 秒で破る汎用の錠は使えない．2 時間より古い錠だけを破る
    lk = os.path.join(STATE_DIR, "release-check.lock"); os.makedirs(STATE_DIR, exist_ok=True)
    try:
        if time.time() - os.path.getmtime(lk) > 7200: os.remove(lk)
    except OSError: pass
    try: fd = os.open(lk, os.O_CREAT | os.O_EXCL | os.O_WRONLY); os.write(fd, str(os.getpid()).encode()); os.close(fd)
    except FileExistsError: raise Refuse(f"別の release-check が実行中（{lk}）．終わってからやり直す")
    try: return _release_check()
    finally:
        try: os.remove(lk)
        except OSError: pass


def _release_check():
    res, fails = {}, {}; sha0, g0 = sha_norm(os.path.join(HERE, "aros.py")), gate_shas(os.path.join(HERE, "env"))  # 試験する版の指紋（門も含む．監査 V05b-2）
    for t in sorted(glob.glob(os.path.join(HERE, "evals", "test_*.py"))):
        try:
            p = subprocess.run([sys.executable, "-X", "utf8", t], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800, cwd=HERE, env=dict(os.environ, AROS_NO_ARCHIVE="1")); res[os.path.basename(t)] = p.returncode
            if p.returncode:  # 時々落ちる試験の原因を後から特定できるよう，合格の行を除いた出力の末尾を残す（12/15 test_ops が 1 回だけ不合格で再現せず）
                fails[os.path.basename(t)] = "\n".join(l for l in (p.stdout + "\n" + p.stderr).splitlines() if l.strip() and not l.startswith("合格"))[-2000:]
        except subprocess.TimeoutExpired: res[os.path.basename(t)] = "時間切れ"
    ok = all(v == 0 for v in res.values()) and bool(res); bv = body_version()
    if fails: res["不合格の出力"] = fails  # 合否の判定の後に足す（判定に混ぜない）
    if ok and (sha_norm(os.path.join(HERE, "aros.py")), gate_shas(os.path.join(HERE, "env"))) != (sha0, g0): ok = False; res["試験中の編集"] = "aros.py か門が試験の間に変わった"
    if ok:
        try: res["門の写しを更新"] = install_gates(os.path.join(HERE, "env"), g0) or "変更なし"  # 合格した版だけが全会話の門になる（記録より先に写す．監査 V05b-3）
        except Exception as e: ok = False; res["門の写しの失敗"] = str(e)[:300]
    jupdate_create(shared("releases.json"), lambda o: o.__setitem__(bv, {"ok": ok, "sha": sha0, "gates": g0, "t": now(), "tests": res}))
    return ok, res


def jupdate_create(p, fn):
    if not os.path.exists(p): jsave(p, {})
    return jupdate(p, fn)


def upgrade_from_body(root):  # 回帰試験に合格した版だけを，一時ファイルから原子的に入れ替える．旧版は版ごとに残す（査読 E02・E05・E06）
    import py_compile
    if not release_ok(): raise Refuse(f"本体の版 {body_version()} は回帰試験の合格の記録が無い（本体で `aros.py release-check`）．配布しない")
    src = os.path.join(AROS_HOME, "aros.py"); dst = os.path.join(root, ".aros", "aros.py")
    py_compile.compile(src, cfile=os.path.join(tempfile.gettempdir(), "aros_check.pyc"), doraise=True)
    pv = jload(pj_path(root)).get("aros_version")
    if os.path.exists(dst):
        bk = os.path.join(root, ".aros", "backups"); os.makedirs(bk, exist_ok=True)
        shutil.copy2(dst, os.path.join(bk, f"aros_{pv}_{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}.py"))
    tmp = dst + ".new"; shutil.copy2(src, tmp); os.replace(tmp, dst)
    def f(pj): pj["aros_version"] = body_version(); pj.setdefault("upgrades", []).append([now(), pv, pj["aros_version"], "自動（試験合格の版）"])
    jupdate(pj_path(root), f)


def rollback(root):  # 直前の版へ戻し，自動の更新を止める（正常な構成への復元．査読 E05）
    bk = sorted(glob.glob(os.path.join(root, ".aros", "backups", "aros_*.py")), key=os.path.getmtime)
    if not bk: raise Refuse("戻す版が無い（.aros/backups/）")
    shutil.copy2(bk[-1], os.path.join(root, ".aros", "aros.py")); ver = os.path.basename(bk[-1]).split("_")[1]
    def f(pj): pj["aros_version"] = ver; pj["autoupgrade"] = False; pj.setdefault("upgrades", []).append([now(), "rollback", ver])
    jupdate(pj_path(root), f); return ver


def upgrade(root):  # 本体から明示に配る（試験の合格が要る）．自動の更新を止めていたテーマも再開する
    dst = os.path.join(root, ".aros", "aros.py")
    if os.path.abspath(dst) == os.path.abspath(__file__): raise Refuse("upgrade は本体から実行する")
    old = jload(pj_path(root)).get("aros_version"); upgrade_from_body(root)
    jupdate(pj_path(root), lambda pj: pj.__setitem__("autoupgrade", True))
    return old, body_version()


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


MUTATING = {"register", "pause", "resume", "directive", "migrate", "add", "next", "start", "done", "fail", "unstall", "handoff", "lesson", "approve", "now", "upgrade", "rotate", "doctor", "criteria-reset", "request-approval", "rollback"}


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
    if a[0] == "archive-wait":
        if len(a) < 2: raise Refuse("archive-wait <会話 ID> [静止の秒数]")
        try: idl = float(a[2]) if len(a) > 2 else 180.0
        except ValueError: raise Refuse("静止の秒数は数で指定する")
        print(archive_session(a[1], idl)); return 0
    if a[0] == "takeover":
        if len(a) < 2: raise Refuse("takeover <交代票>")
        print(takeover(a[1])); return 0
    if a[0] == "release-check":
        ok, res = release_check(); print(("合格：" if ok else "不合格：") + json.dumps(res, ensure_ascii=False)); return 0 if ok else 1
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
    if not IS_BODY and bv and _vt(bv) > _vt(pv) and not os.environ.get("AROS_UPGRADED") and not os.environ.get("AROS_NO_AUTOUPGRADE") and jload(pj_path(root)).get("autoupgrade", True) and release_ok():
        upgrade_from_body(root)  # テーマの写しが古ければ本体の新しい版に自分で入れ替えて，同じ命令をやり直す（最新版の常時配布）
        print(f"AROS を {pv} → {bv} に自動で更新した", file=sys.stderr)
        r = subprocess.run([sys.executable, "-X", "utf8", os.path.join(root, ".aros", "aros.py")] + sys.argv[1:], env=dict(os.environ, AROS_UPGRADED="1"))
        return r.returncode
    c = db(root); cmd = a[0]; rc = 0
    need = {"directive": 2, "migrate": 2, "promote": 2, "add": 5, "start": 2, "done": 2, "fail": 3, "unstall": 3, "handoff": 4, "lesson": 6, "approve": 3, "request-approval": 2, "criteria-reset": 3}
    named = {}
    for k in ("--watch", "--force", "--session", "--claim"):  # 名前つきの引数を位置の引数から除く
        if k in a:
            i = a.index(k)
            if i + 1 >= len(a): raise Refuse(f"{k} の値が無い")
            named[k] = a[i + 1]; a = a[:i] + a[i + 2:]
    caller = caller_session() if cmd in ("start", "done", "fail") else None
    if cmd in need and len(a) < need[cmd]: raise Refuse(f"{cmd} の引数が足りない（使い方は aros.py --help）")
    if cmd in ("check", "now", "done", "report", "status", "next") or cmd in MUTATING: stale_scan(c, root)
    if cmd == "add": print(add(c, root, a[1], a[2], a[3], a[4], a[5] if len(a) > 5 else "", named.get("--watch", "")))
    elif cmd in ("next", "start") and paused(root): raise Refuse("停止中のテーマ（resume で再開）")
    elif cmd == "next":
        r = claim(c, caller_session() or named["--claim"]) if "--claim" in named else (ready(c) or [None])[0]  # 所有者は会話 ID（監査 0.5-1）
        print(json.dumps(dict(r), ensure_ascii=False) if r else "票なし")
    elif cmd == "start": start(c, a[1], caller)
    elif cmd == "done": ok = done(c, root, a[1], caller, named.get("--force", "")); print("完了" if ok else "不合格"); rc = 0 if ok else 1
    elif cmd == "fail": fail(c, a[1], a[2], caller, named.get("--force", ""))
    elif cmd == "criteria-reset": criteria_reset(c, root, a[1], a[2]); print("記録")
    elif cmd == "request-approval":
        aid, sha = request_approval(root, a[1]); print(f"承認の依頼 {aid}（{a[1]} の指紋 {sha[:12]}）．変更の要約とともにユーザーに示し，「{aid} 承認」の発言を得たら `approve {a[1]} \"{aid} 承認\"`")
    elif cmd == "rollback": print("復元：", rollback(root), "（自動の更新を止めた．再開は本体から upgrade）")
    elif cmd == "unstall": unstall(c, a[1], a[2])
    elif cmd == "supersede": supersede(c, a[1], a[2], a[3])
    elif cmd == "status":
        for r in c.execute("select id,priority,status,req_id,title,attempts,owner from task order by status,id"): print(tuple(r))
    elif cmd == "handoff": handoff(root, *a[1:5])
    elif cmd == "lesson": print(lesson(root, *a[1:6]))
    elif cmd == "check": p = check(c, root); print("\n".join(p) or "問題なし"); rc = 1 if p else 0
    elif cmd == "approve": print("承認を記録：", approve(root, a[1], a[2], named.get("--session")))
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
