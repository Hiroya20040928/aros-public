"""AROS：テーマごとに写して使う自律研究開発の土台（LLM を使わない部分）．標準ライブラリだけで動く．
使い方（PY は Python 3.9 以上．最初に `PY -X utf8 aros.py setup` で導入先の環境を調べて ~/.aros/config.json を作る）
  PY -X utf8 aros.py setup [--chatgpt none|free|plus|pro|team] [--apply-hooks]  導入先の環境（OS・メモリ・Claude Code・Codex・git）を調べ，最良の構成を選んで保存
  PY -X utf8 aros.py init <フォルダ> --title <題>           テーマを作る．既存のファイルは残し，雛形は <名>.aros_template で置く
  PY -X utf8 aros.py [-p <フォルダ>] add <要求ID> <P0-4> <題> <完了判定のコマンド> [依存の票ID,..]
  PY -X utf8 aros.py [-p ..] next [--claim <所有者>]       次の票（--claim で原子的に取って doing にする）
  PY -X utf8 aros.py [-p ..] start <票> | done <票> | fail <票> <理由> | infeasible <票> <理由> | defer <票> <期日 ISO> <理由> | terminal | drift | unstall <票> <理由> | supersede <票> <置き換え先の票> <理由> | status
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
import sys, os, pathlib, json, sqlite3, subprocess, datetime, hashlib, shutil, glob, re, tempfile, time, itertools

def _sh(cmd):
    """完了判定・試験のコマンドを POSIX の sh で走らせる引数（Windows の cmd.exe は ' を引用と解さず && を手元で解すため．12/15）"""
    if sys.platform == "win32":
        for b in (r"C:\Program Files\Git\bin\bash.exe", shutil.which("bash") or ""):
            if b and os.path.exists(b) and "System32" not in b: return dict(args=[b, "-c", cmd], shell=False)
    return dict(args=cmd, shell=True)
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
    for i in range(40):  # Windows は読み手が開いている間の置き換えを拒否する（12/15：常駐の監視の引き継ぎが PermissionError で失敗）
        try: os.replace(tmp, path); return
        except PermissionError:
            if i == 39:
                try: os.remove(tmp)
                except OSError: pass
                raise
            time.sleep(0.05 * (1 + i % 5))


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
    for col in ("owner", "claimed", "criteria", "watch", "done_fp", "evidence", "until"):  # until：保留（deferred）の期日  # 評価基準・監視するファイルの指紋と合格の証拠（査読 Q04・Q05・Q07）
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


# ---------- 作業票（状態機械：ready → doing → done →（監視するファイルが変われば）stale → ready，ready/doing → stalled → (unstall) → ready，
#   → infeasible（実行不能．理由必須）→ (unstall) → ready，→ deferred（期日つきの保留）→（期日の到来で自動）→ ready） ----------
TERMINAL = {"done": "達成", "stalled": "停滞", "infeasible": "実行不能"}  # 票の終わり方の 3 区分（AT25）．superseded は置き換えで終わりでない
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
    return [d for d in ds if st.get(d) != "done"], [d for d in ds if st.get(d) in (None, "stalled", "infeasible")]


def wake(c):  # 期日の来た保留の票を ready に戻す
    for r in c.execute("select id,until from task where status='deferred' and until<=?", (now(),)).fetchall():
        if c.execute("update task set status='ready',updated=? where id=? and status='deferred'", (now(), r["id"])).rowcount: ev(c, r["id"], "wake", f"期日 {r['until']} が来た")


def ready(c):  # 優先度が先，同じ優先度なら着手中が先（P0 の新しい票は着手中の P4 に割り込む．査読 P04）
    wake(c); st = {x[0]: x[1] for x in c.execute("select id,status from task")}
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
        p = subprocess.run(**_sh(r["done_check"]), capture_output=True, text=True, cwd=root,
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


DRIFT_COMMITS = 3  # 着手中の票なしに続いてよい commit の数（管理の記録を除く）
DRIFT_RETRY = 4    # 同じ票の失敗・停滞・再開の累計の上限（max_attempts 2 の 2 倍）
DRIFT_STALE = 2    # 達成の後に stale へ戻った回数の上限（磨き込みの反復）


def drift(c, root):
    """目的からの逸脱（AT06）：要求に結び付かない作業・同じ票の過剰な再試行・達成後の過剰な精密化を検知する．
    検知は check の要対処に出し，drift 命令は終了コード 1 で止める．"""
    out = []
    if not c.execute("select count(*) from task where status='doing'").fetchone()[0]:
        last = c.execute("select max(t) from log where event in ('add','claim','start','done','fail','stalled','infeasible','defer','unstall','wake','superseded')").fetchone()[0]
        if last:
            try:
                g = subprocess.run(["git", "-C", root, "log", f"--since={last}", "--format=%cI %s", "--", ".", ":(exclude)management", ":(exclude).aros", ":(exclude)reports/STATUS_latest.md"],
                                   capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
                if g.returncode != 0 and "not a git repository" not in (g.stderr or ""):
                    out.append(f"逸脱の検知（票に結び付かない作業）が働かない：git の失敗 {(g.stderr or '').strip()[:80]}")
                ts = [x for x in (g.stdout.splitlines() if g.returncode == 0 else []) if x.strip()
                      and not re.search(r"票\s*\d+|監査|査読", x.split(" ", 1)[1] if " " in x else "")  # 票・監査に結び付けた commit は数えない（監査：done の直後の直しの誤検知）
                      and datetime.datetime.fromisoformat(x.split(" ", 1)[0]).astimezone().replace(tzinfo=None).isoformat(timespec="seconds") > last]
            except (OSError, subprocess.TimeoutExpired, ValueError): ts = []
            if len(ts) >= DRIFT_COMMITS:
                out.append(f"票に結び付かない作業：着手中の票が無いまま，最後の票の操作（{last}）の後に commit {len(ts)} 件．要求に結び付く票を add・start してから続ける")
    for r in c.execute("""select l.task,t.title,count(*) n from log l join task t on t.id=l.task where l.event in ('fail','stalled','unstall')
                          and t.status not in ('done','superseded','infeasible') group by l.task having n>=?""", (DRIFT_RETRY,)):
        out.append(f"過剰な再試行：票 {r[0]}（{r[1][:30]}）の失敗・停滞・再開が累計 {r[2]} 回．同じ票を繰り返さず，要求・前提・評価指標を見直して別の手法の票へ supersede する")
    for r in c.execute("select l.task,t.title,count(*) n from log l join task t on t.id=l.task where l.event='stale' and t.status='stale' group by l.task having n>=?", (DRIFT_STALE,)):
        out.append(f"過剰な精密化：票 {r[0]}（{r[1][:30]}）は達成の後の手直しで stale に {r[2]} 回戻った．完了判定を満たした成果の磨き込みを止め，次の要求の票へ進む（直す理由があれば要求に結び付く新しい票にする）")
    return out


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


def infeasible(c, i, why, caller=None, force=""):
    """実行不能：試して失敗したのではなく，外部の条件・前提の不成立で実行そのものができない票の終わり方．
    停滞（同じ手の失敗の繰り返し）と区別し，理由（何が妨げるか・解除の条件）を必須にする．"""
    r = get(c, i)
    if r["status"] not in ("ready", "doing", "stale", "stalled", "deferred"): raise Refuse(f"票 {r['id']} は {r['status']}．実行不能にできるのは ready・doing・stale・stalled・deferred だけ")
    own_check(r, caller, force)
    if len(why.strip()) < 10: raise Refuse("実行不能の理由（何が妨げるか・解除の条件）を 10 字以上で書く")
    cur = c.execute("update task set status='infeasible',owner=null,note=?,updated=? where id=? and status=?", (why, now(), r["id"], r["status"]))
    if cur.rowcount != 1: raise Refuse(f"票 {r['id']} の状態が他の処理で変わった．status で確かめてやり直す")
    ev(c, r["id"], "infeasible", why)


def defer(c, i, until, why, caller=None, force=""):
    """期日つきの保留：条件（データの窓・外部の待ち）がそろう期日まで次の票に出さない．期日が来ると ready に戻る．"""
    r = get(c, i)
    if r["status"] not in ("ready", "doing", "stale"): raise Refuse(f"票 {r['id']} は {r['status']}．保留にできるのは ready・doing・stale だけ（停滞は保留で隠さず unstall か supersede）")
    own_check(r, caller, force)
    try:
        u = datetime.datetime.fromisoformat(until)
        u = (u.astimezone().replace(tzinfo=None) if u.tzinfo else u).isoformat(timespec="seconds")  # now() は時差なしの手元の時刻
    except ValueError: raise Refuse(f"期日は ISO の日時（例 2026-12-21 か 2026-12-21T09:00）：{until}")
    if u <= now(): raise Refuse(f"期日 {u} が過ぎている")
    if not why.strip(): raise Refuse("保留の理由（何を待つか）が要る")
    cur = c.execute("update task set status='deferred',until=?,owner=null,note=?,updated=? where id=? and status=?", (u, "保留：" + why, now(), r["id"], r["status"]))
    if cur.rowcount != 1: raise Refuse(f"票 {r['id']} の状態が他の処理で変わった．status で確かめてやり直す")
    ev(c, r["id"], "defer", json.dumps({"until": u, "why": why}, ensure_ascii=False))


def terminal(c):  # 終わった票を達成・停滞・実行不能に分けた一覧と件数（達成は合格の証拠，他は理由を添える）
    rows = []
    for r in c.execute("select id,req_id,title,status,note,evidence,attempts from task where status in ('done','stalled','infeasible') order by id"):
        if r["status"] == "done":
            try: d = "合格の証拠 " + json.loads(r["evidence"] or "{}").get("out_sha", "なし")
            except Exception: d = "合格の証拠 読めない"
        else: d = (r["note"] or "理由なし")[:120] + (f"（失敗 {r['attempts']} 回）" if r["status"] == "stalled" else "")
        rows.append({"id": r["id"], "req": r["req_id"], "title": r["title"], "kind": TERMINAL[r["status"]], "detail": d})
    return {k: sum(x["kind"] == k for x in rows) for k in TERMINAL.values()}, rows


def supersede(c, i, j, why):
    """完了判定が仮（exit 1 など）・誤りの票を，正しい判定を持つ同じ要求の票へ置き換える．元の票は superseded にし，
    元の票に依存する票の依存を新しい票へ付け替える．元の失敗の記録は消さない（check の停滞の集計に残る：置き換えで停滞を隠さない）．"""
    r, n = get(c, i), get(c, j)
    if not why.strip(): raise Refuse("置き換えの理由が要る")
    if r["id"] == n["id"]: raise Refuse("同じ票には置き換えられない")
    if r["status"] not in ("ready", "doing", "stale", "stalled", "infeasible", "deferred"): raise Refuse(f"票 {r['id']} は {r['status']}．置き換えられるのは ready・doing・stale・stalled・infeasible・deferred だけ")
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
    if r["status"] == "deferred":  # 条件が期日より早くそろった：理由を記録して ready に戻す（再開の上限には数えない）
        if not why.strip(): raise Refuse("保留を解く理由（何がそろったか）が要る")
        if c.execute("update task set status='ready',note=?,updated=? where id=? and status='deferred'", ("保留を解除：" + why, now(), r["id"])).rowcount != 1:
            raise Refuse(f"票 {r['id']} の状態が他の処理で変わった．status で確かめてやり直す")
        ev(c, r["id"], "wake", "期日前の解除：" + why); return
    if r["status"] not in ("stalled", "infeasible"): raise Refuse(f"票 {r['id']} は停滞・実行不能・保留でない（{r['status']}）")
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
    probs += drift(c, root)
    for r in c.execute("select id,req_id,note from task where status='infeasible'"):
        probs.append(f"票 {r['id']}（要求 {r['req_id']}）は実行不能：{(r['note'] or '')[:60]}．要求・前提を見直し，代わりの票へ supersede するか，条件が整えば unstall")
    for r, bad in blocked(c): probs.append(f"票 {r['id']} は依存 {bad} が停滞・実行不能・不在のため永久に始まらない")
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
                try: bad = subprocess.run(**_sh(l["test"]), cwd=root, capture_output=True, timeout=300).returncode
                except subprocess.TimeoutExpired: bad = "時間切れ"
                if bad:
                    probs.append(f"教訓 {l['id']} の再発防止の試験が不合格（{l['principle'][:40]}）")
    probs += cfg_warnings()
    return probs


def cfg_warnings():
    """常駐の監視が見つけた設定の誤り（5 時間枠の閾値・rc_off）を要対処に出す．監視のログだけでは誰も読まず，停止が黙って無効のまま走る（監査 8a31c5b-中1）"""
    try: st = jload(ACCT_F) if os.path.exists(ACCT_F) else {}
    except Exception: return []
    out = []
    w = (st.get("quota") or {}).get("warn") if isinstance(st.get("quota"), dict) else None
    if w: out.append(f"設定の誤り：{w}")
    if st.get("rc_warn"): out.append(f"設定の誤り：{st['rc_warn']}")
    return out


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
    elif bl or st or c.execute("select count(*) from task where status='infeasible'").fetchone()[0]: m += ["- 着手できる票なし：停滞・実行不能・阻まれた票の解消（要対処を参照）が先"]
    elif c.execute("select count(*) from task where status='deferred'").fetchone()[0]: m += ["- 着手できる票なし：保留の票の期日を待つ間に，要求から新しい票を作る"]
    else: m += ["- 票なし：governance/CHARTER.md と REQUIREMENTS.json から票を作る"]
    if st: m += ["", "## 停滞中の票（同じ手を繰り返さず，見直しの階層を上げる．再開は unstall <票> <何を変えたか>）"] + [f"- #{r[0]} {r[1]} {r[2]}：{r[3]}" for r in st]
    df = list(c.execute("select id,req_id,title,until,note from task where status='deferred' order by until"))
    if df: m += ["", "## 保留中の票（期日が来ると自動で次の票に戻る）"] + [f"- #{r[0]} {r[1]} {r[2]}：{r[3]} まで．{r[4]}" for r in df]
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
        s = "票なし" if not ts else "実行不能あり" if any(t["status"] == "infeasible" for t in ts) else "停滞あり" if any(t["status"] == "stalled" for t in ts) else "票は全て完了" if all(t["status"] == "done" for t in ts) else f"進行中（完了 {sum(t['status']=='done' for t in ts)}/{len(ts)}）"
        ac = v.get("acceptance_check")  # 要求そのものの合格（票の完了とは別．査読 P08・Q03）
        if ac:
            try: rc = subprocess.run(**_sh(ac), cwd=root, capture_output=True, timeout=600).returncode
            except subprocess.TimeoutExpired: rc = "時間切れ"
            a_s = "要求の合格基準：合格" if rc == 0 else f"要求の合格基準：不合格（{rc}）"
        else: a_s = "要求の合格基準のコマンドなし（票が全て完了しても要求の達成は未検証）"
        rows.append(f"- {k} {v.get('text','')[:40]}：{s}．{a_s}")
    def _forced(d):
        try: return bool(json.loads(d or "{}").get("force"))
        except Exception: return False
    rows += ["", "### 基準の変更・強制の記録（査読 Q07．監査で確かめる）"] + ([f"- 票 {r[0]} {r[1]}：{r[2][:120]}" for r in c.execute("select task,event,detail from log where event in ('criteria-reset','done')") if r[1] == "criteria-reset" or _forced(r[2])] or ["- なし"])
    probs = check(c, root)
    if c.execute("select count(*) from sqlite_master where name='usage'").fetchone()[0] and not {"kind", "prompts"} <= {r[1] for r in c.execute("pragma table_info(usage)")}:
        telemetry(c, root)  # 古い版が作った usage 表（kind・prompts の列が無い）は作り直す．12/16 report が no such column: kind で落ちた
    u = {r[0]: r for r in c.execute("select kind,count(*),sum(prompts),sum(input)+sum(cache_read)+sum(cache_write),sum(output) from usage group by kind")} if c.execute("select count(*) from sqlite_master where name='usage'").fetchone()[0] else {}
    L = [f"# {pj['title']}：状況報告（{now()}，自動生成）", "", "## 1. 要求ごとの状態（票から算出）"] + rows + \
        ["", f"## 2. 作業票：達成 {sum(t['status']=='done' for t in T)}，進行・待ち {sum(t['status'] in ('ready','doing') for t in T)}，保留 {sum(t['status']=='deferred' for t in T)}，停滞 {sum(t['status']=='stalled' for t in T)}，実行不能 {sum(t['status']=='infeasible' for t in T)}"] + \
        [f"- #{x['id']} {x['kind']}：{x['title'][:40]}（{x['detail'][:80]}）" for x in terminal(c)[1] if x["kind"] != "達成"] + [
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
                x = q.execute("select id,title from task where status='ready' or (status='deferred' and until<=?) order by priority,id limit 1", (now(),)).fetchone(); q.close()
                if x: nxt = f"#{x['id']} {x['title']}"
            lh = (last_handoff(r) or "").split("\n")[0][:60]
            out.append(f"{t['id']} [{pj.get('state','active')}] {pj['title']}：次 {nxt}｜引継ぎ {lh or 'なし'}｜{r}")
        except Exception as e:  # 1 テーマの破損で一覧全体を落とさない
            out.append(f"{t['id']} {t['title']}：読めない（{type(e).__name__}: {e}）｜{r}")
    return out


# ---------- ダッシュボード（構想の原文「進捗確認：Web ダッシュボード」．決定論的に HTML を作る） ----------
def _esc(x): return str(x).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


DOC_EXT = (".pdf", ".pptx", ".docx", ".xlsx", ".md", ".html", ".svg", ".zip")  # 人が読む文書：全件を一覧にする
AUX_EXT = (".png", ".jpg", ".csv", ".txt", ".log", ".json", ".npz", ".npy", ".mat", ".step", ".stl")  # 図・数値・記録：置き場所ごとの件数とフォルダへのリンクにする（磁気の reports は png 70 件で一覧がかさむ．12/15）


def theme_docs(r, pj):
    """テーマが作った資料（既定は reports/．project.json の deliverables で置き場所を足せる）を返す（12/15 ユーザー：ダッシュボードで作成資料をすべて確かめたい）．
    戻り値：(文書の全件［新しい順．(mtime, 相対パス, 絶対パス, 大きさ)］, その他の置き場所ごとの集計［(相対フォルダ, 絶対フォルダ, 件数, 最新の mtime)］)"""
    docs, aux = [], {}
    for d in dict.fromkeys(["reports"] + list(pj.get("deliverables") or [])):
        top = os.path.join(r, d)
        for dp, dn, fn in os.walk(top):
            dn[:] = [x for x in dn if not x.startswith(".")]
            for f in fn:
                lf = f.lower()
                if f.startswith("."): continue
                p = os.path.join(dp, f)
                try: s = os.stat(p)
                except OSError: continue
                if lf.endswith(DOC_EXT): docs.append((s.st_mtime, os.path.relpath(p, r), p, s.st_size))
                elif lf.endswith(AUX_EXT):
                    k = os.path.relpath(dp, r); n, m = aux.get(k, (0, 0)); aux[k] = (n + 1, max(m, s.st_mtime))
    docs.sort(reverse=True)
    return docs, sorted(((k, os.path.join(r, k), n, m) for k, (n, m) in aux.items()), key=lambda x: -x[3])


def theme_rows():
    rows = []
    for t in sdb().execute("select * from themes order by id"):
        r = t["path"]; row = {"id": t["id"], "title": t["title"], "path": r}
        try:
            pj = jload(pj_path(r)); row["docs"] = theme_docs(r, pj); row.update(state=pj.get("state", "active"), ver=pj.get("aros_version"), rot=len(pj.get("rotations", [])), appr=len(pj.get("approvals", [])))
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
         f"<h1>AROS ダッシュボード</h1><p class='muted'>この頁：{_esc(shared('dashboard.html'))}．生成 {now()}（60 秒ごとに再読込．aros.py が状態を変えるたびに作り直す）．本体の版 {body_ver}</p>",
         "<h2>テーマ</h2><table><tr><th>恒久 ID</th><th>題</th><th>状態</th><th>版</th><th>要求（状態別）</th><th>作業票</th><th>完了票の所要 h</th><th>次の票</th><th>交代</th><th>最後の引継ぎ</th></tr>"]
    for r in rows:
        if r.get("error"): H.append(f"<tr><td>{_esc(r['id'])}</td><td>{_esc(r['title'])}</td><td colspan='8' class='warn'>読めない：{_esc(r['error'])}</td></tr>"); continue
        old = r.get("ver") != body_ver
        H.append(f"<tr><td>{_esc(r['id'])}</td><td>{_esc(r['title'])}<div class='muted'>{_esc(r['path'])}</div></td><td>{_esc(r.get('state'))}</td>"
                 f"<td class='{'warn' if old else 'ok'}'>{_esc(r.get('ver'))}</td><td>{_esc(r.get('reqs'))}</td><td>{_esc(r.get('tasks', {}))}</td><td>{r.get('done_h', 0)}</td>"
                 f"<td>{_esc(r.get('next', ''))}</td><td>{r.get('rot', 0)}</td><td><pre>{_esc(r.get('handoff', ''))}</pre></td></tr>")
    H.append("</table><h2>作成資料（各テーマの reports/ と project.json の deliverables．新しい順．クリックで開く）</h2>")
    for r in rows:
        docs, aux = r.get("docs") or ([], [])
        H.append(f"<h3>{_esc(r['title'])} <span class='muted'>文書 {len(docs)} 件，図・数値・記録 {sum(x[2] for x in aux)} 件（{len(aux)} か所）</span></h3>")
        if not docs and not aux: H.append("<p class='muted'>なし（作成物が reports/ 以外にあれば project.json の deliverables に置き場所を足す）</p>"); continue
        if docs:
            H.append("<table><tr><th>更新</th><th>文書</th><th>大きさ</th></tr>" + "".join(
                f"<tr><td>{datetime.datetime.fromtimestamp(mt).strftime('%m/%d %H:%M')}</td><td><a href='{_esc(pathlib.Path(p).as_uri())}'>{_esc(rel)}</a></td><td>{sz / 1024:,.0f} KB</td></tr>"
                for mt, rel, p, sz in docs) + "</table>")
        if aux:
            H.append("<table><tr><th>更新</th><th>図・数値・記録の置き場所</th><th>件数</th></tr>" + "".join(
                f"<tr><td>{datetime.datetime.fromtimestamp(mt).strftime('%m/%d %H:%M')}</td><td><a href='{_esc(pathlib.Path(p).as_uri())}'>{_esc(rel)}/</a></td><td>{n}</td></tr>"
                for rel, p, n, mt in aux) + "</table>")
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


def _rot_lim():  # 受領待ちの票を「生きている」とみなす期間（takeover の失効の判定と同じ）
    return max(float(os.environ.get("AROS_ROTATE_WAIT", "300")), float(os.environ.get("AROS_ROTATE_TOTAL", "540"))) + 60


def _same_theme(a, b): return bool(a and b) and norm(a) == norm(b)  # ドライブ名の大文字・小文字の違いを同じフォルダとみなす（12/16：2 枚の票で大小文字が違った）


def _rot_issue(rec, rp):
    """交代票を発行する．12/16 磁気：rotate が Claude Code により背景へ回され，会話が状況の確認のつもりで rotate を再び呼び，
    1 枚目の受領の 4 秒後に 2 枚目が出て交代先が 2 つでき，同じ組版フォルダを消し合った．発行の排他の中で，同じ交代元の受領済みの票，
    または同じ交代元か同じテーマの受領待ちの票があれば発行せずにその票を返す（テーマごとに有効な票は 1 枚）"""
    frm = str(rec.get("from") or "").lower()
    with locked(os.path.join(ROT_D, "_issue")):
        hit = None
        for q in glob.glob(os.path.join(ROT_D, "*.json")):
            try: o = jload(q)
            except Exception: continue
            st, of = o.get("status"), str(o.get("from") or "").lower()
            if st == "accepted" and frm and of == frm: return o  # この会話は既に交代した
            if st == "reserved" and time.time() - o.get("reserved_t", o.get("t", 0)) <= _RES_TTL and ((frm and of == frm) or _same_theme(o.get("root"), rec.get("root"))): hit = o  # 予約（票 16）も 1 テーマ 1 枚
            if st == "pending" and time.time() - o.get("t", 0) <= _rot_lim() and ((frm and of == frm) or _same_theme(o.get("root"), rec.get("root"))): hit = o
        if hit: return hit
        jsave(rp, rec)
    return None


_RES_TTL = 24 * 3600  # 予約の有効期間（票 16）．超えたものは監視が失効させる


def _reserve(rp, prompt, folder, why, uncount=False):
    """pending の票を予約（reserved）に変える（票 16：RDP の切断・ロックの間は失効させず，画面の復帰で常駐の監視が実行する）．
    受領済み・失効済みは上書きしない．変えた後の票を返す"""
    with locked(rp):
        r = jload(rp)
        if r.get("status") == "pending":
            r.update(status="reserved", reserved_t=r.get("reserved_t") or time.time(), prompt=prompt, folder=folder, why=why, exec_n=max(0, r.get("exec_n", 0) - (1 if uncount else 0))); jsave(rp, r)
    return r


def _claim_reserved(rp, by):
    """予約を実行する権利を取る（reserved→pending を錠の中で 1 つの処理だけが行う．交代元の rotate の再呼び出しと常駐の監視の競合を防ぐ）．
    取れたら票を返し，取れなければ None．t を今にして，受領の期限（門・takeover）を実行の時点から数える"""
    with locked(rp):
        r = jload(rp)
        if r.get("status") != "reserved": return None
        r.pop("last_res", None)  # 票 17（監査 V28-低 2）：前の試行の結果で送り直しを誤って付けない
        r.update(status="pending", t=time.time(), exec_by=by, exec_t=time.time(), exec_n=r.get("exec_n", 0) + 1); jsave(rp, r)
    return r


def _rot_follow(o, frm):
    """既に出ている票の結果を待って返す（rotate の再呼び出しを冪等にする）．別の会話の票なら拒否する"""
    if str(o.get("from") or "").lower() != str(frm or "").lower():
        raise Refuse(f"交代は未成立（同じテーマで別の会話 {str(o.get('from'))[:8]} の交代票 {o.get('tag')} が受領待ち．二つ目の交代先を作らない）．この会話で続け，次の区切りで再び rotate する")
    if o.get("status") == "reserved":  # 予約は常駐の監視が画面の復帰で実行する．再び rotate を呼んでも二枚目を出さない
        return o.get("tag"), o
    rp = os.path.join(ROT_D, str(o.get("tag")) + ".json"); end = time.time() + float(os.environ.get("AROS_ROTATE_DEADLINE", "570"))
    while o.get("status") == "pending" and time.time() < end:
        time.sleep(float(os.environ.get("AROS_FOLLOW_POLL", "2")))
        try: o = jload(rp)
        except Exception: break
    if o.get("status") == "accepted": return o.get("tag"), o
    raise Refuse(f"交代は未成立（先に出した交代票 {o.get('tag')} が {o.get('status')}：{o.get('why', '')}）．この会話で続け，次の区切りで再び rotate する")


def _rotation(root, prompt_head, extra=""):
    """交代票を置いて新しい会話を開き，交代先が `takeover <票>` で受領するまで待つ（査読 A03〜A05）．
    受領の前は，交代先の道具は門（env/ctx_guard.py）が読み取りと takeover 以外を拒否し，受領の後は交代元の道具を拒否する"""
    import urllib.parse
    frm = caller_session()
    if frm: os.environ["AROS_SESSION"] = frm  # 待ちが 60 秒を超えても錠の持ち主の判定を変えない（監査 V14-M1）
    if not frm and not os.environ.get("AROS_NO_OPEN"): raise Refuse("呼び出し元の会話を特定できない（文脈と交代の門 env/ctx_guard.py が PreToolUse に無い）．`aros.py setup --apply-hooks` を先に行う")
    tag = "R" + hashlib.sha256(f"{root}{now()}{os.getpid()}".encode()).hexdigest()[:8]
    me = os.path.join(root, ".aros", "aros.py") if root and os.path.isfile(os.path.join(root, ".aros", "aros.py")) else os.path.abspath(__file__)
    rec = {"tag": tag, "from": frm, "root": root, "t": time.time(), "status": "pending", "aros": me.replace("\\", "/")}
    os.makedirs(ROT_D, exist_ok=True); rp = os.path.join(ROT_D, tag + ".json")
    prior = _rot_issue(rec, rp)
    if prior:  # 同じ交代元・同じテーマの票が既にある：新しい票を出さずにその結果を返す
        if prior.get("status") == "reserved" and str(prior.get("from") or "").lower() == str(frm or "").lower() and (os.environ.get("AROS_NO_OPEN") or (screen_usable() and not gui_busy())):
            prp = os.path.join(ROT_D, str(prior.get("tag")) + ".json")  # 自分の予約で画面が使える：自分で実行する（監視と競合しないよう権利を取る）
            if _claim_reserved(prp, frm): return _rot_execute(prp, prior["tag"], prior.get("prompt", ""), prior.get("folder", root), frm, time.time() + float(os.environ.get("AROS_ROTATE_DEADLINE", "570")))
        return _rot_follow(prior, frm)
    for q in glob.glob(os.path.join(ROT_D, "*.json")):  # 門が毎回読む票を減らす：失効は 1 日，受領は 8 日で消す（監査 V06-10）
        try:
            o = jload(q); a = time.time() - max(o.get("t", 0), o.get("accepted_t", 0))
            if (o.get("status") == "expired" and a > 86400) or (o.get("status") == "accepted" and a > 8 * 86400): os.remove(q)
        except Exception: pass
    prompt = (f"{prompt_head}最初に `python -X utf8 \"{rec['aros']}\" takeover {tag}` を実行して引継ぎを受領する（受領まで他の道具は拒否される）．{extra}（交代票 {tag}）").strip()
    # 全体の締切を 1 つにする（監査 V13-M1）：呼び出しの Bash の timeout 600 秒より前に，画面の待ち・送信・受領の待ち・失効の処理まで終える
    t0 = time.time(); deadline = t0 + float(os.environ.get("AROS_ROTATE_DEADLINE", "570"))
    sw = min(t0 + float(os.environ.get("AROS_SCREEN_WAIT", "300")), deadline - 390)  # 窓の切替（最長約 145 秒）・送信（最長約 150 秒）・受領の待ち（最低 90 秒）を残す（監査 V14-M2）
    def _expire(why):  # 受領済み・失効済みの票を上書きしない（監査 V13-M2）．受領済みなら成立として返す
        with locked(rp):
            r = jload(rp)
            if r.get("status") == "pending": r.update(status="expired", expired_t=time.time(), why=why); jsave(rp, r)
        return r
    # 画面が使えない（RDP の切断・ロック）間と，画面の錠を他の会話が持つ間は，失効させずに待つ（12/15：研究の交代が錠の使用中で 2 回即失効した）
    # 票 16：画面が使えない状態が AROS_RESERVE_AFTER 秒（既定 45）続いたら待ちを打ち切り，予約にして直ちに戻る（切断は長い．会話の時間を空費しない）
    waited = False; off_since = None; res_after = float(os.environ.get("AROS_RESERVE_AFTER", "45"))
    while not os.environ.get("AROS_NO_OPEN") and time.time() < sw:
        usable = screen_usable()
        if usable and not gui_busy(): break
        if not usable:
            off_since = off_since or time.time()
            if time.time() - off_since >= res_after: break
        else: off_since = None
        time.sleep(3); waited = True
    if waited:
        with locked(rp):
            r = jload(rp)
            if r.get("status") == "pending": r["t"] = rec["t"] = time.time(); jsave(rp, r)  # 待った分だけ門の期限を延ばす
        if r.get("status") == "accepted": return tag, r
        if r.get("status") != "pending": raise Refuse(f"交代は未成立（待ちの間に交代票が {r.get('status')} になった）．この会話で続け，次の区切りで再び rotate する")
    busy = None if os.environ.get("AROS_NO_OPEN") else gui_busy()
    if not os.environ.get("AROS_NO_OPEN") and (not screen_usable() or busy):  # 画面が使えない間に予算を空回りさせない（監査 V12-M4）
        # 票 16：錠の取り合い（12/16 21:47〜51：4 テーマの同時の交代で EMS・磁気が「画面は aros が使用中」で失効）も予約にし，監視が順に実行する
        r = _reserve(rp, prompt, root or os.getcwd(), f"画面は {busy} が使用中" if busy and screen_usable() else "画面が使えない（RDP の切断・ロック）")  # 票 16：失効させず予約にし，画面の復帰で常駐の監視が実行する
        if r.get("status") in ("accepted", "reserved"): return tag, r
        raise Refuse(f"交代は未成立（予約の前に交代票が {r.get('status')} になった）．この会話で続け，次の区切りで再び rotate する")
    return _rot_execute(rp, tag, prompt, root, frm, deadline)


def _rot_execute(rp, tag, prompt, root, frm, deadline):
    """票を送り，交代先の受領を待つ（rotate の本体．予約を交代元の rotate の再呼び出しで実行する時も使う）"""
    import urllib.parse
    rec = jload(rp)
    def _expire(why):
        with locked(rp):
            r = jload(rp)
            if r.get("status") == "pending": r.update(status="expired", expired_t=time.time(), why=why); jsave(rp, r)
        return r
    try:
        ok_, fmsg = focus_folder(root)
        if not ok_ and "が使用中" in fmsg and not os.environ.get("AROS_NO_OPEN"):  # 錠を直前に取られた：失効させず予約にする（票 16）
            r = _reserve(rp, prompt, root or os.getcwd(), fmsg, uncount=True)
            if r.get("status") in ("accepted", "reserved"): return tag, r
        if not ok_:  # 別テーマの窓に指示文を入れない（監査 V07-4）
            r = _expire(fmsg)
            if r.get("status") == "accepted": return tag, r
            raise Refuse(f"交代は未成立（{fmsg}）．交代票は失効させた．この会話で続け，次の区切りで再び rotate する")
        try: res = fmsg + "．" + (sidebar_send(prompt, root, tag, frm) if CFG.get("rotate_sidebar", True) else open_uri("vscode://anthropic.claude-code/open?prompt=" + urllib.parse.quote(prompt)) + "．" + autosend(tag, folder=root))
        except Refuse as e:  # 送信の失敗で票を pending のまま残さない（12/15：R4814bb0d が残った）．入力欄に残った指示文を後で送れば takeover の late で受領できる
            _expire(str(e))
            raise
    finally: gui_release()
    # 交代先の起動と読み込みに約 100 秒（12/15 実測）．全体（窓の切替・送信を含む）を予算 AROS_ROTATE_TOTAL（既定 340 秒）に収め，
    # 呼び出しの Bash の timeout 360000 より前に失効の処理まで終える（監査 V07-5）
    wait = float(os.environ.get("AROS_ROTATE_WAIT", "300"))
    end = min(time.time() + wait, max(deadline, time.time() + min(60.0, wait))); wait = end - rec["t"]  # 締切まで受領を待つ（rotate の Bash の timeout は 600 秒．監査 V13-M1）
    while time.time() < end:
        r = jload(rp)
        if r.get("status") == "accepted": return tag, r
        time.sleep(2)
    with locked(rp):
        r = jload(rp)
        if r.get("status") == "accepted": return tag, r  # 期限の直前の受領を失効で上書きしない（監査 0.5-7）
        if r.get("status") == "pending":
            r["status"] = "expired"; r["expired_t"] = time.time(); r["why"] = f"受領なし（{res}）"
            if "記録が一度もできない" in res:  # 拡張ホストの停止（12/16）：交代元の会話の中で窓を再読み込みすると自分が止まるので，VS Code の外の常駐の監視に任せる
                r["resend"] = {"prompt": prompt, "folder": root, "t": time.time()}
            jsave(rp, r)
    more = "．常駐の監視が，この会話の静止の後に窓を再読み込みして送り直す" if r.get("resend") else ""
    raise Refuse(f"交代は未成立（{wait:.0f} 秒以内に新しい会話が takeover で受領しない．送信の結果：{res}{more}）．交代票は失効させた．この会話で続け，次の区切りで再び rotate する")


def set_clipboard(text):
    """クリップボードへ書く．12/16：メモリの逼迫で powershell の起動が 30 秒を超え，引き継ぎ 3 件が失敗した → 子のプロセスを使わず Win32 API で直接書く（失敗した時だけ powershell）"""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes as W
        u, k = ctypes.windll.user32, ctypes.windll.kernel32
        k.GlobalAlloc.restype = W.HGLOBAL; k.GlobalAlloc.argtypes = [W.UINT, ctypes.c_size_t]
        k.GlobalLock.restype = W.LPVOID; k.GlobalLock.argtypes = [W.HGLOBAL]; k.GlobalUnlock.argtypes = [W.HGLOBAL]; k.GlobalFree.argtypes = [W.HGLOBAL]
        u.SetClipboardData.restype = W.HANDLE; u.SetClipboardData.argtypes = [W.UINT, W.HANDLE]; u.OpenClipboard.argtypes = [W.HWND]
        b = text.encode("utf-16-le") + b"\0\0"
        for _ in range(20):  # 他のアプリがクリップボードを開いている間は少し待つ
            if u.OpenClipboard(None): break
            time.sleep(0.1)
        else: b = None
        if b is not None:
            try:
                u.EmptyClipboard(); h = k.GlobalAlloc(0x0002, len(b))  # GMEM_MOVEABLE
                ptr = k.GlobalLock(h) if h else None
                if ptr:
                    ctypes.memmove(ptr, b, len(b)); k.GlobalUnlock(h)
                    if u.SetClipboardData(13, h): return  # CF_UNICODETEXT．成功したら所有はシステムへ移る
                    k.GlobalFree(h)
            finally: u.CloseClipboard()
    subprocess.run(["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value $input"], input=text, text=True, encoding="utf-8", timeout=120,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def sidebar_send(prompt, folder, tag, frm=None, into=None):
    """新しい会話を VS Code の右側のサイドバーで開き，指示文を貼り付けて送る（12/15 ユーザー「会話はサイドバー側で立ち上げて」．
    URI /open?prompt= は拡張の仕様で編集領域のタブに固定され，送信の Enter も届かず交代が不成立だった）．
    キー割り当て（%APPDATA%/Code/User/keybindings.json：ctrl+alt+shift+f9 サイドバー，f10 新しい会話，f11 入力欄）を前面の窓に送る．
    12/15 根本原因（交代 Re32ce9fd）：貼り付けの後，Enter の直前に利用者が別の窓へ移ったため中止し，指示文が入力欄に残り利用者が手で Enter を押した
    （ユーザー「常に自動的に全スレッドで」）．改め（独立監査 V12 の H1〜H3・M1〜M3 を反映）：
    利用者の入力（自分の合成入力を除く）が AROS_SEND_IDLE 秒止まるのを待ち，窓を前面にしてから「コピー→F9→F10→F11→貼付→F11→Enter」を待ちを挟まない一続きで打つ．
    途中で前面が変われば新しい会話を開き直して最大 3 回．成否は「このテーマのフォルダの，交代元でない，開始後に作られた会話の記録に，番号を含む利用者の行があるか」で確かめる．
    Enter を一度も打てなければ Refuse（呼び出し側が票を失効させる）．打った後に確認できないだけなら Refuse にせず戻り，受領の待ちに任せる（成功した交代を壊さない）"""
    # into（記録のパス）を渡すと，新しい会話を開かず，サイドバーに出ている今の会話へ送り，その記録に番号が出たかで確かめる（利用制限の解除からの再開．12/16）
    if os.environ.get("AROS_NO_OPEN") or os.name != "nt": return "（試験のため開かない）"
    import ctypes
    u = ctypes.windll.user32; nm = os.path.basename(str(folder).rstrip("/\\")) if folder else ""
    t0 = time.time(); end = t0 + float(os.environ.get("AROS_SEND_BUDGET", "150")); idle_need = float(os.environ.get("AROS_SEND_IDLE", "2"))
    class Moved(Exception): pass
    def front():
        t = _fg_title(); return "Visual Studio Code" in t and (not nm or _title_has(t, nm))
    def chk():
        if not front(): raise Moved()
    def ensure():
        while time.time() < end:
            gui_acquire(f"AROS 交代 {tag} の送信", minutes=5)  # 待ちの間も錠を延ばす（監査 V12-M4）
            if not screen_usable(): time.sleep(2); continue
            if _idle_s() < idle_need: time.sleep(0.3); continue
            if front(): return True
            h = _find_window(nm) if nm else None
            if h: _force_fg(h); time.sleep(0.6)
            if front(): return True
            time.sleep(1.0)
        return False
    def chord(vk):
        chk()
        for k in (0x11, 0x12, 0x10): u.keybd_event(k, 0, 0, 0)
        u.keybd_event(vk, 0, 0, 0); u.keybd_event(vk, 0, 2, 0)
        for k in (0x10, 0x12, 0x11): u.keybd_event(k, 0, 2, 0)
        _mark_own()
    def key(*vks):
        chk()
        for v in vks: u.keybd_event(v, 0, 0, 0)
        for v in reversed(vks): u.keybd_event(v, 0, 2, 0)
        _mark_own()
    pressed = 0; created = False
    for attempt in range(3):
        if not ensure(): break
        set_clipboard(prompt)  # 貼り付けの直前にコピーする（監査 V12-M1）
        try:
            chord(0x78); time.sleep(2.0)   # F9：サイドバーを開く
            if not into: chord(0x79); time.sleep(3.0)   # F10：新しい会話（claude-vscode.newConversation）．打ち直しも新しい会話を開き直す（監査 V12-M2）
            chord(0x7A); time.sleep(0.5)   # F11：入力欄
            key(0x11, 0x56); time.sleep(0.8)   # Ctrl+V
            chord(0x7A); time.sleep(0.3); key(0x0D); pressed += 1   # 入力欄に戻って Enter
        except Moved: continue
        e = time.time() + float(os.environ.get("AROS_SEND_CHECK", "20"))
        while time.time() < e:
            if into:
                try: hit, mk = tag.encode() in _tail(into, 256 * 1024), False
                except OSError: hit, mk = False, False
                if hit: return f"サイドバーの会話に送信した（{tag}．{attempt + 1} 回目で確認）"
                time.sleep(1.0); continue
            hit, mk = _new_transcript(folder, t0 - 5, frm, tag)
            if hit: return f"サイドバーの新しい会話に貼り付けて送信した（{tag}．{attempt + 1} 回目で確認）"
            created |= mk; time.sleep(1.0)
        if into: break  # 今の会話へ 2 度送らない（違う会話が出ていれば呼び出し側が新しい会話へ引き継ぐ）
        if created: break  # 新しい会話の記録はできた：打ち直すと許可の画面などに Enter が入りうるので止める（監査 V12-M3）
    if pressed and not created and not into: return f"送信は未確認（Enter {pressed} 回，新しい会話の記録が一度もできない：拡張ホストの停止の疑い．{tag}）"
    if pressed: return f"送信は未確認（Enter {pressed} 回．受領を待つ．{tag}）"
    raise Refuse(f"窓「{nm}」で一度も送信できない（{end - t0:.0f} 秒．前面に来ないか利用者の操作が続いた）")


_OWN_TICK = [0]


def _mark_own():
    try: _OWN_TICK[0] = ctypes_tick()
    except Exception: pass


def ctypes_tick():
    import ctypes
    return ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF


def _idle_s():
    """利用者の最後のキー・マウスの入力からの秒数（GetLastInputInfo）．自分の合成入力の直後の入力時刻は利用者のものとみなさない（監査 V12-H3）"""
    try:
        import ctypes
        class LII(ctypes.Structure): _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
        x = LII(); x.cbSize = ctypes.sizeof(LII)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(x)): return 1e9
        if _OWN_TICK[0] and ((x.dwTime - _OWN_TICK[0]) & 0xFFFFFFFF) < 200: return 1e9  # 最後の入力は自分の打鍵
        return ((ctypes_tick() - x.dwTime) & 0xFFFFFFFF) / 1000.0
    except Exception: return 1e9


def _proj_key(folder):
    """Claude Code の記録のフォルダ名（英数字以外を - にした作業フォルダ．大文字小文字は揺れるので小文字で比べる）"""
    return re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(str(folder))).lower()


def _new_transcript(folder, since, frm, tag):
    """(送信の証拠, 新しい記録の有無)．証拠は：テーマのフォルダの記録で，交代元でなく，since 以後に作られ，先頭 200 行に番号を含む利用者の行があるもの
    （交代元・別テーマの会話に指示文が入った事故を送信済みと誤らない．監査 V12-H1・L1）"""
    hit = mk = False; key_ = _proj_key(folder) if folder else None
    for q in glob.glob(os.path.join(transcripts_root(), "*", "*.jsonl")):
        try:
            if key_ and os.path.basename(os.path.dirname(q)).lower() != key_: continue
            if frm and os.path.basename(q)[:-6].lower() == str(frm).lower(): continue
            if min(os.path.getctime(q), os.path.getmtime(q)) < since: continue
            mk = True
            with open(q, encoding="utf-8", errors="ignore") as f:
                for i, ln in enumerate(f):
                    if i >= 200: break
                    if tag in ln and '"type":"user"' in ln.replace(" ", ""): hit = True; break
        except Exception: pass
    return hit, mk


def _transcript_with(tag, since, folder=None, frm=None):
    return _new_transcript(folder, since, frm, tag)[0]


_CODE_TIMEOUT_AT = {}


def _norm_folder(p):
    return os.path.normcase(os.path.normpath(os.path.abspath(p))).rstrip("\\/")


def _vscode_folder_unique(root):
    """VS Code が記録する開いている窓のフォルダ（%APPDATA%/Code/User/globalStorage/storage.json の windowsState）に root があり，
    同じフォルダ名の別のフォルダが無ければ True．読めなければ False（code コマンドに落とす）"""
    import urllib.parse
    try:
        w = jload(os.path.join(os.environ.get("APPDATA", ""), "Code", "User", "globalStorage", "storage.json")).get("windowsState") or {}
        fs = set()
        for x in [w.get("lastActiveWindow") or {}] + list(w.get("openedWindows") or []):
            u = x.get("folder") or ""
            if u.startswith("file:///"): fs.add(_norm_folder(urllib.parse.unquote(u[8:])))
    except Exception: return False
    r = _norm_folder(root); b = os.path.basename(r)
    return r in fs and not any(f != r and os.path.basename(f) == b for f in fs)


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
    if had and time.time() - _CODE_TIMEOUT_AT.get(root, 0) < 900: had = False  # 時間切れの後に開いた窓は読み込み中のことがある：新しい窓と同じく拡張の起動を待つ（監査 V18-2）
    # 12/15：PC の負荷で code コマンドが 30 秒で時間切れになり，3 会話の引き継ぎが失敗に数えられた．窓が開いていれば code を使わず直接前面にする．
    # 題名はフォルダ名しか示さないので，VS Code が記録する開いている窓のフォルダにこの root があり，同名の別フォルダが無い時だけにする（同名の別フォルダの窓へ送らない．監査 V18-1）
    h0 = None
    try:
        if had and _vscode_folder_unique(root): h0 = _find_window(name)
        if h0: _force_fg(h0)
    except Exception: h0 = None  # 前面化に失敗すれば code に落とす（監査 V18-4）
    if not h0:
        try:  # 出力を受けない：code.cmd の孫（Code.exe）がパイプを継いでいると，時間切れの後の読み取りで戻らない（監査 V18-3）
            subprocess.run([exe, root], timeout=float(os.environ.get("AROS_CODE_TIMEOUT", "90")), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired: _CODE_TIMEOUT_AT[root] = time.time(); gui_release(); return False, "窓の切替が時間切れ（PC の負荷）"
        except Exception as e: gui_release(); return False, f"窓の切替に失敗（{e}）"
    if os.name != "nt": time.sleep(float(os.environ.get("AROS_FOCUS_WAIT", "8"))); return True, "テーマのフォルダの窓を開いた（前面の確認なし）"
    # 12/15：新しい窓は 8 秒では読み込みが終わらず URI が届かなかった．前面の題名にフォルダ名が出るまで待ち，新しい窓なら拡張の起動を待つ
    # 12/15 根本原因：`code` は VS Code の主プロセスに窓の前面化を頼むだけで，利用者が別の窓（別のアプリ，応答なしの窓の代理）を使っていると
    # Windows の前面のロックで拒否され，題名を待つだけの処理が 90 秒で失敗した（交代 5 回不成立）．5 秒で前面に来なければ Windows の API で直接前面にする
    end = time.time() + float(os.environ.get("AROS_FOCUS_TIMEOUT", "90")); kick = time.time() + 5
    while time.time() < end:
        t = _fg_title()
        if "Visual Studio Code" in t and _title_has(t, name): break
        if time.time() > kick:
            h = _find_window(name)
            if h: _force_fg(h)
            kick = time.time() + 5
        time.sleep(0.5)
    else: return False, f"窓「{name}」が {os.environ.get('AROS_FOCUS_TIMEOUT', '90')} 秒で前面に来ない"
    time.sleep(float(os.environ.get("AROS_FOCUS_SETTLE", "2" if had else "25")))
    return True, "テーマのフォルダの窓を前面にした" + ("" if had else "（新しい窓．拡張の起動を待った）")


def _gui_lk():  # 状態の置き場所を差し替えた試験では本物の錠を見ない（12/16：常駐の監視が錠を持つ間に試験が落ちた）
    return (None if os.environ.get("AROS_STATE_DIR") else CFG.get("gui_lock")) or os.path.join(STATE_DIR, "gui_lock.json")


def gui_busy():
    """画面の錠を他の会話が期限内に持っていれば，その owner．空いていれば None"""
    me = caller_session() or "aros"
    try:
        j = jload(_gui_lk())
        if j.get("owner") not in (None, me) and datetime.datetime.fromisoformat(j.get("until", "2000-01-01")) > datetime.datetime.now(): return j.get("owner")
    except Exception: pass
    return None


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


def _find_window(name, prefix=""):
    """題名のフォルダ欄が name で，応答のある VS Code の窓（題名が prefix で始まるもの）．無ければ None"""
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32; found = []
    P = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    u.EnumWindows.argtypes = [P, wintypes.LPARAM]; u.IsWindowVisible.argtypes = [wintypes.HWND]; u.IsHungAppWindow.argtypes = [wintypes.HWND]
    u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    def cb(h, _):
        if u.IsWindowVisible(h) and not u.IsHungAppWindow(h):
            b = ctypes.create_unicode_buffer(512); u.GetWindowTextW(h, b, 512)
            if "Visual Studio Code" in b.value and b.value.startswith(prefix) and _title_has(b.value, name): found.append(h)
        return True
    u.EnumWindows(P(cb), 0)
    return found[0] if len(found) == 1 else None  # 同名のフォルダの窓が複数あれば，どれか決められないので前面化しない（監査 V10-M5）


def _force_fg(h):
    """窓 h を前面にする．Windows は前面のロックで他のプロセスの SetForegroundWindow を拒むため，
    (1) 最小化を戻す，(2) 割り当ての無い鍵 F24 の入力で「最後の入力」を自分のものにして前面化，(3) 前面の窓（応答のあるもの）の入力の列に一時的に繋いで前面化，の順に試す．
    前面になったかを返す"""
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32; k = ctypes.windll.kernel32
    u.GetForegroundWindow.restype = wintypes.HWND
    for f in (u.IsIconic, u.ShowWindow, u.SetForegroundWindow, u.BringWindowToTop, u.IsHungAppWindow): f.argtypes = [wintypes.HWND] + ([ctypes.c_int] if f is u.ShowWindow else [])
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.c_void_p]
    if u.IsIconic(h): u.ShowWindow(h, 9)
    def ok(): time.sleep(0.3); return u.GetForegroundWindow() == h
    u.SetForegroundWindow(h)
    if ok(): return True
    u.keybd_event(0x87, 0, 0, 0); u.keybd_event(0x87, 0, 2, 0); u.SetForegroundWindow(h)
    if ok(): return True
    fg = u.GetForegroundWindow()
    if fg and not u.IsHungAppWindow(fg):  # 応答の無い窓の入力の列には繋がない（繋ぐと止まる）
        a, b = k.GetCurrentThreadId(), u.GetWindowThreadProcessId(fg, None)
        if a != b and u.AttachThreadInput(a, b, True):
            try: u.BringWindowToTop(h); u.SetForegroundWindow(h)
            finally: u.AttachThreadInput(a, b, False)
    return ok()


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
            nm = os.path.basename(folder.rstrip("/\\")) if folder else ""
            h = _find_window(nm, "Claude Code") if nm else None  # URI で開いたタブの窓が裏にあれば前面にする（12/15：利用者が別の窓にいて送信できなかった）
            if h: _force_fg(h)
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
        lim = max(float(os.environ.get("AROS_ROTATE_WAIT", "300")), float(os.environ.get("AROS_ROTATE_TOTAL", "540"))) + 60
        stale = r.get("status") == "expired" or (r.get("status") == "pending" and time.time() - r.get("t", 0) > lim)  # 交代元の rotate が殺され pending のまま残った票も同じ扱い（監査 V06-02）
        lc = _last_call(r.get("from")) if r.get("from") else 0.0
        if r.get("from"):  # 道具を使わず文章だけで利用者とやりとりしている交代元も「動いている」とみなす（監査 V10-M1）
            try: lc = max([lc] + [os.path.getmtime(q) for q in glob.glob(os.path.join(transcripts_root(), "*", str(r["from"]) + ".jsonl"))])
            except Exception: pass
        late = stale and bool(r.get("from")) and (lc <= r.get("expired_t", r.get("t", 0) + lim) + 1 or time.time() - lc >= float(os.environ.get("AROS_IDLE_TAKEOVER", "600")))
        # 失効の後でも，交代元が失効から一度も道具を使っていないか，10 分以上止まっていれば受領する（12/15：送信が遅れ 6 時間後に届いた．
        # 交代元が失効の後に別の交代を試してから止まり，利用者が手で送った指示文が受領を拒まれた）
        if stale and "一度も送信できない" in str(r.get("why", "")): late = True  # 入力欄に残った指示文を利用者が後で送った（監査 V12-H2・M5）
        if r.get("status") == "reserved" and r.get("exec_n", 0) >= 1 and r.get("exec_t"): late = True  # 票 16：一度送った予約が受領の期限の後に予約へ戻った後で，遅れて届いた会話が受領する
        if stale and (r.get("resend_done") or (r.get("resend") and time.time() - r["resend"].get("t", 0) <= 6 * 3600)): late = True  # 票 17（監査 V28-中 1）：送り直しを待つ失効票へ遅れて届いた交代先も受領する（宙に浮かせない）  # 窓の再読み込みの後に常駐の監視が送り直した（12/16 拡張ホストの停止．再読み込みまで進んだ票だけに付く）
        if r.get("from") and r.get("status") in ("pending", "expired", "reserved") and _accepted_from(r.get("from")):
            # 失効の後に限らず常に拒否する（12/16 磁気：受領待ちの 2 枚目も受領され交代先が 2 つできた．監査 V10-S1 は失効後だけを見ていた）．
            # 票を失効させ，交代先の会話を門の封鎖から外す
            if r.get("status") in ("pending", "reserved"): r.update(status="expired", expired_t=time.time(), why="交代元は別の票で既に交代した（二重の交代先を作らない）"); jsave(rp, r)
            raise Refuse(f"交代票 {tag} は受領しない：交代元 {str(r.get('from'))[:8]} は別の票で既に交代した（二重の交代先を作らない）．この会話は作業を始めずに閉じてよい")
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


def _pending_from(sid, ttl=1800):
    """sid からの交代票が受領待ち（門の期限 ttl 秒以内）か．待ちの間に送り直すと交代先の会話が二重にできる"""
    for q in glob.glob(os.path.join(ROT_D, "*.json")):
        try:
            o = jload(q)
            if str(o.get("from")).lower() == sid and o.get("status") == "pending" and time.time() - o.get("t", 0) < ttl: return True
        except Exception: pass
    return False


def _accepted_from(sid):
    s = str(sid or "").lower()
    if not s: return False
    for q in glob.glob(os.path.join(ROT_D, "*.json")):
        try:
            o = jload(q)
            if str(o.get("from") or "").lower() == s and o.get("status") == "accepted": return True
        except Exception: pass
    return False


def _rot_retired():
    """担当でなくなった会話の集合：受領済みの票の交代元と，二重の交代の後発の受領者（同じ交代元の票のうち 2 番目以降に受領した側）．
    12/16 磁気：身を引いた後発の会話がフォルダの最新だったため，常駐の監視が利用制限の解除の「続き」をそちらへ送った"""
    acc = {}
    for q in glob.glob(os.path.join(ROT_D, "*.json")):
        try: o = jload(q)
        except Exception: continue
        if o.get("status") == "accepted" and o.get("from"): acc.setdefault(str(o["from"]).lower(), []).append(o)
    out = set(acc)
    for os_ in acc.values():
        os_.sort(key=lambda o: o.get("accepted_t", 0))
        out |= {str(o.get("to") or "").lower() for o in os_[1:]}
    out.discard("")
    return out


def archive_session(sid, idle=float(os.environ.get("AROS_ARCHIVE_IDLE", "60")), timeout=3600.0):  # 12/15：180 秒では利用者が先に手でアーカイブした．静止後の書き込みは書き直すので 60 秒で足りる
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


# ---------- アカウントの切り替えの後の自動の引き継ぎ（12/15 ユーザー「全スレッドで今後の分も絶対に起きないように」） ----------
# Claude Code は会話を始めたアカウント（組織）でしか続けられず，切り替えの前の会話に送ると「Nothing was sent: This session can't continue
# on your current sign-in」で拒まれる（製品の制約で回避できない）．そこで常駐の監視が ~/.claude.json のアカウントを見張り，各会話が
# どのアカウントで書かれたかを記録し，切り替わったら，前のアカウントで動いていた各フォルダの最新の会話を，そのフォルダの窓の新しい会話へ
# 交代票つきで引き継ぐ．新しい会話が takeover で受領すると，古い会話は一覧からアーカイブされる（spawn_archive）．
ACCT_F = os.path.join(STATE_DIR, "account_watch.json")


def acct_now():
    try:
        d = jload(os.environ.get("AROS_CLAUDE_JSON") or os.path.expanduser("~/.claude.json"))
        oa = d.get("oauthAccount") or {}; u = oa.get("accountUuid")
        return hashlib.md5(f"{u}|{oa.get('organizationUuid')}".encode()).hexdigest()[:8] if u else None  # 組織だけの切り替えも検知する（監査 V11-M4）  # 識別子そのものは保存しない
    except Exception: return None


def acct_uuid8():
    """~/.claude.json の今のアカウントの accountUuid の先頭 8 字（ユーザーの指示でアカウントを名指すのに使う．全体は保存しない）"""
    try:
        d = jload(os.environ.get("AROS_CLAUDE_JSON") or os.path.expanduser("~/.claude.json"))
        u = (d.get("oauthAccount") or {}).get("accountUuid"); return str(u)[:8].lower() if u else None
    except Exception: return None


RC_OFF_DEF = {}  # 既定は無し．個人の対象（accountUuid の先頭 8 字 → テーマ名の一覧）は設定 rc_off に書く（12/17 ユーザー「このアカウントの場合のみ，remote-control は，研究，および AROS 開発では有効にしない」．公開版に個人の ID を載せない）


def _theme_roots():
    try: return [t["path"] for t in sdb().execute("select path from themes order by id")]
    except Exception: return []


def _rc_tick(st, log):
    """票 19：アカウントに応じて各テーマのフォルダの .claude/settings.local.json の remoteControlAtStartup を切り替える．
    拡張は localSettings の remoteControlAtStartup が false なら全体の設定（true）より優先して Remote Control を起動しない（拡張 2.1.348 の Rtt で確認）．
    対象のアカウント・テーマ（project.json の thread_name）は設定 rc_off（既定 RC_OFF_DEF）．対象外のアカウントでは，自分が書いた false と，対象のテーマの false を外す（それ以外のテーマで利用者が手で書いた false は残す）"""
    u = acct_uuid8()
    if not u: return
    rules = CFG.get("rc_off") or RC_OFF_DEF
    if not (isinstance(rules, dict) and all(isinstance(v, list) and all(isinstance(n, str) for n in v) for v in rules.values())):  # 型の誤りで規則が黙って効かなくなるのを防ぐ（監査 88b3cfe-2）
        st["rc_warn"] = "設定 rc_off の型が誤り（{アカウントの先頭 8 字: [テーマ名, ...]}）．規則を適用できない"; return
    st.pop("rc_warn", None)
    rules = {str(k).lower(): v for k, v in rules.items()}  # 大文字で書いた鍵も当てる（監査 8a31c5b-低3）
    off_names = set(rules.get(u.lower(), []))
    any_names = {n for v in rules.values() for n in v}  # どれかのアカウントで無効の対象になるテーマ
    mine = set(st.get("rc_set", []))
    for r in _theme_roots():
        try:
            pj = jload(pj_path(r)) if os.path.exists(pj_path(r)) else {}
            want_off = pj.get("thread_name") in off_names
            sp_ = os.path.join(r, ".claude", "settings.local.json")
            d = jload(sp_) if os.path.exists(sp_) else {}
            if not isinstance(d, dict): continue  # 壊れた設定は触らない
            cur = d.get("remoteControlAtStartup"); key = norm(sp_)
            if want_off and cur is not False:
                d["remoteControlAtStartup"] = False; os.makedirs(os.path.dirname(sp_), exist_ok=True)
                tmp = sp_ + ".aros_tmp"; open(tmp, "w", encoding="utf-8").write(json.dumps(d, ensure_ascii=False, indent=2) + "\n"); os.replace(tmp, sp_)
                mine.add(key); log.append(f"Remote Control を無効にした：{pj.get('thread_name') or r}（アカウント {u}）")
            elif not want_off and cur is False and (key in mine or pj.get("thread_name") in any_names):
                # 対象のテーマの false は規則に由来する（手で 1 回適用したものも含む）．対象外のアカウントでは必ず外す（12/17 ユーザー「Remote Control が付いていていいアカウントなのに付いていない」）
                d.pop("remoteControlAtStartup", None)
                tmp = sp_ + ".aros_tmp"; open(tmp, "w", encoding="utf-8").write(json.dumps(d, ensure_ascii=False, indent=2) + "\n"); os.replace(tmp, sp_)
                mine.discard(key); log.append(f"Remote Control の無効を外した：{pj.get('thread_name') or r}（アカウント {u}）")
        except Exception as e: log.append(f"Remote Control の切り替えに失敗：{r}（{type(e).__name__}: {e}）")
    if sorted(mine) != sorted(st.get("rc_set", [])): st["rc_set"] = sorted(mine); jsave(ACCT_F, st)


# ---------- 票 18：設定 quota_stop のアカウントの 5 時間枠を指定の使用率（例 80%）で止める（12/17 ユーザー「このアカウントでは絶対に 5h 上限 80% を超過しないように進行して．
# 常に監視して．80% に達したら，問答無用で全スレッドの活動を止め，全スレッドは 5h 上限が解放されるか，別アカウントに切り替えられるかによって開始される」） ----------
# 使用率は記録のトークンの費用換算の重み付き合計を，本物の上限到達で較正した 100% の値で割って求める（利用量の窓口は自動判定で拒否された）．
# 較正の初期値：12/16 23:35〜12/17 00:53 にこのアカウントで 730 応答（Opus 516・Sonnet 209）を使い 00:53 に 5 時間枠の上限に達した時の合計．
QUOTA_F = os.path.join(STATE_DIR, "quota.json")
QUOTA_STOP = os.path.join(STATE_DIR, "quota_stop.json")
QUOTA_DEF = {}  # 既定は無し．個人の対象は設定 quota_stop（accountUuid の先頭 8 字 → 止める使用率）に書く（公開版に個人の ID を載せない）
QUOTA_FULL0 = 10_410_731  # 重み付きトークンの 100%（入力 1・出力 5・キャッシュ書込 1.25・読込 0.1，Opus 1・Sonnet 0.6・Haiku 0.2：API 価格の比）
_QCACHE = {}  # 記録のパス → [読んだ位置, {応答の鍵: (時刻, 重み)}]
QUOTA_BACK_S = 24 * 3600  # 枠の連鎖の推定で遡る長さ（5 時間以上の空白を起点の錨にするため長く取る．監査 bef3463-1）


def _num(x): return isinstance(x, (int, float)) and not isinstance(x, bool)


def _quota_thr(u8):
    """設定 quota_stop からこのアカウントの閾値（0 より大きく 1 以下）を返す．型・範囲の誤りは黙って無効にせず警告を返す（監査 88b3cfe-1）．
    注：使用率はこの PC の会話の記録だけから推定する．Web 版・他の PC での利用は数えないので，保証は「この PC の記録に現れる利用」に限る"""
    if "quota_stop" not in CFG and not QUOTA_DEF and (u8 or "").lower() in {str(k).lower() for k in (CFG.get("rc_off") or {})} if isinstance(CFG.get("rc_off"), dict) else False:  # 個人の規則のあるアカウントに限る：公開版の新規導入で常時の要対処を出さない（監査-中1）  # 設定の作り直し・複製で項が消えたとき黙って停止を失わない（監査 8a31c5b-中2）．止めないのが意図なら {} を明示する
        return None, "設定 ~/.aros/config.json に quota_stop の項が無い：5 時間枠の停止はどのアカウントにも働かない（不要なら \"quota_stop\": {} と明示）"
    q = CFG.get("quota_stop") or QUOTA_DEF
    if not isinstance(q, dict): return None, "設定 quota_stop の型が誤り（{アカウントの先頭 8 字: 0〜1 の使用率}）．5 時間枠の停止が働かない"
    bad = [k for k in q if not re.fullmatch(r"[0-9a-f]{8}", str(k), re.I)]
    bw = f"設定 quota_stop の鍵 {bad!r} がアカウントの先頭 8 字（16 進 8 桁）でない．その鍵は無視する" if bad else ""
    q = {str(k).lower(): x for k, x in q.items() if k not in bad}  # 誤った鍵だけ除き，正しい鍵の停止は保つ（監査-中2）  # 大文字で書いた鍵も当てる（監査 8a31c5b-低3）
    v = q.get((u8 or "").lower())
    if v is None: return None, bw
    if not _num(v) or not 0 < v <= 1: return None, f"設定 quota_stop の {u8} の値 {v!r} が 0 より大きく 1 以下の数でない（80% は 0.8）．5 時間枠の停止が働かない"
    return float(v), ""


def _quota_f_ok(o):
    """quota.json の型の検査（型の誤りで監視が毎回例外で落ち，80% を検知できなくなるのを防ぐ．監査 bef3463-2）"""
    w = o.get("win", {})
    return (isinstance(w, dict) and all(isinstance(v, dict) and all(_num(v.get(k)) for k in ("start", "end")) for v in w.values())
            and (o.get("full") is None or (_num(o["full"]) and o["full"] > 0))
            and all(isinstance(o.get(k, []), list) for k in ("calib", "calib_seen")) and all(_num(x) for x in o.get("calib", [])))


def _quota_stop_ok(o):
    """停止の印の型の検査：acct・until・sids が無い印（空の {} を含む）は壊れた物として扱う（監査 bef3463-3）"""
    return isinstance(o.get("acct"), str) and _num(o.get("until")) and isinstance(o.get("sids", []), list)


def _qload(p, default, ok=lambda o: True):
    """壊れた JSON・型の誤った JSON（書きかけ・手での編集の誤り）で常駐の監視を落とさない：.bad へ退けて既定値を返す（監査 低 7・bef3463-2/3）"""
    if not os.path.exists(p): return default
    try:
        o = jload(p)
        if isinstance(o, dict) and ok(o): return o
    except (ValueError, OSError): pass
    try: os.replace(p, p + ".bad")
    except OSError: pass
    return default


def _model_w(mo):
    mo = str(mo or "").lower()
    return 0.6 if "sonnet" in mo else 0.2 if "haiku" in mo else 0.0 if "synthetic" in mo else 1.0


def _quota_events(t_from):
    """全ての記録（内部エージェントを含む）から t_from 以降の応答の (時刻, 重み) を返す．増分で読み，同じ応答の分割行は応答 id で 1 回に数える"""
    out = {}
    for p in glob.glob(os.path.join(transcripts_root(), "**", "*.jsonl"), recursive=True):
        try: sz = os.path.getsize(p); mt = os.path.getmtime(p)
        except OSError: continue
        c = _QCACHE.get(p)
        if mt < t_from and not c: continue
        if c is None or sz < c[0]: c = _QCACHE[p] = [0, {}]
        while sz > c[0]:  # 大きな記録の初回も 8 MB ずつ読み，一時のメモリを抑える（監査 bef3463-4）
            with open(p, "rb") as f:
                f.seek(c[0]); b = f.read(min(sz - c[0], 8 << 20))
            cut = b.rfind(b"\n") + 1
            if not cut:
                if len(b) < (8 << 20): break  # 書きかけの最後の行：次の周で読む
                c[0] += len(b); continue  # 8 MB を超える 1 行（応答の行ではない）は飛ばす
            c[0] += cut
            for ln in b[:cut].split(b"\n"):
                if b'"usage"' not in ln or b'"assistant"' not in ln: continue
                try: o = json.loads(ln)
                except ValueError: continue
                m = o.get("message") or {}; u = m.get("usage")
                if o.get("type") != "assistant" or not isinstance(u, dict) or not o.get("timestamp"): continue
                try: t = datetime.datetime.fromisoformat(o["timestamp"].replace("Z", "+00:00")).timestamp()
                except ValueError: continue
                w = _model_w(m.get("model")) * (u.get("input_tokens", 0) + 5 * u.get("output_tokens", 0)
                                                 + 1.25 * u.get("cache_creation_input_tokens", 0) + 0.1 * u.get("cache_read_input_tokens", 0))
                c[1][(m.get("id"), o.get("requestId")) if (m.get("id") or o.get("requestId")) else ("u", o.get("uuid"))] = (t, w)
        old = time.time() - QUOTA_BACK_S - 3600
        if len(c[1]) > 5000 or any(v[0] < old for v in itertools.islice(c[1].values(), 50)): c[1] = {k: v for k, v in c[1].items() if v[0] >= old}
        out.update({k: v for k, v in c[1].items() if v[0] >= t_from})  # 記録をまたぐ同じ応答（会話の複製・再開で写された履歴）は 1 回（監査 V-21-3）
    return list(out.values())


def _acct_spans(st, cur, t_from, tnow):
    """今のアカウント cur が使われていた区間（切り替えの記録から）．記録より前から今のアカウントなら t_from から"""
    spans, start = [], None
    sw = [(datetime.datetime.fromisoformat(s[0]).timestamp(), s[1], s[2]) for s in st.get("switches", []) if len(s) >= 3]
    if not any(n == cur for _, _, n in sw) or (sw and sw[0][1] == cur): start = t_from
    for t, prev, new in sw:
        if prev == cur and start is not None: spans.append((start, t)); start = None
        if new == cur: start = t
    if start is not None: spans.append((start, tnow))
    return [(max(a, t_from), b) for a, b in spans if b > t_from]


def quota_usage(st, cur, tnow=None):
    """今のアカウントの 5 時間枠の (使用率, 重み付き合計, 枠の始まり, 枠の終わり)．枠は最初の応答から 5 時間（上限の記録の解除時刻があればそれ）"""
    tnow = tnow or time.time(); q = _qload(QUOTA_F, {}, _quota_f_ok)
    full = float(q.get("full") or QUOTA_FULL0); win = q.setdefault("win", {}).get(cur) or {}
    for o in (st.get("limits") or {}).values():  # 本物の上限の記録の解除時刻が最も正確
        if o.get("acct") == cur and o.get("kind") == "five_hour" and o.get("reset", 0) > tnow: win = {"start": o["reset"] - 5 * 3600, "end": o["reset"]}
    back = tnow - QUOTA_BACK_S  # 枠の起点を前の枠から連鎖で求めるため 5 時間より遡る（監査 低 9）
    ev = _quota_events(back); spans = _acct_spans(st, cur, back, tnow)
    mine = sorted((t, w) for t, w in ev if any(a <= t <= b for a, b in spans))
    if not win or tnow >= win.get("end", 0):  # 新しい枠：前の枠の後の最初の応答から 5 時間（監査 低 9・bef3463-1）
        e0 = win.get("end", 0) if win.get("end", 0) >= back else None  # 錨 1：監視が覚えている前の枠の終わり
        if e0 is None:  # 錨 2：応答の無い 5 時間以上の空白の後の最初の応答は必ず新しい枠の起点（遡った範囲の中の最後の空白）
            ts = [t for t, _ in mine]
            gaps = [ts[i] for i in range(1, len(ts)) if ts[i] - ts[i - 1] >= 5 * 3600]
            if gaps: e0 = gaps[-1]
            elif not ts or ts[0] - back >= 5 * 3600: e0 = back  # 遡った範囲の始めから 5 時間以上何も無い
        win = {}
        if e0 is None:  # 錨が無い：起点が分からないので安全側（直近 5 時間の全てを数え，解除は今から 5 時間後）にし，覚えない
            used = sum(w for t, w in mine if t >= tnow - 5 * 3600)
            return used / full, used, tnow - 5 * 3600, tnow + 5 * 3600
        while True:  # 錨から 5 時間ごとに枠を連ね，今を含む枠を取る（古い枠の応答を今の枠に数えない）
            first = [t for t, _ in mine if t >= e0]
            if not first: break
            win = {"start": first[0], "end": first[0] + 5 * 3600}
            if win["end"] > tnow: break
            e0 = win["end"]; win = {}
    if win: q["win"][cur] = win; jsave(QUOTA_F, q)
    used = sum(w for t, w in mine if win and win["start"] <= t <= tnow)
    return used / full, used, win.get("start"), win.get("end")


def _resume_slots():
    """再開に使える空き：上限（設定 max_active．既定 3）から直近 600 秒（AROS_ACTIVE_S）に記録が動いた会話の数を引く．
    同じフォルダで同時に動く会話（交代の途中など）も 1 本ずつ数える（監査 wip22b-中）．
    公式の使用量の画面で消費の主因は同時のセッション（82%．最大 7）：全スレッドを一斉に再開せず，上限までずつ順に再開する（12/17 票 22）"""
    cap = CFG.get("max_active", 3)
    if not _num(cap) or cap < 1: cap = 3
    try: w = float(os.environ.get("AROS_ACTIVE_S", "600"))
    except ValueError: w = 600.0
    if not (60 <= w <= 86400): w = 600.0  # 数でない・範囲外は既定へ（監査 wip22b-低4）
    return int(cap) - len(_active_all(within_s=w))  # 監査 V-wip22-6：道具の最長の実行（600 秒）の間は記録が書かれないので，それより短い窓は動いている会話を数え落とす


def _active_all(within_s=600):
    """直近に記録が動いた，アーカイブされておらず交代で退いていない全ての会話（同じフォルダの複数も数える．同時のセッション数の上限用）"""
    return _active_scan(within_s, per_folder=False)


def _active_latest(within_s=3600):
    """各フォルダの最新でアーカイブされていない会話のうち，直近に動いていたもの（停止の後に「続き」を送る相手）"""
    return _active_scan(within_s, per_folder=True)


def _active_scan(within_s, per_folder):
    best = {}; gone = _rot_retired(); lim = time.time() - within_s
    for p in glob.glob(os.path.join(transcripts_root(), "*", "*.jsonl")):
        sid = os.path.basename(p)[:-6].lower()
        if not UUID_RE.match(sid) or sid in gone: continue
        try: mt = os.path.getmtime(p)
        except OSError: continue
        if mt < lim: continue
        cwd = _jsonl_cwd(p)
        if not cwd: continue
        k = os.path.normcase(os.path.abspath(cwd)) if per_folder else sid
        if k not in best or mt > best[k][0]: best[k] = (mt, sid, p, cwd)
    return [{"sid": s, "jsonl": p, "cwd": c} for _, s, p, c in best.values() if not _archived_at(os.path.dirname(p), s) and os.path.isdir(c)]


def _quota_tick(st, log):
    """60 秒ごとに使用率を測り，対象のアカウントで閾値に達したら停止の印を置く（門が全スレッドの道具を拒否し，Stop フックは止まることを許す）．
    別のアカウントへ替わったら即座に印を外す（引き継ぎは _account_tick）．同じアカウントで枠の終わりを過ぎたら印を外し，止めた会話を
    利用制限の再開（_limit_tick）の列へ入れて「続き」を送らせる．本物の 5 時間枠の上限到達を観測したら 100% の値を較正し直す"""
    tnow = time.time(); cur = acct_now(); u8 = acct_uuid8()
    bad = os.path.exists(QUOTA_STOP)
    stop = _qload(QUOTA_STOP, None, _quota_stop_ok)
    if bad and stop is None:  # 壊れた停止の印：退けて，この回で使用率を測り直し，閾値以上なら印を置き直す（門は壊れた印を停止として扱う）
        log.append("5 時間枠の停止の印が壊れていた：退けて使用率を測り直す"); st["quota_t"] = 0
    if stop and (stop.get("acct") != cur or tnow >= stop.get("until", 0)):
        os.remove(QUOTA_STOP)
        if stop.get("acct") == cur:  # 枠の解放：止めた会話へ「続き」を送る
            L = st.setdefault("limits", {})
            for x in stop.get("sids", []): L[x["sid"]] = dict(x, reset=stop["until"], kind="quota80", acct=cur, n=0, found=now(), found_t=time.time(), quota=True)
            log.append(f"5 時間枠が解放された：停止を解き，{len(stop.get('sids', []))} 件の会話へ「続き」を送る")
        else: log.append(f"アカウントが替わった：5 時間枠の停止を解いた（引き継ぎは切り替えの見張りが行う）")
        jsave(ACCT_F, st); stop = None
    if tnow - st.get("quota_t", 0) < float(os.environ.get("AROS_QUOTA_S", "60")) or not cur: return
    st["quota_t"] = tnow
    pct, used, ws, we = quota_usage(st, cur, tnow)
    q = _qload(QUOTA_F, {}, _quota_f_ok)
    for o in (st.get("limits") or {}).values():  # 較正：本物の上限到達（同じアカウント・5 時間枠）の時点の合計を 100% とする
        key = f"{cur}:{o.get('reset')}"
        if o.get("acct") == cur and o.get("kind") == "five_hour" and key not in q.get("calib_seen", []) and used > 0:
            q.setdefault("calib_seen", []).append(key); obs = q.setdefault("calib", [])
            full0 = float(q.get("full") or QUOTA_FULL0)
            if 0.5 * full0 <= used <= 2 * full0: obs.append(used); q["full"] = sum(obs[-3:]) / len(obs[-3:]); log.append(f"5 時間枠の較正：上限到達の時点の合計 {used:,.0f} → 100% の値 {q['full']:,.0f}")
            else: log.append(f"5 時間枠の較正を見送った：上限到達の時点の合計 {used:,.0f} が既定 {full0:,.0f} から外れすぎ")
            jsave(QUOTA_F, q)
    _qw0 = (st.get("quota") or {}).get("warn")
    st["quota"] = {"t": now(), "acct8": u8, "pct": round(100 * pct, 1), "used": round(used), "end": we}
    thr, qw = _quota_thr(u8)
    if qw:
        st["quota"]["warn"] = qw
        if qw != _qw0: log.append(qw)  # 変わったときだけ記録する（監査 8a31c5b-低4）
    if thr and pct >= thr and we and not stop:
        sids = _active_latest()
        jsave(QUOTA_STOP, {"acct": cur, "pct": round(100 * pct, 1), "until": we, "t": tnow, "sids": sids})
        log.append(f"5 時間枠の使用率 {100 * pct:.1f}%（閾値 {100 * thr:.0f}%）：全スレッドの活動を止めた．解除 {datetime.datetime.fromtimestamp(we).strftime('%m/%d %H:%M')} か別のアカウントで再開（{len(sids)} 件）")
    jsave(ACCT_F, st)


def _jsonl_cwd(p):
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            for i, ln in enumerate(f):
                if i > 200: break
                if '"cwd"' not in ln: continue
                try:
                    o = json.loads(ln)
                    if isinstance(o, dict) and o.get("cwd"): return o["cwd"]
                except ValueError:
                    m = re.search(r'"cwd"\s*:\s*"((?:[^"\\]|\\.)*)"', ln)
                    if m: return json.loads('"' + m.group(1) + '"')
    except Exception: pass
    return None


def account_scan(st, cur, since, prev=None, cut=None):
    """since 以後に書き込まれた記録を，今のアカウントで書かれたものとして記録する（会話とアカウントの対応）．
    切り替えを検知した回は，認証の更新時刻 cut より前の書き込みを前のアカウント prev のものとする"""
    m = st.setdefault("sess", {})
    for p in glob.glob(os.path.join(transcripts_root(), "*", "*.jsonl")):
        sid = os.path.basename(p)[:-6].lower()
        if not UUID_RE.match(sid): continue
        try: mt = os.path.getmtime(p)
        except OSError: continue
        if mt >= since and cur: m[sid] = {"acct": prev if (prev and cut and mt < cut) else cur, "t": mt}
    lim = time.time() - 30 * 86400
    for k in [k for k, v in m.items() if v.get("t", 0) < lim]: del m[k]


def account_targets(st, cur, switch_t, active_h=None):
    """前のアカウントで動いていた会話のうち，各フォルダで最新・アーカイブされていない・active_h 時間以内に動いたもの"""
    active_h = float(os.environ.get("AROS_ACCT_ACTIVE_H", "12")) if active_h is None else active_h
    best = {}; lim = time.time() - active_h * 3600; gone = _rot_retired()  # 担当でない会話を最新の選定の前に除く（12/16 磁気の誤送）
    pend = set()  # 交代票が出ている会話（pending は門の期限 1800 秒以内）は二重に出さない（監査 V11-H1）
    for q in glob.glob(os.path.join(ROT_D, "*.json")):
        try:
            o = jload(q)
            if o.get("status") == "accepted" or _rot_inflight(o, resend_s=1800): pend.add(str(o.get("from")).lower())
        except Exception: pass
    for p in glob.glob(os.path.join(transcripts_root(), "*", "*.jsonl")):
        sid = os.path.basename(p)[:-6].lower()
        if not UUID_RE.match(sid): continue
        try: mt = os.path.getmtime(p)
        except OSError: continue
        if mt < lim or sid in gone: continue  # 古い記録は先頭を読まない（監査 V11-L3）
        cwd = _jsonl_cwd(p)
        if not cwd: continue
        k = os.path.normcase(os.path.abspath(cwd))
        if k not in best or mt > best[k][0]: best[k] = (mt, sid, p, cwd)
    out = []
    for mt, sid, p, cwd in best.values():
        if time.time() - mt > active_h * 3600 or not os.path.isdir(cwd): continue
        if os.path.exists(os.path.join(os.path.dirname(p), sid, "archived.json")): continue
        rec = st.get("sess", {}).get(sid)
        old = (rec["acct"] != cur) if rec else (mt < switch_t)  # 記録の無い会話（監視の前）は切り替えの前に書かれたものを前のアカウントとみなす
        if old and sid not in pend: out.append({"sid": sid, "jsonl": p, "cwd": cwd})
    return out


def account_handover(t, wait=None, why="アカウントの切り替え"):
    """1 つの会話を，そのフォルダの窓の新しい会話へ引き継ぐ．交代先の受領を wait 秒まで待つ（画面を順に使うため）"""
    import urllib.parse
    wait = float(os.environ.get("AROS_ACCT_WAIT", "240")) if wait is None else wait
    cwd = t["cwd"]; root = cwd if os.path.exists(pj_path(cwd)) else None
    tag = "A" + hashlib.sha256(f"{t['sid']}{now()}{os.getpid()}".encode()).hexdigest()[:8]
    me = os.path.join(root, ".aros", "aros.py") if root and os.path.isfile(os.path.join(root, ".aros", "aros.py")) else os.path.abspath(__file__)
    rec = {"tag": tag, "from": t["sid"], "root": root, "t": time.time(), "status": "pending", "aros": me.replace("\\", "/"), "why": why}
    os.makedirs(ROT_D, exist_ok=True); rp = os.path.join(ROT_D, tag + ".json"); jsave(rp, rec)
    src = t["jsonl"].replace("\\", "/")
    head_ = ((f"前の会話（{t['sid'][:8]}）は Claude Code のアカウントの切り替えで続けられなくなった（会話は始めたアカウントでしか続けられない）ため，新しい会話で引き継ぐ．" if why == "アカウントの切り替え" else
              f"前の会話（{t['sid'][:8]}）は利用制限で止まり，解除の後にその会話へ再開の指示を届けられなかったため，新しい会話で引き継ぐ．")
             + f"最初に `python -X utf8 \"{rec['aros']}\" takeover {tag}` を実行して受領する．"
             + ("このフォルダの CLAUDE.md・management/NOW.md・management/HANDOFF.md の最後の項を読み，" if root else "")
             + f"前の会話の記録 {src} の末尾（最後のユーザーの発言と，最後に行っていた作業・未完了の作業）を読んで状況を復元し，確認を挟まず続きに着手する．"
             f"最後のユーザーの発言が届かずに終わっていれば，その発言への対応から始める．（交代票 {tag}）")
    try:
        ok_, fmsg = focus_folder(cwd)
        if not ok_:
            with locked(rp):
                r = jload(rp); r.update(status="expired", expired_t=time.time(), why=fmsg); jsave(rp, r)
            return f"{t['sid'][:8]}：未成立（{fmsg}）"
        try: res = fmsg + "．" + (sidebar_send(head_, cwd, tag, t['sid']) if CFG.get("rotate_sidebar", True) else open_uri("vscode://anthropic.claude-code/open?prompt=" + urllib.parse.quote(head_)) + "．" + autosend(tag, folder=cwd))
        except Exception as e:  # 送信の失敗で票を pending のまま残さない（次の周回で積み直す）．12/16：クリップボードの時間切れ（Refuse 以外）で票が 30 分 pending に残り，再試行が止まった
            with locked(rp):
                r = jload(rp)
                if r.get("status") == "pending": r.update(status="expired", expired_t=time.time(), why=f"{type(e).__name__}: {e}"); jsave(rp, r)
            return f"{t['sid'][:8]}：未成立（{e}）" if isinstance(e, Refuse) else f"{t['sid'][:8]}：失敗（{type(e).__name__}: {e}）"
    finally: gui_release()
    end = time.time() + wait
    while time.time() < end:
        if jload(rp).get("status") == "accepted": return f"{t['sid'][:8]}（{cwd}）：成立．{res}"
        time.sleep(3)
    return f"{t['sid'][:8]}（{cwd}）：{wait:.0f} 秒以内に受領なし（票は pending のまま．遅れて受領すれば成立）．{res}"


# ---------- スレッドの名前と一覧の整理（12/15 ユーザー「名前の適切な改名（AROS開発，研究，ライト，EMS開発などと明瞭な名前に）が
# できていない問題を全スレッドで解決して．アーカイブ問題も」「全スレッドの最新のみの表示，それ以外のアーカイブ．常に維持する」） ----------
# 原因 1：交代で新しい会話ができるたびに，拡張の自動の題（ai-title：「続きの作業」など）になり，手で付けた名前が引き継がれなかった．
# 原因 2：拡張は archived.json の時刻より後に記録へ書き込みがあると再び一覧に出す．Claude Code は会話を閉じる・再読込のときに会計の行
#   （cost-state など）を書き足すため，アーカイブした会話が一覧に戻った．また交代の前からある古い会話は一度もアーカイブされていなかった．
# 対策：常駐の監視（account-watch）が毎分，各テーマの記録の置き場所を見て，最新の会話にテーマの名前を付け，それ以外の静止した会話を
#   アーカイブし直す（LLM を使わない）．動いている会話の名前は門（ctx_guard.ensure_title）が PreToolUse の度に保つ．
TITLE_TAIL = 48 * 1024
TIDY_IDLE = float(os.environ.get("AROS_TIDY_IDLE", "1800"))  # 最新でない会話は，最後の発言からこの秒数だけ止まればアーカイブする
DEFAULT_NAMES = {"AROS": "AROS開発"}


def thread_name(root):
    pj = jload(pj_path(root)); nm = pj.get("thread_name")
    if nm: return nm
    t = re.sub(r"[（(].*?[）)]", "", pj.get("title") or os.path.basename(root)).strip()
    return DEFAULT_NAMES.get(os.path.basename(os.path.abspath(root)), t[:16] or os.path.basename(root))


def theme_transcript_dir(root):
    """Claude Code の記録の置き場所（作業フォルダの英数字以外を - に置き換えた名前．大文字小文字は区別しない）"""
    want = re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(root)).lower()
    try:
        for d in os.listdir(transcripts_root()):
            if d.lower() == want: return os.path.join(transcripts_root(), d)
    except OSError: pass
    return None


def _tail(p, n=TITLE_TAIL):
    with open(p, "rb") as f:
        f.seek(0, 2); z = f.tell(); f.seek(max(0, z - n)); return f.read()


def last_activity(p):
    """最後の利用者・応答の発言の時刻（会計の行などの書き足しは数えない）．見つからなければ更新時刻"""
    try:
        for ln in reversed(_tail(p, 512 * 1024).split(b"\n")):
            if b'"type":"user"' not in ln and b'"type":"assistant"' not in ln: continue
            m = re.search(rb'"timestamp":"([^"]+)"', ln)
            if m:
                try: return datetime.datetime.fromisoformat(m.group(1).decode().replace("Z", "+00:00")).timestamp()
                except ValueError: continue
    except OSError: pass
    try: return os.path.getmtime(p)
    except OSError: return 0.0


def _archived_at(sdir, sid):
    try:
        a = jload(os.path.join(sdir, sid, "archived.json"))
        if not a.get("archived"): return None
        return datetime.datetime.fromisoformat(str(a["at"]).replace("Z", "+00:00")).timestamp()
    except Exception: return None


def name_session(p, nm, sid=None):
    """記録の末尾に名前の行が無ければ 1 行書き足す．行の途中（書き込み中）なら書かない"""
    sid = sid or os.path.basename(p)[:-6]
    key = ('"customTitle":' + json.dumps(nm, ensure_ascii=False)).encode("utf-8")
    tail = _tail(p)
    if key in tail or not tail.endswith(b"\n"): return False
    with open(p, "ab") as f:
        f.write((json.dumps({"type": "custom-title", "customTitle": nm, "sessionId": sid}, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
    return True


def _rot_inflight(o, tnow=None, resend_s=6 * 3600):
    """交代の途中の票か（予約・門の期限 1800 秒以内の pending・窓の再読み込みでの送り直しを待つ失効票（6 時間））．票 17：交代元を整理でアーカイブせず，二重の交代先も作らない"""
    tnow = time.time() if tnow is None else tnow; st_ = o.get("status")
    if st_ == "reserved" or (st_ == "pending" and tnow - o.get("t", 0) < 1800): return True
    rs = o.get("resend")
    return st_ == "expired" and bool(rs) and tnow - rs.get("t", 0) <= resend_s and not (o.get("resend_attempts", 0) >= 1 and not o.get("resend_done"))

def tidy_threads(roots=None, dry=False, idle=None):
    """各テーマの一覧を，名前つきの最新の会話 1 件だけにする．最新でない会話は，最後の発言から idle 秒止まり，記録が 180 秒静止したものだけを
    アーカイブ（し直す）．交代の途中の会話（pending の票の交代元）と，記録が書き込み中のものには触れない"""
    idle = TIDY_IDLE if idle is None else idle; out = []; tnow = time.time()
    if roots is None: roots = [t["path"] for t in sdb().execute("select path from themes")]
    pend = set()
    for q in glob.glob(os.path.join(ROT_D, "*.json")):
        try:
            o = jload(q)
            if _rot_inflight(o, tnow): pend.add(str(o.get("from")).lower())
        except Exception: pass
    for root in roots:
        sdir = theme_transcript_dir(root)
        if not sdir or not os.path.exists(pj_path(root)): continue
        nm = thread_name(root); ss = []
        for p in glob.glob(os.path.join(sdir, "*.jsonl")):
            sid = os.path.basename(p)[:-6].lower()
            if not UUID_RE.match(sid): continue
            try: mt = os.path.getmtime(p)
            except OSError: continue
            ss.append((last_activity(p), mt, sid, p))
        if not ss: continue
        ss.sort(reverse=True); la0, mt0, sid0, p0 = ss[0]
        a0 = _archived_at(sdir, sid0)
        if tnow - mt0 >= 60 and not (a0 is not None and mt0 <= a0 + 1):  # アーカイブ済みの会話に書けば一覧に戻るので書かない  # 動いている会話は門が名前を保つ．外からは書き込みの止まった記録にだけ書く（行の混線を防ぐ）
            key = ('"customTitle":' + json.dumps(nm, ensure_ascii=False)).encode("utf-8")
            if (key not in _tail(p0)) if dry else name_session(p0, nm, sid0): out.append(f"{nm}：最新 {sid0[:8]} に名前を付けた")
        for la, mt, sid, p in ss[1:]:
            at = _archived_at(sdir, sid)
            if at is not None and mt <= at + 1: continue  # アーカイブ済み
            if sid in pend or tnow - la < idle or tnow - mt < 180: continue
            if not dry:
                os.makedirs(os.path.join(sdir, sid), exist_ok=True)
                jsave(os.path.join(sdir, sid, "archived.json"), {"archived": True, "at": datetime.datetime.now().astimezone().isoformat(timespec="milliseconds")})
            out.append(f"{nm}：{sid[:8]} をアーカイブ{'し直した' if at is not None else 'した'}")
    return out


def screen_usable():
    """画面の操作（前面化・キー入力）ができるか：この会話が接続中（WTSActive）で，入力の机が Default（ロックの Winlogon でない）．
    12/15 ユーザー「RDP 接続されていない時や，画面を明示的に操作できない時も，その切り替えは出来るようにして」：
    使えない間は引き継ぎを積み，使えるようになった瞬間に実行する（失敗の回数を消費しない）"""
    if os.name != "nt" or os.environ.get("AROS_SCREEN_ASSUME"): return os.environ.get("AROS_SCREEN_ASSUME", "1") == "1"
    try:
        import ctypes
        k, u, w = ctypes.windll.kernel32, ctypes.windll.user32, ctypes.windll.wtsapi32
        sid = ctypes.c_ulong(); k.ProcessIdToSessionId(k.GetCurrentProcessId(), ctypes.byref(sid))
        buf = ctypes.c_void_p(); n = ctypes.c_ulong()
        if os.environ.get("AROS_WTS_STATE") or w.WTSQuerySessionInformationW(None, sid.value, 8, ctypes.byref(buf), ctypes.byref(n)):  # 8＝WTSConnectState．試験は AROS_WTS_STATE で差し替える
            if os.environ.get("AROS_WTS_STATE"): st_ = int(os.environ["AROS_WTS_STATE"])
            else: st_ = ctypes.cast(buf, ctypes.POINTER(ctypes.c_int))[0]; w.WTSFreeMemory(buf)
            if st_ != 0: return _secure_screen(sid.value, f"切断（状態 {st_}）") if _tscon_ok() else False  # 0＝WTSActive 以外（切断 4 など）．票 21：管理者の監視はコンソールへ付け替えて画面を確保する
        h = u.OpenInputDesktop(0, False, 0x0100)
        if not h: return False
        nm = ctypes.create_unicode_buffer(256); ok = u.GetUserObjectInformationW(h, 2, nm, 512, ctypes.byref(n)); u.CloseDesktop(h)
        if not (bool(ok) and nm.value.lower() == "default"): return False
        if not screen_rendering():  # 票 21：RDP のクライアントの最小化は WTSActive のまま描画が止まり，自動の入力が届かない（12/17 ユーザーの検証で判明）
            return _secure_screen(sid.value, "描画の停止（クライアントの最小化）") if _tscon_ok() else False
        return True
    except Exception: return True  # 判定できなければ従来どおり試す


def screen_rendering():
    """画面が描かれているか：画面の格子 48 点の画素を読む．全点が取得不能（CLR_INVALID）なら描画の停止（RDP のクライアントの最小化）．
    全点が黒のときは，黒い全画面の表示と区別するため，入力の無い時間が AROS_RENDER_IDLE 秒（既定 120）以上で，
    3 秒後に測り直しても全点が黒の場合だけ停止とみなす（監査 V-21-2：誤判定の tscon は接続中の利用者を締め出す）．
    試験では AROS_RENDER_ASSUME（1／0）で差し替える"""
    if os.environ.get("AROS_RENDER_ASSUME"): return os.environ["AROS_RENDER_ASSUME"] == "1"
    if os.name != "nt": return True
    try:
        px = _sample_pixels()
        if px is None or px <= {0xFFFFFFFF}: return False
        if px != {0}: return True
        if _idle_sec() < float(os.environ.get("AROS_RENDER_IDLE", "120")): return True
        time.sleep(float(os.environ.get("AROS_RENDER_RECHECK", "3")))
        px2 = _sample_pixels()
        return not (px2 is None or px2 <= {0xFFFFFFFF} or px2 == {0})
    except Exception: return True


def _sample_pixels():
    """画面の格子 48 点の画素の集合（取得できなければ None）"""
    import ctypes
    u, g = ctypes.windll.user32, ctypes.windll.gdi32
    g.GetPixel.restype = ctypes.c_uint32
    dc = u.GetDC(0)
    if not dc: return None
    try:
        w, h = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
        if w <= 0 or h <= 0: return None
        return {g.GetPixel(dc, x, y) for x in range(w // 16, w, max(1, w // 8)) for y in range(h // 12, h, max(1, h // 6))}
    finally: u.ReleaseDC(0, dc)


def _idle_sec():
    """最後のキー・マウスの入力からの秒数（取得できなければ 0＝操作中とみなし付け替えない）"""
    try:
        import ctypes
        class LII(ctypes.Structure): _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
        li = LII(); li.cbSize = ctypes.sizeof(LII)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)): return 0.0
        return ((ctypes.windll.kernel32.GetTickCount() - li.dwTime) & 0xFFFFFFFF) / 1000.0
    except Exception: return 0.0


def _is_admin():
    if os.environ.get("AROS_ADMIN_ASSUME"): return os.environ["AROS_ADMIN_ASSUME"] == "1"
    try:
        import ctypes; return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception: return False


def _tscon_ok():
    """コンソールへの付け替えを試してよいか：管理者の権限（常駐の監視をタスクの最上位の権限で動かす）で，AROS_TSCON が 0 でない"""
    return os.environ.get("AROS_TSCON", "1") != "0" and _is_admin()


_TSCON_T = [0.0]


def _secure_screen(sid, why):
    """票 21（12/17 ユーザー「画面に依存しない切り替えは必ず実現」）：RDP の切断・最小化の間，この画面を tscon で PC 本体のコンソールへ付け替える．
    コンソールの画面は RDP なしで WTSActive のまま描画が続くので，交代の貼り付け・送信ができる．付け替えは 120 秒に 1 回まで．
    利用者の次の RDP 接続はこの画面へ普通に再接続する．副作用：PC 本体のモニターにロックされていない画面が映る（ログに残す）"""
    if time.time() - _TSCON_T[0] < float(os.environ.get("AROS_TSCON_EVERY", "120")): return False
    _TSCON_T[0] = time.time()
    exe = os.environ.get("AROS_TSCON_EXE") or os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "tscon.exe")
    try:
        r = subprocess.run([exe, str(sid), "/dest:console"], capture_output=True, timeout=30)
        rc = r.returncode; err = (r.stdout + r.stderr).decode("cp932", "replace").strip()[:200]
    except Exception as e: rc, err = -1, f"{type(e).__name__}: {e}"
    _tscon_log(f"画面を確保：{why}．tscon {sid} /dest:console → {'成功' if rc == 0 else '失敗 ' + str(rc) + ' ' + err}")
    if rc != 0: return False
    time.sleep(float(os.environ.get("AROS_TSCON_SETTLE", "3")))  # 付け替えの後に描画が戻るまで待つ
    return os.environ.get("AROS_SCREEN_AFTER_TSCON", "") == "1" or _screen_after_tscon()


def _screen_after_tscon():
    try:
        import ctypes
        k, w = ctypes.windll.kernel32, ctypes.windll.wtsapi32
        sid = ctypes.c_ulong(); k.ProcessIdToSessionId(k.GetCurrentProcessId(), ctypes.byref(sid))
        buf = ctypes.c_void_p(); n = ctypes.c_ulong()
        if w.WTSQuerySessionInformationW(None, sid.value, 8, ctypes.byref(buf), ctypes.byref(n)):
            st_ = ctypes.cast(buf, ctypes.POINTER(ctypes.c_int))[0]; w.WTSFreeMemory(buf)
            if st_ != 0: return False
        return screen_rendering()
    except Exception: return False


def _tscon_log(m):
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(os.path.join(STATE_DIR, "tscon.log"), "a", encoding="utf-8") as f: f.write(f"{now()} {m}\n")
    except Exception: pass


RES_F = os.path.join(STATE_DIR, "resource.json")
_RES = {}
RES_KEEP = {"code.exe", "code", "claude.exe", "claude", "opera.exe", "explorer.exe", "conhost.exe", "openconsole.exe", "windowsterminal.exe",
            "chrome.exe", "msedge.exe", "firefox.exe", "chrome", "firefox"}  # 利用者が触れる窓・会話そのものは下げない（ブラウザ：監査 V19-L4）
_RES_LOG = []  # 背景の見張りの記録（主の周回が取り出す）
_RES_TH = None


def _res_level(v, W):  # 優先度を「低さ」の段に直す（大きいほど低い）．Windows の優先度の定数は大小が段と一致しない
    if not W: return v
    import psutil
    return {psutil.NORMAL_PRIORITY_CLASS: 0, psutil.BELOW_NORMAL_PRIORITY_CLASS: 1, psutil.IDLE_PRIORITY_CLASS: 2}.get(v)


def _res_value(lv, W):
    if not W: return lv
    import psutil
    return (psutil.NORMAL_PRIORITY_CLASS, psutil.BELOW_NORMAL_PRIORITY_CLASS, psutil.IDLE_PRIORITY_CLASS)[lv]


def _resource_tick(st, log, now_t=None):
    """PC の資源を見張り，利用者の操作を妨げない（12/16 ユーザー「PC のメモリや CPU などはユーザーの操作を完全に妨げないように監視する」）．
    - 会話（claude）が起動した子孫のプロセス（試験・計算・MCP・シェル）は常に優先度を「通常より下」・I/O を「低」にする（利用者の前面のアプリが常に先に CPU・ディスクを得る）．
    - CPU の逼迫（90 % 以上が 2 回続く）の間は，それらを「アイドル」に下げ，解ける（75 % 未満が 2 回続く）と下げる前の値を上限に戻す（監査 V19-M2：意図したアイドルは上げない）．
    - 親子は ppid と作成時刻で辿る（親が子より後にできていれば PID の再利用なので辿らない．監査 V19-H1）．
    - 一度扱ったプロセスは（pid，作成時刻）で覚え，段が変わる時だけ触る（毎回の OpenProcess を避ける．監査 V19-M1）．
    - メモリの逼迫（コミットの余裕が下限未満か物理メモリ 92 % 以上）は，上位のプロセスと共に記録する（内部エージェントの起動は門と hook が止める）．
    プロセスは終了させない（他者の作業を壊さない）．状態は ~/.aros/resource.json"""
    try: import psutil
    except ImportError:
        if not _RES.get("no_psutil"):
            _RES["no_psutil"] = True
            try: jsave(RES_F, {"t": now(), "error": "psutil が無いので資源の見張りは動いていない（pip install psutil）"})  # 黙って返さない（監査 V19-L3）
            except Exception: pass
        return
    now_t = time.time() if now_t is None else now_t
    cpu = psutil.cpu_percent(interval=None); vm = psutil.virtual_memory(); cf = commit_free_gb()
    r = _RES  # 状態はプロセス内に持つ（st は周回ごとにファイルから読み直され，連続回数が残らない）
    was = r.get("cpu_p", False)
    r["hot"] = r.get("hot", 0) + 1 if cpu >= float(os.environ.get("AROS_CPU_HOT", "90")) else 0
    r["cool"] = r.get("cool", 0) + 1 if cpu < float(os.environ.get("AROS_CPU_COOL", "75")) else 0
    cpu_p = (r["hot"] >= 2) if not was else not (r["cool"] >= 2)  # ヒステリシス：入るのは 90 % 以上 2 回，出るのは 75 % 未満 2 回（監査 V19-M1）
    mem_p = (cf is not None and cf < MIN_COMMIT_GB) or vm.percent >= float(os.environ.get("AROS_MEM_HOT", "92"))
    since = now_t - r.get("scan_t", -1e9)
    flip = cpu_p != was or mem_p != r.get("mem_p", False)
    if since < float(os.environ.get("AROS_RES_SCAN_S", "60")) and not (flip and since >= float(os.environ.get("AROS_RES_MIN_S", "20"))): return  # 反転でも最短間隔は空ける
    r["scan_t"] = now_t
    W = os.name == "nt"
    want = (2 if cpu_p else 1) if W else (19 if cpu_p else 10)
    me = os.getpid(); n = 0; seen = set()
    info = {}  # 全プロセスを 1 回だけ走査して親子の対応を作る（会話ごとに children(recursive) を呼ぶと 1 回 22 秒かかった．12/16）
    for p in psutil.process_iter(["pid", "ppid", "name"]):
        info[p.info["pid"]] = (p.info["ppid"], (p.info["name"] or "").lower(), p)
    ctc = {}
    def ctime(pid):  # 作成時刻は辿った鎖の上だけで取る（全件で取ると重い）
        if pid not in ctc:
            try: ctc[pid] = info[pid][2].create_time()
            except Exception: ctc[pid] = None
        return ctc[pid]
    def under_claude(pid):
        chain, k, hop = [pid], info.get(pid, (None,))[0], 0
        while k and hop < 64:
            e = info.get(k)
            if not e: return False
            chain.append(k)
            if e[1] in ("claude.exe", "claude"): break
            if e[1] in RES_KEEP: return False  # 利用者のアプリ（VS Code・ブラウザ等）の子孫は触らない（監査 V22-M5）
            k, hop = e[0], hop + 1
        else: return False
        for c_, p_ in zip(chain, chain[1:]):  # 親が子より後にできていれば PID の再利用（例：Outlook の親の PID を後の claude が再利用）
            tc, tp = ctime(c_), ctime(p_)
            if tc is None or tp is None or tp > tc + 1: return False
        return True
    if "mine" not in r:  # 再起動しても下げる前の値を失わない（監査 V22-H1：失うと下げたものを「意図したアイドル」と誤認する）
        try: r["mine"] = {tuple(json.loads(k)): v for k, v in (jload(RES_F + ".mine") or {}).items()}
        except Exception: r["mine"] = {}
    mine = r["mine"]  # (pid, 作成時刻) → [下げる前の段（触らない印は None）, 今の段]
    base = 1 if W else 10
    for pid, (pp, nm, c) in info.items():
        if pid == me or nm in RES_KEEP or not under_claude(pid): continue
        key = (pid, ctime(pid)); seen.add(key)
        try:
            e = mine.get(key)
            if e is None:
                lv = _res_level(c.nice(), W)
                if lv is None or (not W and lv < 0): mine[key] = [None, None]; continue  # 高い優先度を意図して付けたものは触らない
                pe = mine.get((pp, ctime(pp))) if pp in info else None
                plv = pe[1] if pe and pe[1] is not None else None
                if plv is None and pp in info and info[pp][1] not in ("claude.exe", "claude"):
                    try: plv = _res_level(info[pp][2].nice(), W)
                    except Exception: plv = None
                e0 = lv if (lv <= base or plv is None or lv > plv) else base  # 親から継いだ低さ（逼迫中に生まれた子）は意図でない：戻す上限は通常より下（監査 V22-H1）
                e = mine[key] = [e0, lv]
                if W and hasattr(psutil, "IOPRIO_LOW"):
                    try:
                        if c.ionice() == psutil.IOPRIO_NORMAL: c.ionice(psutil.IOPRIO_LOW)
                    except Exception: pass  # I/O の失敗で優先度の調整を諦めない（監査 V22-H2）
            if e[0] is None: continue
            d = max(e[0], want)  # 下げる前より高くはしない（意図したアイドルを上げない）
            if d != e[1]: c.nice(_res_value(d, W)); e[1] = d; n += 1
        except Exception: continue  # 一時的な失敗は次の走査で再び試す（永久に対象外にしない．監査 V22-H2）
    for k in [k for k in mine if k not in seen]: del mine[k]  # 終わったプロセスを忘れる
    try: jsave(RES_F + ".mine", {json.dumps(list(k)): v for k, v in mine.items()})
    except Exception: pass
    if mem_p and not r.get("mem_p"):
        top = []
        for p in psutil.process_iter(["name", "memory_info"]):
            try: top.append(((p.info["name"] or "?"), p.info["memory_info"].private if W and hasattr(p.info["memory_info"], "private") else p.info["memory_info"].rss))
            except Exception: pass
        agg = {}
        for k, v in top: agg[k] = agg.get(k, 0) + v
        tops = "，".join(f"{k} {v / 2 ** 30:.1f} GB" for k, v in sorted(agg.items(), key=lambda x: -x[1])[:4])
        log.append(f"メモリの逼迫（コミットの余裕 {cf if cf is None else round(cf, 1)} GB，物理 {vm.percent:.0f} %）：{tops}"); r["mem_top"] = tops
    if cpu_p != was: log.append(f"CPU の逼迫{'：会話の子のプロセスをアイドルの優先度へ下げた' if cpu_p else 'が解けた：下げる前の優先度（上限は通常より下）へ戻した'}（{cpu:.0f} %）")
    r.update(cpu_p=cpu_p, mem_p=mem_p)
    try: jsave(RES_F, {"t": now(), "cpu_pct": cpu, "mem_pct": vm.percent, "commit_free_gb": None if cf is None else round(cf, 2), "min_commit_gb": MIN_COMMIT_GB,
                       "cpu_pressure": cpu_p, "mem_pressure": mem_p, "lowered_now": n, "children": len(seen), "mem_top": r.get("mem_top") if mem_p else None,
                       "scan_s": round(time.time() - (now_t if now_t > 1e9 else time.time()), 1), "error": r.get("error")})
    except Exception: pass


def _resource_bg():
    """資源の見張りを背景の糸で回す（走査が CPU 逼迫時に 58 秒かかり，引き継ぎ・制限の解除の検知を止めた．監査 V19-M1）．
    前回が終わっていなければ待たずに戻る．記録は _RES_LOG に積み，例外は resource.json に残す（監査 V19-L3）"""
    global _RES_TH
    import threading
    if _RES_TH is not None and _RES_TH.is_alive(): return
    def run():
        try: _RES.pop("error", None); _resource_tick({}, _RES_LOG)  # 成功した周回の書き込みに前回の error を残さない（監査 V23-L2）
        except Exception as e:
            _RES["error"] = [now(), f"{type(e).__name__}: {e}"]
            try: cur = jload(RES_F) if os.path.exists(RES_F) else {}  # jload は引数 1 つ（2 つ渡して必ず失敗し，error が残らなかった．監査 V23-M1）
            except Exception: cur = {}
            try: jsave(RES_F, dict(cur if isinstance(cur, dict) else {}, error=_RES["error"]))
            except Exception as e2: print(f"{now()} 資源の見張りの失敗を記録できない：{type(e2).__name__}: {e2}", file=sys.stderr)
    _RES_TH = threading.Thread(target=run, daemon=True, name="aros-resource"); _RES_TH.start()


def account_watch(once=False, interval=None):
    """常駐の監視（LLM を使わない．~/.claude.json と記録の更新時刻を読むだけ）．多重起動しない"""
    interval = float(os.environ.get("AROS_ACCT_INTERVAL", "15")) if interval is None else interval
    os.makedirs(STATE_DIR, exist_ok=True)
    if not once:
        if sys.stderr is None or sys.stdout is None:  # pythonw（タスクの起動）では出力先が無く，落ちた理由が残らなかった（12/15）
            lp = os.path.join(STATE_DIR, "account_watch.log")
            if os.path.exists(lp) and os.path.getsize(lp) > 1_000_000: os.replace(lp, lp + ".old")  # 肥大させない（監査 V12-L2）
            lf = open(lp, "a", encoding="utf-8", buffering=1)
            sys.stdout = sys.stdout or lf; sys.stderr = sys.stderr or lf; print(f"{now()} 起動 pid {os.getpid()}", file=sys.stderr)
        os.environ.setdefault("AROS_SESSION", f"acct-watch-{os.getpid()}")  # 画面の錠の所有者を区別する（監査 V11-L1）
        if os.name == "nt":  # 多重起動の防止は名前つきの mutex（pid の再利用・同時起動に強い．監査 V11-M5）
            import ctypes
            global _ACCT_MUTEX
            _ACCT_MUTEX = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\AROS_account_watch")
            if ctypes.windll.kernel32.GetLastError() == 183: return "既に動いている"
        open(os.path.join(STATE_DIR, "account_watch.pid"), "w").write(str(os.getpid()))
    st = {}
    log = []
    if not once: _watch_reload_if_changed()  # 起動時の指紋を基準にする（監査 V15-B4）
    while True:
        try:
            try: st = jload(ACCT_F) if os.path.exists(ACCT_F) else {}  # 毎回読み直す（手動の実行と状態を共有する．監査 V11-H1）
            except Exception:  # 破損していれば退避して続ける（監査 V11-H3）
                try: os.replace(ACCT_F, ACCT_F + ".broken")
                except OSError: pass
                st = {}
            try: _quota_tick(st, log)  # 票 18：切り替えの引き継ぎより先に停止の印を外す（受領が門に拒まれない）
            except Exception as e: log.append(f"5 時間枠の見張りで例外：{type(e).__name__}: {e}")
            _account_tick(st, log)
            try: _rc_tick(st, log)  # 票 19：アカウントに応じて Remote Control を切り替える
            except Exception as e: log.append(f"Remote Control の切り替えの見張りで例外：{type(e).__name__}: {e}")
            _limit_tick(st, log)
            if not once:
                try: _reserve_tick(st, log)  # 票 16：切断中の交代の予約を画面の復帰で実行
                except Exception as e: st["reserve_error"] = [now(), f"{type(e).__name__}: {e}"]
                try: _resend_tick(st, log)
                except Exception as e: st["resend_error"] = [now(), f"{type(e).__name__}: {e}"]
            if not once:  # 手動の 1 回の実行と試験では本物のプロセスに触れない
                _resource_bg()  # 背景の糸で回す（周回を止めない）
                while _RES_LOG: print(f"{now()} {_RES_LOG.pop(0)}", file=sys.stderr)  # 常駐の記録（account_watch.log）へ出す．log へ積むと出力されずに溜まった（監査 V22-M2）
            if time.time() - st.get("tidy_t", 0) >= float(os.environ.get("AROS_TIDY_INTERVAL", "60")):  # 一覧の整理（名前・アーカイブ）を常に保つ
                st["tidy_t"] = time.time(); m = tidy_threads()
                if m: log += m; st.setdefault("tidy", []).extend([now(), x] for x in m); st["tidy"] = st["tidy"][-200:]
                jsave(ACCT_F, st)
        except Exception as e:  # 監視を例外で止めない（理由は状態ファイルに残す）
            st["error"] = [now(), f"{type(e).__name__}: {e}"]
            try: jsave(ACCT_F, st)
            except Exception: pass
        if once: return "\n".join(log) or f"切り替えなし（アカウント {acct_now()}）"
        while log: print(f"{now()} {log.pop(0)}", file=sys.stderr)  # 常駐では周回ごとに記録へ出して空にする（溜めない．監査 V19-L2）
        time.sleep(interval)
        _watch_reload_if_changed()


_WATCH_SRC = None
_WATCH_NEW = None


def _folder_last(folder, frm):
    """同じテーマのフォルダの全ての会話の記録（交代元を含む）と交代元の門の記録の最新の時刻（窓の再読み込みは同じ窓の全ての会話を止める．監査 V20-H2）"""
    ts = [_last_call(frm)]
    key_ = _proj_key(folder) if folder else None
    for q in glob.glob(os.path.join(transcripts_root(), "*", "*.jsonl")):
        try:
            if os.path.basename(q)[:-6] == str(frm) or (key_ and os.path.basename(os.path.dirname(q)).lower() == key_.lower()): ts.append(os.path.getmtime(q))
        except OSError: pass
    return max(ts)


def _window_ready(nm, timeout):
    """再読み込みの後，前面の窓の題名がテーマのフォルダ名に戻り，窓が応答する（IsHungAppWindow が偽）まで待つ（監査 V20-M6）"""
    import ctypes
    u = ctypes.windll.user32; t0 = time.time(); time.sleep(min(10.0, timeout))
    while time.time() - t0 < timeout:
        t = _fg_title()
        if "Visual Studio Code" in t and _title_has(t, nm) and not u.IsHungAppWindow(u.GetForegroundWindow()): time.sleep(8.0); return True
        time.sleep(2.0)
    return False


def _resend_tick(st, log, idle_need=None):
    """拡張ホストの停止で交代の指示文が届かなかった票（resend つき）を，窓を再読み込みして送り直す（12/16）．独立監査 V20 を反映：
    - 再読み込みは同じ窓の全ての会話・端末を止めるので，交代元の門の記録と同じフォルダの全ての会話の記録が idle_need 秒（既定 AROS_IDLE_TAKEOVER＝600）更新されず，
      交代元に受領待ちの票・失効票より新しい票が無く，利用者の入力が 30 秒止まっている時だけ行う（H1・H2）．
    - 票の番号を含む会話が既にあれば送り直さない（M5）．再読み込みの打鍵の前に回数を保存し，1 票 1 回まで．その手前の失敗（錠・前面の窓）は次の周回で再試行（M3・M4）．
    - 票ごとに例外を捕らえ，他の票と監視を止めない（M3）"""
    if os.environ.get("AROS_NO_OPEN") or os.name != "nt": return
    idle_need = float(os.environ.get("AROS_RESEND_IDLE", os.environ.get("AROS_IDLE_TAKEOVER", "600"))) if idle_need is None else idle_need
    tickets = []
    for q in glob.glob(os.path.join(ROT_D, "*.json")):
        try: tickets.append((q, jload(q)))
        except Exception: pass
    for q, r in tickets:
        rs = r.get("resend"); tag = r.get("tag"); frm = r.get("from"); folder = (rs or {}).get("folder")
        if r.get("status") != "expired" or not rs or r.get("resend_done") or r.get("resend_attempts", 0) >= 1 or time.time() - rs.get("t", 0) > 6 * 3600: continue
        try:
            if any(o.get("from") == frm and o.get("t", 0) > r.get("t", 0) for _, o in tickets): continue  # 交代元が新しい交代を試した：古い票は送らない
            if _pending_from(frm) or _accepted_from(frm): continue
            if time.time() - _folder_last(folder, frm) < idle_need or _idle_s() < 30 or not screen_usable() or gui_busy(): continue
            if _new_transcript(folder, r.get("t", 0) - 5, frm, tag)[0]: continue  # 実は届いていた（受領が遅いだけ）
            nm = os.path.basename(str(folder).rstrip("/\\"))
            if gui_acquire(f"AROS 交代 {tag} の送り直し（窓の再読み込み）", minutes=5) is False: continue
            try:
                ok_, fmsg = focus_folder(folder)
                t = _fg_title()
                if not ok_ or "Visual Studio Code" not in t or not _title_has(t, nm): continue  # 再試行（前面の窓が違う・窓が無い）
                with locked(q):
                    r = jload(q)
                    if r.get("status") != "expired" or _accepted_from(frm): continue  # 票 17（監査 V28-中 1）：前面化の間に遅れて届いた交代先が受領した票の窓を再読み込みしない
                    r["resend_attempts"] = r.get("resend_attempts", 0) + 1; jsave(q, r)
                import ctypes
                u = ctypes.windll.user32
                for k in (0x11, 0x12, 0x10): u.keybd_event(k, 0, 0, 0)
                u.keybd_event(0x7B, 0, 0, 0); u.keybd_event(0x7B, 0, 2, 0)   # Ctrl+Alt+Shift+F12：workbench.action.reloadWindow（拡張ホストに依らず効く）
                for k in (0x10, 0x12, 0x11): u.keybd_event(k, 0, 2, 0)
                _mark_own()
                if not _window_ready(nm, float(os.environ.get("AROS_RELOAD_WAIT", "90"))): res = "再読み込みの後に窓が戻らない"
                else:
                    try: res = "再読み込み→" + sidebar_send(rs["prompt"], folder, tag, frm)
                    except Refuse as e: res = f"再読み込み→送り直しの失敗：{e}"
            finally: gui_release()
            with locked(q):
                r = jload(q); r["resend_done"] = [now(), res]; jsave(q, r)
            log.append(f"{now()} 交代票 {tag} の送り直し：{res}"); st.setdefault("resend", []).append([now(), tag, res]); st["resend"] = st["resend"][-50:]
        except Exception as e:
            st["resend_error"] = [now(), tag, f"{type(e).__name__}: {e}"]


def _unclaim(q, why):
    """監視が実行した予約が受領されなかった・送れなかった：試行が AROS_RESERVE_TRIES（既定 3）未満なら予約に戻し，以上なら失効させる"""
    with locked(q):
        r = jload(q)
        if r.get("status") != "pending": return r
        if r.get("exec_n", 0) >= int(os.environ.get("AROS_RESERVE_TRIES", "3")):
            r.update(status="expired", expired_t=time.time(), why=f"予約の実行が {r.get('exec_n')} 回不成立：{why}")
            if "記録が一度もできない" in str(r.get("last_res", "")) and r.get("prompt") and r.get("folder"):  # 票 17（監査 V27-5）：拡張ホストの停止は打ち直しでは届かない．窓の再読み込み（_resend_tick）に任せる
                r["resend"] = {"prompt": r["prompt"], "folder": r["folder"], "t": time.time()}
        else: r.update(status="reserved", why=why)
        jsave(q, r)
    return r


def _reserve_tick(st, log):
    """票 16：切断中に予約された交代（status=reserved）を，画面が使えるようになった周回で実行する（窓の切替・サイドバーへの送信）．
    受領の確認は以後の周回で行い，期限（_rot_lim）までに受領が無く新しい会話の記録も無ければ予約に戻して打ち直す．
    受領済みの交代元の予約・期限切れの予約は失効させる．票ごとに例外を捕らえ，監視を止めない"""
    me = os.environ.get("AROS_SESSION", "acct-watch")
    for q in glob.glob(os.path.join(ROT_D, "*.json")):
        try:
            r = jload(q); tag = r.get("tag"); frm = r.get("from"); folder = r.get("folder")
            if not r.get("prompt") or r.get("status") not in ("reserved", "pending"): continue
            if r.get("status") == "pending":  # 実行済みの予約の受領の確認
                age = time.time() - r.get("exec_t", 0)  # 監視の再起動（PID の変化）・交代元の rotate の強制終了の後も回収する（監査 V27-M1）
                if not ((str(r.get("exec_by") or "").startswith("acct-watch") and age > _rot_lim()) or age > _rot_lim() + float(os.environ.get("AROS_ROTATE_DEADLINE", "570"))): continue
                if _new_transcript(folder, r.get("exec_t", 0) - 5, frm, tag)[0]:  # 届いている：受領は takeover の遅い受領に任せる
                    if age > float(os.environ.get("AROS_LATE_ACCEPT_TTL", str(6 * 3600))):  # 票 17（監査 V27-6）：記録はあるが受領しない会話を毎周回走査し続けない
                        with locked(q):
                            r = jload(q)
                            if r.get("status") == "pending": r.update(status="expired", expired_t=time.time(), why="新しい会話の記録はあるが期限までに受領しない"); jsave(q, r)
                        log.append(f"{now()} 予約の交代票 {tag}：記録はあるが受領なし → 失効")
                    continue
                r = _unclaim(q, "期限までに受領なし"); log.append(f"{now()} 予約の交代票 {tag}：受領なし → {r.get('status')}"); continue
            if time.time() - r.get("reserved_t", r.get("t", 0)) > _RES_TTL or _accepted_from(frm):
                with locked(q):
                    r = jload(q)
                    if r.get("status") == "reserved": r.update(status="expired", expired_t=time.time(), why="予約の期限切れか交代元は既に交代した"); jsave(q, r)
                continue
            if not folder or _pending_from(frm): continue  # 窓を特定できない予約は送らない・他の票が受領待ちなら二つ目を作らない（監査 V27-M2・M3）
            if not screen_usable() or gui_busy() or _idle_s() < float(os.environ.get("AROS_RESERVE_IDLE", "5")): continue
            if r.get("exec_n", 0) and _new_transcript(folder, r.get("exec_t", 0) - 5, frm, tag)[0]: continue  # 前の実行が実は届いていた（二つ目の交代先を作らない）
            if not _claim_reserved(q, me): continue
            try:
                ok_, fmsg = focus_folder(folder)
                if not ok_: res = None; why = fmsg
                else: res = fmsg + "．" + sidebar_send(r["prompt"], folder, tag, frm); why = ""
            except Refuse as e: res = None; why = str(e)
            finally: gui_release()
            if res is None and "が使用中" in why:  # 錠の取り合いに負けただけは試行に数えない
                with locked(q):
                    r = jload(q)
                    if r.get("status") == "pending": r.update(status="reserved", why=why, exec_n=max(0, r.get("exec_n", 1) - 1)); jsave(q, r)
            elif res is None: r = _unclaim(q, why); log.append(f"{now()} 予約の交代票 {tag} の実行の失敗：{why} → {r.get('status')}")
            else:
                with locked(q):  # 票 17（監査 V27-5・V28-中 1）：結果を残す．即失効させず受領の期限まで pending で待ち（交代先の起動は約 100 秒），
                    r = jload(q)  # 期限までに届かず試行の上限で失効させる時に，拡張ホストの停止なら _unclaim が送り直し（resend）を付ける
                    if r.get("status") == "pending": r["last_res"] = res; jsave(q, r)
                log.append(f"{now()} 予約の交代票 {tag} を実行：{res}"); st.setdefault("reserve", []).append([now(), tag, res]); st["reserve"] = st["reserve"][-50:]
        except Exception as e:
            st["reserve_error"] = [now(), str(q), f"{type(e).__name__}: {e}"]


def _watch_reload_if_changed():
    """常駐の監視は起動時のコードで動き続けるため，修正がログオンまで効かなかった（12/15：19:40 起動の監視が，直した後もキューを消す旧版で動いていた）．
    自分のファイルが変わり，同じ指紋が 2 周期続き（書き換えの途中で起動し直さない），構文が正しければ，mutex を放して同じ引数で起動し直す．
    子が mutex を取り pid を書いたのを確かめてから自分は終わる．確かめられなければ mutex を取り直して旧版のまま続ける（監視を 0 本にしない．監査 V15-B1・B2）"""
    global _WATCH_SRC, _WATCH_NEW, _ACCT_MUTEX
    try:
        h = sha_norm(os.path.abspath(__file__))
        if _WATCH_SRC is None: _WATCH_SRC = h; return
        if h == _WATCH_SRC: _WATCH_NEW = None; return
        if _WATCH_NEW != h: _WATCH_NEW = h; return  # 次の周期も同じ指紋なら起動し直す
        import py_compile; py_compile.compile(os.path.abspath(__file__), doraise=True, cfile=os.path.join(STATE_DIR, "aros_watch_check.pyc"))
    except Exception: return  # 書き換えの途中・構文の誤りでは旧版のまま動き続ける
    print(f"{now()} コードの更新を検出：起動し直す", file=sys.stderr)
    nt = os.name == "nt"; import ctypes
    if nt and globals().get("_ACCT_MUTEX"): ctypes.windll.kernel32.CloseHandle(_ACCT_MUTEX); _ACCT_MUTEX = None
    env = {k: v for k, v in os.environ.items() if not k == "AROS_SESSION" or not v.startswith("acct-watch-")}
    argv = [sys.executable] + list(sys.orig_argv[1:]) if hasattr(sys, "orig_argv") else [sys.executable, "-X", "utf8", os.path.abspath(__file__), "account-watch"]
    base = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0); child = None
    for fl in ((base | 0x01000000, base) if nt else (0,)):  # タスクのジョブから外す（親の終了で子が終わらない．監査 V15-B3）．ジョブが許さなければ外さずに起動
        try: child = subprocess.Popen(argv, env=env, cwd=os.getcwd(), close_fds=True, creationflags=fl); break
        except OSError: continue
    pf = os.path.join(STATE_DIR, "account_watch.pid"); end = time.time() + float(os.environ.get("AROS_RELOAD_WAIT", "900"))  # 12/15：メモリの逼迫で子の起動に 3 分半かかり，20 秒では待ちきれず旧版に戻った．12/16：子の起動が 295 秒で 300 秒の待ちに間に合わず，02:27 以降の版（資源の見張り）が常駐に入らなかった
    t_log = time.time()
    while child and time.time() < end and child.poll() is None:
        if time.time() - t_log >= 60: t_log = time.time(); print(f"{now()} 新しい版（pid {child.pid}）の起動を待っている（残り {int(end - time.time())} 秒．この間は引き継ぎ・再開の見張りが止まる）", file=sys.stderr)  # 監査 V19-L1
        try:
            if open(pf).read().strip() == str(child.pid):
                time.sleep(2)  # 子が pid を書いた直後に落ちれば監視が 0 本になるので，生きているのを確かめてから終わる（監査 V16-2）
                if child.poll() is None: os._exit(0)
                break
        except OSError: pass
        time.sleep(0.5)
    print(f"{now()} 起動し直しを確かめられない：旧版のまま続ける", file=sys.stderr)
    _WATCH_SRC = h  # 同じ版で繰り返し起動し直さない
    if nt:
        _ACCT_MUTEX = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\AROS_account_watch")
        if ctypes.windll.kernel32.GetLastError() == 183: os._exit(0)  # 子か周期の起動が既に動いている
        try: open(pf, "w").write(str(os.getpid()))  # mutex を取り直せた時だけ pid を書き戻す（死んだ子の pid を残さない．監査 V16-1・V17-2）
        except OSError: pass


def _limited_successor(x, lim=None):
    """x の会話と同じ作業フォルダに，x より新しく，解除の前の利用制限で止まった会話があるか（引き継ぎ先が制限で受領できないだけなら作り直さない）"""
    t0 = x.get("t0") or (0.0 if x.get("n", 0) > 0 or x.get("tried") else None)  # 旧版で積んだ試行済みの票は t0 が無い：時刻不明として全て見送りの対象にする
    if not x.get("cwd") or t0 is None: return False  # 一度も引き継ぎを試していなければ，同じフォルダの制限中の会話は無関係（監査 V19-M5）
    try: mt0 = os.path.getmtime(x["jsonl"])
    except (OSError, KeyError, TypeError): mt0 = 0
    k0 = os.path.normcase(os.path.abspath(x["cwd"]))
    for t in (limit_targets() if lim is None else lim):
        if t["sid"] == x["sid"] or os.path.normcase(os.path.abspath(t["cwd"])) != k0 or t["reset"] + float(os.environ.get("AROS_LIMIT_GRACE_S", "90")) + 120 <= time.time(): continue  # 見送りは _limit_tick の再開（解除＋猶予）の後まで続ける（監査 V19-M4：空白で二重の会話ができた）
        try:
            if os.path.getmtime(t["jsonl"]) > mt0 and _jsonl_t0(t["jsonl"]) >= t0 - 5: return True  # 試みの後に始まった会話＝自分の引き継ぎ先
        except OSError: pass
    return False


def _jload_safe(p):  # 書き込み途中などで読めない票は空として扱い，周回全体を止めない（監査 V24-L4）
    try: return jload(p) or {}
    except Exception: return {}


def _jsonl_t0(p):
    """記録の最初の行の時刻（会話の開始．Windows の作成時刻は複製で変わるので記録の中身で決める）．読めなければ作成時刻"""
    try:
        with open(p, "rb") as f:
            for _ in range(20):
                ln = f.readline()
                if not ln: break
                m = re.search(rb'"timestamp":\s*"([^"]+)"', ln)
                if m:
                    try: return datetime.datetime.fromisoformat(m.group(1).decode().replace("Z", "+00:00")).timestamp()
                    except ValueError: continue  # 読めない形の時刻は飛ばして次の行を試す（監査 V24-L3）
    except OSError: pass
    return os.path.getctime(p)


def _account_tick(st, log):
    if True:
        cur = acct_now(); tnow = time.time()
        if cur:
            prev = st.get("acct")
            if not prev:  # 初回：直近の全記録を今のアカウントのものとして記録する（往復 A→B→A での誤認を防ぐ．監査 V11-M1）
                account_scan(st, cur, tnow - float(os.environ.get("AROS_ACCT_ACTIVE_H", "12")) * 3600)
            cut = tnow if prev and prev != cur else None  # 切り替えを観測した時刻．前回の走査からの書き込みは前のアカウントに寄せる（監査 V11-M4）
            account_scan(st, cur, st.get("scan_t", tnow) - 1, prev, cut)  # 初回は記録しない（監視の前の書き込みは時刻で判定する）
            st["scan_t"] = tnow
            if prev and prev != cur:
                st.setdefault("switches", []).append([now(), prev, cur]); st["switches"] = st["switches"][-100:]
                q = st.setdefault("queue", [])
                for tg in account_targets(st, cur, cut):
                    if all(x["sid"] != tg["sid"] for x in q): q.append(dict(tg, n=0, acct=cur))
                st["acct"] = cur; st["switch_t"] = cut; jsave(ACCT_F, st)  # 対象を積んでから保存（中断しても次の回に続ける．監査 V11-H2）
            elif prev == cur and tnow - st.get("requeue_t", 0) >= float(os.environ.get("AROS_ACCT_REQUEUE_S", "1800")):
                # 5 回の失敗で外した会話は，旧版の不具合が直っても二度と引き継がれなかった（12/15：灯火・EMS の 2 会話が code の時間切れで捨てられたまま）．
                # 前のアカウントのまま各フォルダで最新の会話を定期的に積み直す（新しい会話ができた・受領済みのものは account_targets が除く）
                st["requeue_t"] = tnow; q = st.setdefault("queue", [])
                sw = st.get("switch_t")
                if sw is None and st.get("switches"):
                    try: sw = datetime.datetime.fromisoformat(st["switches"][-1][0]).timestamp()
                    except Exception: sw = None
                if sw is not None:
                    for tg in account_targets(st, cur, sw):
                        if all(x["sid"] != tg["sid"] for x in q): q.append(dict(tg, n=0, acct=cur)); log.append(f"{tg['sid'][:8]}：引き継ぎを積み直す")
                jsave(ACCT_F, st)
            st["acct"] = cur
            q = [x for x in st.get("queue", []) if x.get("acct") == cur and not _accepted_from(x["sid"]) and x.get("n", 0) < 5]  # 戻った・受領済み・5 回失敗は外す
            busy = q and gui_busy()
            if q and (busy or not screen_usable()):  # 画面が使えない（RDP の切断・ロック）間と，画面の錠を他の会話が持つ間は積んだまま待つ．失敗の回数に数えない（12/15 ユーザー指示．錠の使用中で 3 会話が 5 回の失敗として外れた）
                if st.get("screen_wait") is None: st["screen_wait"] = now(); log.append(f"画面{'は ' + str(busy) + ' が使用中' if busy else 'が使えない'}ので引き継ぎを積んで待つ"); jsave(ACCT_F, st)
                run = []  # キューの q は空にしない（12/15 監査 V14-H1：待ちの間に末尾の保存がキューを空で上書きし，引き継ぎ 3 件が消えた）
            else: st.pop("screen_wait", None); run = q
            lim_ = None  # 制限で止まった会話の一覧は周回で 1 回だけ取る（監査 V19-M3：見送りのたびに 15 秒ごとに全記録を走査した）
            for x in run:
                if any(str(j_.get("from")).lower() == x["sid"] and _rot_inflight(j_, resend_s=1800)
                       for j_ in (_jload_safe(r_) for r_ in glob.glob(os.path.join(ROT_D, "*.json")))): continue  # 票の受領を門の期限まで待つ（二重の交代先を作らない）
                if time.time() - x.get("tried", 0) < float(os.environ.get("AROS_ACCT_RETRY_S", "60")): continue  # 錠の取り合いで票を量産しない（監査 V15-A1）
                if lim_ is None: lim_ = limit_targets()
                if _limited_successor(x, lim_): x["tried"] = time.time(); continue  # 見送りも試行の時刻に数え，60 秒は見直さない（監査 V19-M3）．引き継ぎ先の新しい会話が利用制限で止まっている：解除後に _limit_tick がその会話を再開する（12/16：票の期限切れの再試行で各テーマに新しい会話が 2 つずつできた）
                x["tried"] = time.time(); x.setdefault("t0", x["tried"])  # 最初の試みの時刻（引き継ぎ先の判別に使う）
                x["n"] = x.get("n", 0) + 1; st["queue"] = q; jsave(ACCT_F, st)
                try: m = account_handover(x)
                except Exception as e: m = f"{x['sid'][:8]}：失敗（{type(e).__name__}: {e}）"
                log.append(m); st.setdefault("handovers", []).append([now(), m]); st["handovers"] = st["handovers"][-200:]
                if "未成立" not in m and "失敗" not in m and "受領なし" not in m: x["n"] = 99  # 成立
                elif "：未成立（画面は " in m and "が使用中" in m: x["n"] = x.get("n", 1) - 1  # 錠の取り合いに負けただけは失敗に数えない
                elif "時間切れ（PC の負荷）" in m and x.get("slow", 0) < 10: x["n"] = x.get("n", 1) - 1; x["slow"] = x.get("slow", 0) + 1  # 負荷の時間切れは失敗に数えない（上限 10 回は別に数える．30 回では監視が数時間止まる．監査 V18-3）
                jsave(ACCT_F, st)
            st["queue"] = [x for x in q if x.get("n", 0) < 5 and not _accepted_from(x["sid"])]; jsave(ACCT_F, st)


LIMIT_RE = re.compile(rb'"apiError":"(?:usage_limit_reached|rate_limit[a-z_]*)"')


def limit_state(p):
    """記録の最後の発言が利用制限の拒否なら (解除の時刻 epoch, 種別)，そうでなければ None（会計の行などは見ない）"""
    try: tail = _tail(p, 256 * 1024)
    except OSError: return None
    for ln in reversed(tail.split(b"\n")):
        if b'"type":"user"' not in ln and b'"type":"assistant"' not in ln: continue
        if b'"isSidechain":true' in ln or b'"isMeta":true' in ln: continue
        if not LIMIT_RE.search(ln): return None
        m = re.search(rb'"resetsAt":(\d+)', ln); k = re.search(rb'"rateLimitType":"([a-z_]+)"', ln)
        if m: return int(m.group(1)), (k.group(1).decode() if k else "?")
        try: return last_activity(p) + 5 * 3600, "?"  # 解除の時刻が無ければ 5 時間後
        except Exception: return None
    return None


def limit_targets(active_h=None):
    """各フォルダの最新でアーカイブされていない会話のうち，最後の発言が利用制限の拒否のもの"""
    active_h = float(os.environ.get("AROS_ACCT_ACTIVE_H", "12")) if active_h is None else active_h
    best = {}; lim = time.time() - active_h * 3600; gone = _rot_retired()  # 交代元と二重の交代の後発は最新の選定の前に除く（12/16 磁気：身を引いた側へ「続き」を送った）
    old = time.time() - float(os.environ.get("AROS_LIMIT_SCAN_D", "8")) * 86400  # 週の制限は止まってから最大 7 日続く：12 時間より古い記録も最新なら拾う（監査 V19-M5）
    for p in glob.glob(os.path.join(transcripts_root(), "*", "*.jsonl")):
        sid = os.path.basename(p)[:-6].lower()
        if not UUID_RE.match(sid) or sid in gone: continue
        try: mt = os.path.getmtime(p)
        except OSError: continue
        if mt < old: continue
        cwd = _jsonl_cwd(p)  # 記録の置き場所の名前は日本語が全て - になり別のフォルダと衝突するので，作業フォルダで最新を決める
        if not cwd: continue
        k = os.path.normcase(os.path.abspath(cwd))
        if k not in best or mt > best[k][0]: best[k] = (mt, sid, p, cwd)
    out = []
    for mt, sid, p, cwd in best.values():
        if _archived_at(os.path.dirname(p), sid): continue
        ls = limit_state(p)
        if ls and mt < lim and ls[0] < lim: continue  # 古い記録は解除が直近（12 時間以内）か未来のものだけ（とうに解除された放置の会話を再開しない）
        if ls and os.path.isdir(cwd): out.append({"sid": sid, "jsonl": p, "cwd": cwd, "reset": ls[0], "kind": ls[1]})
    return out


def limit_resume(x):
    """解除の後，止まった会話そのものへ「続き」を送る．サイドバーに別の会話が出ていて届かなければ，新しい会話へ引き継ぐ"""
    tag = "L" + hashlib.sha256(f"{x['sid']}{now()}{os.getpid()}".encode()).hexdigest()[:8]
    msg = f"続きをお願いします．（利用制限の解除を常駐の監視が検知して自動で送った．止まる直前の作業から，確認を挟まず再開する．{tag}）"
    try:
        ok_, fmsg = focus_folder(x["cwd"])
        if not ok_: return f"{x['sid'][:8]}：未成立（{fmsg}）"
        try: r = sidebar_send(msg, x["cwd"], tag, into=x["jsonl"])
        except Refuse as e: return f"{x['sid'][:8]}：未成立（{e}）"
    finally: gui_release()
    if "送信した" in r: return f"{x['sid'][:8]}（{x['cwd']}）：再開した．{r}"
    if "未確認" in r:  # サイドバーに別の会話が出ていた：その会話の記録に入ったかもしれないが，止まった会話は動いていない → 新しい会話へ引き継ぐ
        return f"{x['sid'][:8]}：届かず新しい会話へ引き継ぐ → " + account_handover({"sid": x["sid"], "jsonl": x["jsonl"], "cwd": x["cwd"]}, why="利用制限の解除")
    return f"{x['sid'][:8]}：未成立（{r}）"


def _limit_tick(st, log):
    """利用制限（5 時間・週）で止まった会話を見張り，解除の時刻を過ぎたら自動で再開する（12/16 ユーザー「アカウント切り替え（実質上限解放），
    5時間利用制限解放のいずれを常に見張り，自動的に活動を再開する．全スレッドについて」）．アカウントの切り替えは _account_tick が新しい会話へ引き継ぐ．
    裏でセッションを起動しない：ユーザーの窓のサイドバーの会話へ送るだけ"""
    tnow = time.time()
    if tnow - st.get("limit_scan_t", 0) < float(os.environ.get("AROS_LIMIT_SCAN_S", "60")): return
    st["limit_scan_t"] = tnow; cur = acct_now()
    L = st.setdefault("limits", {})
    seen = set()
    for x in limit_targets():
        seen.add(x["sid"]); o = L.get(x["sid"])
        if not o or o.get("reset") != x["reset"]: L[x["sid"]] = dict(x, acct=cur, n=0, found=now(), found_t=time.time()); log.append(f"利用制限を検知：{x['sid'][:8]}（{os.path.basename(x['cwd'])}．{x['kind']}．解除 {datetime.datetime.fromtimestamp(x['reset']).strftime('%m/%d %H:%M')}）")
    def _moved(o):  # 解除の後に記録が進んだ＝手で続けた・別の経路で再開した（監査 V-wip22b-1：進んだ会話へ「続き」を再送しない）
        try: return os.path.getmtime(o["jsonl"]) > max(o.get("reset", 0), o.get("found_t", 0)) + 30  # 基準は解除と項の作成の遅い方＋猶予（再監査-3：作成の直後の付随の書き込みで誤って外さない）
        except (OSError, KeyError, TypeError): return False
    def _stale(o): return tnow - o.get("found_t", o.get("reset", tnow)) > 86400  # 5 時間枠の停止の項は 24 時間で外す（再監査-3：アカウントが替わったまま残り続けない）
    for k in [k for k in L if k not in seen and (not L[k].get("quota") or L[k].get("n", 0) >= 5 or _moved(L[k]) or _stale(L[k]))]: del L[k]  # 再開した・手で続けた・最新でなくなった会話は外す（5 時間枠の停止の再開は送り終えるまで残す）
    q = st.get("queue", []); slots = _resume_slots(); forced = False
    cap_wait = float(os.environ.get("AROS_CAP_MAX_WAIT_S", "1800"))  # 上限で待つ長さの上限．超えたら周期あたり 1 件だけ上限を越えて通す（監査 V-wip22b-1：飢餓の防止）
    for sid, o in sorted(L.items(), key=lambda kv: kv[1].get("reset", 0)):  # 早く止まった会話から
        if o.get("acct") and cur and o["acct"] != cur: continue  # アカウントが変わった：会話は続けられないので切り替えの引き継ぎ（_account_tick）に任せる
        if any(y["sid"] == sid for y in q) or _accepted_from(sid) or _pending_from(sid): continue  # 受領待ちの間に送り直さない（二重の交代先を作らない）
        if tnow < o["reset"] + float(os.environ.get("AROS_LIMIT_GRACE_S", "90")) or o.get("n", 0) >= 5: continue
        if tnow - o.get("tried", 0) < float(os.environ.get("AROS_ACCT_RETRY_S", "60")): continue
        over = False  # cap_t＝空き 0 を最初に見た時刻．空きのある周期で消す（再監査-1：古い cap_t で即座に上限を越えない）
        if slots <= 0:
            o.setdefault("cap_t", tnow)
            if forced or tnow - o["cap_t"] < cap_wait:
                if o.get("wait") != "cap": o["wait"] = "cap"; log.append(f"利用制限は解除：同時のセッションが上限 {CFG.get('max_active', 3)} に達しているので再開を待つ（{sid[:8]}）")
                continue
            over = True
        else: o.pop("cap_t", None)
        busy = gui_busy()
        if busy or not screen_usable():
            if o.get("wait") in (None, "cap"): o["wait"] = now(); log.append(f"利用制限は解除：画面{'は ' + str(busy) + ' が使用中' if busy else 'が使えない'}ので再開を待つ（{sid[:8]}）")
            continue
        if over:  # 画面の確認を通った後にだけ上限を越える枠を使う（再監査-2）．記録は会話ごとに 1 回
            forced = True
            if not o.get("over_log"): o["over_log"] = 1; log.append(f"上限で {cap_wait / 60:.0f} 分以上待ったので 1 件だけ上限を越えて再開する（{sid[:8]}）")
        o.pop("wait", None); o["tried"] = time.time(); o["n"] = o.get("n", 0) + 1; jsave(ACCT_F, st)
        try: m = limit_resume(o)
        except Exception as e: m = f"{sid[:8]}：失敗（{type(e).__name__}: {e}）"
        log.append(m); st.setdefault("resumes", []).append([now(), m]); st["resumes"] = st["resumes"][-200:]
        if "再開した" in m or "：成立" in m: o["n"] = 99; slots -= 1
        elif "引き継ぐ" in m and "受領なし" in m: slots -= 1  # 受領待ちの引き継ぎも 1 つの会話を動かす（監査-低5）．未成立・失敗は動かしていないので数えない（監査 V-wip22b-3）
        elif "：未成立（画面は " in m and "が使用中" in m: o["n"] -= 1
        elif "時間切れ（PC の負荷）" in m and o.get("slow", 0) < 10: o["n"] -= 1; o["slow"] = o.get("slow", 0) + 1
        jsave(ACCT_F, st)
    jsave(ACCT_F, st)


def _pid_alive(pid):
    if os.name == "nt":
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True); k32.OpenProcess.restype = ctypes.c_void_p; k32.OpenProcess.argtypes = (ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong)
        k32.GetExitCodeProcess.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)); k32.CloseHandle.argtypes = (ctypes.c_void_p,)  # 64 ビットのハンドルを切り詰めない（再監査-4）
        h = k32.OpenProcess(0x1000, False, pid)
        if not h: return ctypes.get_last_error() == 5  # アクセス拒否は生きている（保護・別の権限の処理）．錠を誤って破らない（監査 V-wip22b-4）
        code = ctypes.c_ulong(); k32.GetExitCodeProcess(h, ctypes.byref(code)); k32.CloseHandle(h)
        return code.value == 259
    try: os.kill(pid, 0); return True
    except OSError: return False


def rotate_file(path):  # AROS のテーマでない会話の交代
    path = os.path.abspath(path)
    if not os.path.isfile(path) or time.time() - os.path.getmtime(path) > 1800: raise Refuse("30 分以内に書いた引継ぎのファイルを指定する")
    tag, r = _rotation(None, f"前の会話は文脈が大きくなったため交代した．引継ぎ {path} を読み，作業フォルダ {os.getcwd()} で確認を挟まず次の一手に着手する．")
    if r.get("status") == "reserved": return f"予約（交代票 {tag}．画面が使えない）．常駐の監視が画面の復帰で送る．この会話は作業を続け，引継ぎ {path} を更新し続ける"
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
    if r.get("status") == "reserved":
        jupdate(pj_path(root), lambda pj: pj.setdefault("rotations", []).append([now(), tag, "予約"]))
        return (f"予約（交代票 {tag}．画面が使えない：RDP の切断・ロック）．常駐の監視が画面の復帰で新しい会話を開いて送る．"
                f"この会話は作業を続け，区切りごとに aros.py handoff で引継ぎを更新する（新しい会話は実行の時点の HANDOFF.md を読む）．予約中は門が上限の拒否を猶予する")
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
            ("Stop", "ctx_guard.py", {"hooks": [gate]}),  # 最後の応答文が日本語でなければ差し戻す（12/16 ユーザー「全て日本語で．ログも」）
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
    if os.environ.get("AROS_RELEASE_CHECK") == "1": raise Refuse("release-check の試験の中から release-check は走らせない（入れ子の無限の増殖を防ぐ．12/17）．試験の外で拒否されたなら環境変数 AROS_RELEASE_CHECK が漏れているので，外して実行し直す（監査 wip22b-低2）")
    # 同時実行の排他（監査 V06-08）：試験は数分かかるため 60 秒で破る汎用の錠は使えない．2 時間より古い錠だけを破る
    lk = os.path.join(STATE_DIR, "release-check.lock"); os.makedirs(STATE_DIR, exist_ok=True)
    try:
        _lp = open(lk, encoding="utf-8").read().strip()
        if (time.time() - os.path.getmtime(lk) > 7200 or (_lp.isdigit() and not _pid_alive(int(_lp)))) and open(lk, encoding="utf-8").read().strip() == _lp: os.remove(lk)  # 消す直前に錠の中身が読んだ時と同じかを確かめる（監査 V-wip22b-4：割り込んだ別の実行の錠を消さない）  # 止められた実行の錠を 2 時間待たない（12/17：中断で錠が残り関門が拒否）
    except (OSError, ValueError): pass
    try: fd = os.open(lk, os.O_CREAT | os.O_EXCL | os.O_WRONLY); os.write(fd, str(os.getpid()).encode()); os.close(fd)
    except FileExistsError: raise Refuse(f"別の release-check が実行中（{lk}）．終わってからやり直す")
    try: return _release_check()
    finally:
        try:
            if open(lk, encoding="utf-8").read().strip() == str(os.getpid()): os.remove(lk)  # 自分の錠だけを消す（再監査-5）
        except OSError: pass


def _release_check():
    res, fails = {}, {}; sha0, g0 = sha_norm(os.path.join(HERE, "aros.py")), gate_shas(os.path.join(HERE, "env"))  # 試験する版の指紋（門も含む．監査 V05b-2）
    for t in sorted(glob.glob(os.path.join(HERE, "evals", "test_*.py"))):
        try:
            p = subprocess.run([sys.executable, "-X", "utf8", t], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800, cwd=HERE, env=dict(os.environ, AROS_NO_ARCHIVE="1", AROS_RELEASE_CHECK="1")); res[os.path.basename(t)] = p.returncode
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


MUTATING = {"register", "pause", "resume", "directive", "migrate", "add", "next", "start", "done", "fail", "infeasible", "defer", "unstall", "supersede", "handoff", "lesson", "approve", "now", "upgrade", "rotate", "doctor", "criteria-reset", "request-approval", "rollback"}


WSL_FAIL_RE = re.compile(r"ERROR_TIMEOUT|CreateInstance|CreateVm|Wsl/Service|0x80070102|0x8007045b")


def _wsl_out(r): return ((r.stdout or b"") + (r.stderr or b"")).replace(b"\x00", b"").decode("utf-8", "replace")  # wsl.exe は UTF-16 で書くことがある


def wsl_run(args, timeout=None, run=None):
    """WSL の命令を走らせ，起動の失敗（Wsl/Service/CreateInstance/CreateVm/ERROR_TIMEOUT．12/16 磁気の組版）を検知したら復旧して 1 回だけ再試行する．
    wsl --shutdown は動いている全てのディストリを止め他の作業を殺すので，動いているディストリが無い時だけ行う（ある時は 20 秒待って再試行だけ）"""
    run = run or (lambda c, t: subprocess.run(c, capture_output=True, timeout=t))
    t = float(timeout or os.environ.get("AROS_WSL_TIMEOUT", "600"))
    try: r = run(["wsl"] + list(args), t)
    except subprocess.TimeoutExpired: return 124, "", f"{t:.0f} 秒で時間切れ（再試行しない．命令が途中まで走った可能性があるため）"
    out = _wsl_out(r)
    # 復旧の対象は wsl 自身の起動の失敗に限る：利用者の命令の出力に同じ語があっても冪等でない命令を 2 回走らせない（監査 V24-M5）
    if r.returncode == 0 or not any(WSL_FAIL_RE.search(ln) and re.match(r"\s*(Wsl/|エラー|Error|ERROR|0x8007|CreateInstance|CreateVm)", ln) for ln in out.splitlines()): return r.returncode, out, "再試行なし"
    try: lr = run(["wsl", "--list", "--running", "--quiet"], 60); lo = _wsl_out(lr).strip()
    except subprocess.TimeoutExpired: lr, lo = None, ""
    if lr is None or lr.returncode not in (0, 1) or WSL_FAIL_RE.search(lo):  # 一覧も失敗：動いているかが不明なので shutdown しない（監査 V24-M4）
        how = "起動の失敗を検知したが動いているディストリの有無が不明（一覧も失敗）なので shutdown せず 20 秒待って再試行"; time.sleep(float(os.environ.get("AROS_WSL_WAIT", "20")))
    elif any(re.fullmatch(r"[A-Za-z0-9._-]+", ln.strip()) for ln in lo.splitlines()):  # 終了コードに関係なく，ディストリ名の形の行があれば動いているとみなし shutdown しない．「実行中のものはありません」の類の文は名前とみなさない（監査 V25-L2・V26-M1）
        running = lo; how = f"動いているディストリ（{running.splitlines()[0][:30]} など）があるので shutdown せず 20 秒待って再試行"; time.sleep(float(os.environ.get("AROS_WSL_WAIT", "20")))
    else:
        how = "起動の失敗を検知し，動いているディストリが無いので wsl --shutdown の後に再試行"
        try: run(["wsl", "--shutdown"], 120)
        except subprocess.TimeoutExpired: how += "（shutdown は 120 秒で時間切れ）"
    try: r = run(["wsl"] + list(args), t)
    except subprocess.TimeoutExpired: return 124, "", f"{how}．再試行も {t:.0f} 秒で時間切れ"  # 再試行の時間切れを呼び出し元へ抜けさせない（監査 V25-M1）
    return r.returncode, _wsl_out(r), how


def main(a):
    if not a or a[0] in ("-h", "--help"): print(__doc__); return 0
    if a[0] == "wsl":  # aros.py wsl <wsl に渡す引数…>：起動の失敗を検知して復旧・再試行する共通の入口
        rc_, out, how = wsl_run(a[1:]); sys.stdout.write(out)
        if how != "再試行なし": print(f"[AROS] WSL：{how}", file=sys.stderr)
        return rc_
    if a[0] == "setup": print(setup(a)); return 0
    if a[0] == "init":
        ensure_config()
        if len(a) < 2: raise Refuse("init <フォルダ> --title <題>")
        t = a[a.index("--title") + 1] if "--title" in a and a.index("--title") + 1 < len(a) else os.path.basename(os.path.abspath(a[1]))
        tg, kept, g = init(a[1], t)
        if "--name" in a and a.index("--name") + 1 < len(a): jupdate(pj_path(os.path.abspath(a[1])), lambda pj: pj.update(thread_name=a[a.index("--name") + 1]))
        print("作成：", tg); print("既存のため残したファイル（雛形は .aros_template）：", kept or "なし"); print("git：", g); return 0
    if a[0] == "session-start": sys.stdout.write(session_start(sys.stdin.read())); return 0
    if a[0] == "list": print("\n".join(list_themes()) or "登録なし"); return 0
    if a[0] == "dashboard": print("作成：", dashboard()); return 0
    if a[0] == "rotate-file":
        if len(a) < 2: raise Refuse("rotate-file <引継ぎのファイル>")
        print("交代：", rotate_file(a[1])); return 0
    if a[0] == "account-watch": print(account_watch(once="--once" in a)); return 0
    if a[0] == "tidy-threads": print("\n".join(tidy_threads(dry="--dry" in a)) or "整理済み"); return 0
    if a[0] == "name":  # このテーマの会話の名前（一覧の題）
        r = root_of(os.getcwd())
        if not r: raise Refuse("AROS のテーマのフォルダで実行する")
        if len(a) < 2: print(thread_name(r)); return 0
        jupdate(pj_path(r), lambda pj: pj.update(thread_name=a[1])); print("名前：" + a[1]); return 0
    if a[0] == "account-handover":  # 手動：切り替えの後に引き継ぐべき会話を表示し，--apply で引き継ぐ
        st = jload(ACCT_F) if os.path.exists(ACCT_F) else {}; cur = acct_now()
        ts = account_targets(st, cur, float(a[a.index("--before") + 1]) if "--before" in a else time.time())
        if "--apply" not in a: print("\n".join(f"{x['sid'][:8]} {x['cwd']}" for x in ts) or "なし"); return 0
        print("\n".join(account_handover(x) for x in ts) or "なし"); return 0
    if a[0] == "archive-wait":
        if len(a) < 2: raise Refuse("archive-wait <会話 ID> [静止の秒数]")
        try: idl = float(a[2]) if len(a) > 2 else 180.0
        except ValueError: raise Refuse("静止の秒数は数で指定する")
        print(archive_session(a[1], idl)); return 0
    if a[0] == "takeover":
        if len(a) < 2: raise Refuse("takeover <交代票>")
        print(takeover(a[1])); return 0
    if a[0] == "release-check":
        ok, res = release_check(); print(("合格：" if ok else "不合格：") + json.dumps(res, ensure_ascii=False))
        if ok and os.environ.get("AROS_NO_PUSH") != "1":  # 票 20：合格した版だけを GitHub の非公開の倉庫へ逐次 push（個人情報の走査つき．失敗しても合格は保つ）
            try:
                p = subprocess.run([sys.executable, "-X", "utf8", os.path.join(HERE, "env", "publish.py"), "--push"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, cwd=HERE)
                print("GitHub への push：" + ((p.stdout + p.stderr).strip().splitlines() or ["出力なし"])[-1])
            except Exception as e: print(f"GitHub への push に失敗：{type(e).__name__}: {e}")
        return 0 if ok else 1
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
    need = {"directive": 2, "migrate": 2, "promote": 2, "add": 5, "start": 2, "done": 2, "fail": 3, "infeasible": 3, "defer": 4, "unstall": 3, "supersede": 4, "handoff": 4, "lesson": 6, "approve": 3, "request-approval": 2, "criteria-reset": 3}
    named = {}
    for k in ("--watch", "--force", "--session", "--claim"):  # 名前つきの引数を位置の引数から除く
        if k in a:
            i = a.index(k)
            if i + 1 >= len(a): raise Refuse(f"{k} の値が無い")
            named[k] = a[i + 1]; a = a[:i] + a[i + 2:]
    caller = caller_session() if cmd in ("start", "done", "fail", "infeasible", "defer") else None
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
    elif cmd == "infeasible": infeasible(c, a[1], a[2], caller, named.get("--force", "")); print("実行不能として記録")
    elif cmd == "defer": defer(c, a[1], a[2], a[3], caller, named.get("--force", "")); print("保留として記録")
    elif cmd == "drift": d = drift(c, root); print("\n".join("- " + x for x in d) or "逸脱なし"); rc = 1 if d else 0
    elif cmd == "terminal":
        n, rows = terminal(c); print("票の終わり方：" + "，".join(f"{k} {v}" for k, v in n.items()))
        for x in rows: print(f"- #{x['id']} {x['req']} {x['kind']}：{x['title'][:40]}（{x['detail']}）")
    elif cmd == "criteria-reset": criteria_reset(c, root, a[1], a[2]); print("記録")
    elif cmd == "request-approval":
        aid, sha = request_approval(root, a[1]); print(f"承認の依頼 {aid}（{a[1]} の指紋 {sha[:12]}）．変更の要約とともにユーザーに示し，「{aid} 承認」の発言を得たら `approve {a[1]} \"{aid} 承認\"`")
    elif cmd == "rollback": print("復元：", rollback(root), "（自動の更新を止めた．再開は本体から upgrade）")
    elif cmd == "unstall": unstall(c, a[1], a[2])
    elif cmd == "supersede": supersede(c, a[1], a[2], a[3])
    elif cmd == "status":
        wake(c)  # 期日の来た保留を戻してから一覧にする（監査：status で deferred のまま見えた）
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
