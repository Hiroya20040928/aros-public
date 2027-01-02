"""AROS：テーマごとに写して使う自律研究開発の土台（LLM を使わない部分）．標準ライブラリだけで動く．
使い方（PY は Python 3.9 以上．最初に `PY -X utf8 aros.py setup` で導入先の環境を調べて ~/.aros/config.json を作る）
  PY -X utf8 aros.py setup [--chatgpt none|free|plus|pro|team] [--apply-hooks]  導入先の環境（OS・メモリ・Claude Code・Codex・git）を調べ，最良の構成を選んで保存
  PY -X utf8 aros.py init <フォルダ> --title <題>           テーマを作る．既存のファイルは残し，雛形は <名>.aros_template で置く
  PY -X utf8 aros.py [-p <フォルダ>] add <要求ID> <P0-4> <題> <完了判定のコマンド> [依存の票ID,..]
  PY -X utf8 aros.py [-p ..] next [--claim <所有者>]       次の票（--claim で原子的に取って doing にする）
  PY -X utf8 aros.py [-p ..] start <票> | done <票> | fail <票> <理由> | infeasible <票> <理由> | defer <票> <期日 ISO> <理由> | terminal | drift | unstall <票> <理由> | supersede <票> <置き換え先の票> <理由> | status
  PY -X utf8 aros.py [-p ..] handoff <済み> <未解決> <次の一手> [判断と理由]
  PY -X utf8 aros.py [-p ..] lesson <分類> <観測した失敗> <根本原因> <一般原則> <強制の方法>
  PY -X utf8 aros.py [-p ..] family [<系統の名> <原理> [既存の系統との違い]]      手法の系統の登録・一覧
  PY -X utf8 aros.py [-p ..] exp <要求ID> <系統> <仮説ID> <支持|棄却|判別不能|無効> <指標:大か小=値> <新しく分かったこと|なし> [失敗の原因]   実験の台帳
  PY -X utf8 aros.py [-p ..] exp-flag <要求ID> <矛盾|評価器|予算> <内容>   即時の停滞　|　brief <要求ID>  独立の検討役に渡す材料　|　replan <要求ID> [文書]  見直し（停止の解除）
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
同じ票の失敗 2 回で停滞．同じ要求で未解決の停滞 2 件なら check が階層的な見直し（仮説の判別→前提→評価指標→目的）を求める．
研究の停滞：同じ原因の失敗 2，系統ごとの連続の失敗 3，改善なし 5，知見なし 10 で，その要求の票を渡さない（設定 stagnation で変える）．要求に "kind":"research" があれば，実験の記録なしに票を終えられない．"""
import copy, sys, os, pathlib, json, math, sqlite3, subprocess, datetime, hashlib, shutil, glob, re, tempfile, time, itertools, unicodedata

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


def rtext(p):
    """文字列を読む．Windows は置き換え（write_atomic の os.replace）の最中の読み取りを PermissionError で拒否するので，約 1 秒まで読み直す（12/30 届け出 09ef8ce6：受領待ちの rotate が落ちた．再現では 7969 回中 182 回）"""
    for i in range(21):
        try:
            with open(p, encoding="utf-8") as f: return f.read()
        except PermissionError:
            if i == 20 or os.path.isdir(p): raise  # フォルダは待っても読めない
            time.sleep(0.05)


def jload(p): return json.loads(rtext(p))


def _cfg():  # 導入先ごとの設定（setup が作る）．無ければ標準の場所を使う．優先順：環境変数 > 設定 > 既定
    if not os.path.exists(CONFIG_PATH): return {}
    try: return jload(CONFIG_PATH)
    except Exception as e:  # 黙って既定へ切り替えると共有台帳が分裂するので止める（監査 G3）
        sys.stderr.write(f"AROS：設定 {CONFIG_PATH} が読めない（{e}）．直すか消してから `aros.py setup`\n"); sys.exit(2)


CFG = _cfg()
_CFG_MT = [os.path.getmtime(CONFIG_PATH) if os.path.exists(CONFIG_PATH) else None]


def _cfg_refresh(log=None):
    """常駐の監視は設定を起動時にしか読まず，12/18 10:52 に quota_stop を 0.70 にしても 11:35 の停止は旧い 80% で働いた．
    設定のファイルの更新時刻が変わったら読み直し，CFG をその場で入れ替える（参照を保つ）．読めなければ旧い設定のまま続け，記録する"""
    try: mt = os.path.getmtime(CONFIG_PATH) if os.path.exists(CONFIG_PATH) else None
    except OSError: return
    if mt == _CFG_MT[0]: return
    if mt is None:  # 設定のファイルが消えた：home などを失わないよう旧い設定のまま続ける（監査 670b375-7）
        if log is not None: log.append(f"設定 {CONFIG_PATH} が無い：旧い設定のまま続ける")
        _CFG_MT[0] = mt; return
    try: new = jload(CONFIG_PATH)
    except OSError as e:  # 開けないだけ：更新時刻を覚えず，次の周回で読み直す（1 回の拒否で旧い設定に固定された．12/30 監査）
        if log is not None and _CFG_MT[1:] != [mt]: log.append(f"設定 {CONFIG_PATH} を開けない（{type(e).__name__}）：次の周回で読み直す"); _CFG_MT[1:] = [mt]
        return
    except Exception as e: new = e  # rtext が閉じる（例外が開いたファイルを掴み続け，Windows で設定の削除・置換を妨げた）
    if not isinstance(new, dict):  # 壊れた設定：記録は 1 回にとどめる（同じ更新時刻では読み直さない）
        if log is not None: log.append(f"設定 {CONFIG_PATH} を読み直せない（{type(new).__name__}）：旧い設定のまま続ける")
        _CFG_MT[0] = mt; return
    _CFG_MT[0] = mt; CFG.clear(); CFG.update(new)
    global MIN_COMMIT_GB; MIN_COMMIT_GB = _min_commit()  # 門（mem_guard）は設定をすぐ読む．知らせの線をそろえる（独立監査 3-低2）
    if log is not None: log.append("設定の変更を検出：読み直した")


if "PythonSoftwareFoundation" in os.environ.get("PYTHONUSERBASE", ""): del os.environ["PYTHONUSERBASE"]  # Store 版が自分の環境に足す値．子の Store 版でない Python が Store 版の部品を先に読む（Store 版の子は自分で足し直す）
_PY_OK = {}  # 確かめた Python → [更新時刻と大きさ, 使えるか, 確かめ直す時刻]


def _py_runs(q, code="import psutil", wait=30):
    """その Python が実際に動くか．時間切れ・資源の不足も False（移るのを 1 時間後へ延ばすだけで，今の Python は動き続ける）"""
    try: return subprocess.run([q, "-c", code], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=wait, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode == 0
    except (subprocess.TimeoutExpired, OSError, ValueError): return False


def _py_ready(q):
    """動くと確かめた結果を，ファイルが変わるまで覚える．動かなければ 1 時間後に確かめ直す"""
    try: st_ = os.stat(q); k = (st_.st_mtime_ns, st_.st_size)
    except OSError: return False
    v = _PY_OK.get(q)
    if not v or v[0] != k or (not v[1] and time.time() >= v[2]): v = _PY_OK[q] = [k, _py_runs(q), time.time() + 3600]
    return v[1]


def _py_cfg_prob():
    """設定 python を書いたのに Store 版のまま動いている理由（無ければ空）．黙って移らないと，利用者は移ったと思い込む（監査 patch4-低4）"""
    p = CFG.get("python")
    if not p or "windowsapps" not in (sys.executable or "").lower() or _py() != sys.executable: return ""
    if not isinstance(p, str) or not os.path.isabs(p) or "windowsapps" in p.lower(): w = "Store 版でない python.exe の完全なパスでない"
    elif not os.path.isfile(os.path.join(os.path.dirname(p), re.split(r"[\\/]", sys.executable)[-1])): w = "そのファイルが無い"
    elif not os.path.isfile(os.path.join(os.path.dirname(p), "Lib", "site-packages", "psutil", "__init__.py")): w = "その Python の Lib/site-packages に psutil が無い（venv の python.exe は使えない．元の Python を書く）"
    else: return ""  # 起動の失敗は資源の不足でも起きるので，要対処にしない
    return f"設定 python（{p}）を使えず，Store 版の Python のまま動いている：{w}．~/.aros/config.json の python を直すか消す"


def _py(exe=None):
    """起動に使う Python．Store 版（WindowsApps）は，ファイルを開くたびに Windows のカーネルのメモリを漏らす（12/28 の実測．20261228_kernel_pool.md）．
    設定 python に Store 版でない python.exe があれば，同じ種類（python・pythonw）をそのフォルダから使う．無ければ今のまま"""
    exe = exe or sys.executable; p = CFG.get("python")
    if not isinstance(p, str) or not os.path.isabs(p) or "windowsapps" in p.lower() or "windowsapps" not in (exe or "").lower(): return exe
    q = os.path.join(os.path.dirname(p), re.split(r"[\\/]", exe)[-1])
    ok = os.path.isfile(q) and os.path.isfile(os.path.join(os.path.dirname(p), "Lib", "site-packages", "psutil", "__init__.py")) and _py_ready(q)  # 監視が要る部品が無い・起動できない Python へは移らない
    return q if ok else exe


IS_BODY = os.path.isdir(os.path.join(HERE, "templates", "project"))
_DEF_HOME = HERE if IS_BODY else None  # テーマの写し（<テーマ>/.aros/aros.py）では設定の home を使う．init が設定の無い PC で設定を作る
AROS_HOME = os.environ.get("AROS_HOME") or CFG.get("home") or _DEF_HOME                                  # 本体（雛形・共通ライブラリ）
STATE_DIR = os.environ.get("AROS_STATE_DIR") or os.path.join(os.path.expanduser("~"), ".aros")  # 会話ごとの状態（門の記録・交代票．試験で差し替える）
SHARED = os.environ.get("AROS_SHARED") or CFG.get("shared") or os.path.join(os.path.expanduser("~"), ".aros", "shared")  # 全テーマ共通の台帳（倉庫の外）
DEF_SOFT, DEF_HARD = 180000, 225000  # env/ctx_guard.py の limits() と同じ（evals が一致を確かめる．査読 C03）
W200 = (130000, 160000)  # 200k の窓（CLAUDE_CODE_DISABLE_1M_CONTEXT）の (目安, 上限)：自動要約（約 83 %）の手前
MAX_UNSTALL = 2  # 同じ票の再開の上限（査読 I03）
CALL_WINDOW = 60  # 門の呼び出しの記録から呼び出し元の会話を特定する窓（秒）
AGENTS_MAX_DEFAULT = 4  # 全テーマで同時に動かす内部エージェントの上限の既定（config の max_agents．査読 I08）


def defs():
    """(目安, 上限) の既定．100 万の窓が標準のモデルは 40 万の手前で自動要約するので 18 万・22.5 万，200k の窓に戻した環境では従来の 13 万・16 万"""
    return W200 if str(os.environ.get("CLAUDE_CODE_DISABLE_1M_CONTEXT") or "").strip().lower() in ("1", "true", "yes", "on") else (DEF_SOFT, DEF_HARD)


def hard_of(soft):  # env/ctx_guard.py と同じ
    return min(round(soft * 4 / 3), W200[1]) if soft < W200[1] else round(soft * 1.25)


def _first_num(default, _lo=None, **vs):
    """vs のうち最初の有限の数（_lo があればそれ以上）．真偽と，数でない値・範囲の外の値は名を告げて飛ばす：読み込みの途中の例外は，設定を直す命令も含めて全ての命令を落とす（監査 audit23．env の mem_guard.py の num・ctx_guard.py の first_num と同じ扱い）"""
    for k, v in vs.items():
        if not v: continue
        try: x = float("nan") if isinstance(v, bool) else float(v)
        except (TypeError, ValueError, OverflowError): x = float("nan")
        if abs(x) < float("inf") and (_lo is None or x >= _lo): return x
        if sys.stderr is not None: sys.stderr.write(f"AROS：{k} の値 {str(v)[:40]!r} は{'' if _lo is None else f' {_lo:g} 以上の'}数でない．飛ばして次の値か既定を使う\n")  # 窓なしの pythonw（常駐の監視）では None（監査 audit24-2）
    return default


def ctx_limits():
    soft = int(_first_num(defs()[0], 1, AROS_ROTATE_TOKENS=os.environ.get("AROS_ROTATE_TOKENS"), rotate_tokens=CFG.get("rotate_tokens")))
    hard = int(_first_num(hard_of(soft), 1, AROS_BLOCK_TOKENS=os.environ.get("AROS_BLOCK_TOKENS"), block_tokens=CFG.get("block_tokens")))
    if hard <= soft:
        with contextlib.redirect_stderr(None): own = _first_num(0, 1, a=os.environ.get("AROS_ROTATE_TOKENS"), b=CFG.get("rotate_tokens"))
        if not own: soft = max(1, round(hard * 0.8))  # env/ctx_guard.py と同じ（監査 30-3）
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


def jsave(p, o): write_atomic(p, json.dumps(o, ensure_ascii=False, indent=1) + "\n")


class locked:  # ファイルの排他（読む→変える→書くを 1 つの処理だけが行う．査読 I05・X08・S12）．固まった錠は 60 秒で破る
    def __init__(self, p, wait=30): self.lk = p + ".lock"; self.wait = wait; self.tok = f"{os.getpid()} {os.urandom(8).hex()}"
    def __enter__(self):
        end = time.time() + self.wait
        while True:
            try: self.fd = os.open(self.lk, os.O_CREAT | os.O_EXCL | os.O_WRONLY); os.write(self.fd, self.tok.encode()); return self
            except (FileExistsError, PermissionError) as e:  # Windows では消える途中の錠が PermissionError になる
                try:
                    if time.time() - os.path.getmtime(self.lk) > 60 and self._break(): continue
                except OSError: pass  # 消えた直後，または持ち主が生きていて開いている（Windows は消せない）：期限まで待つ．以前は期限も休みもなく回り続けた（12/24 実測）
                if time.time() > end:
                    if isinstance(e, PermissionError) and not os.path.exists(self.lk): raise
                    raise Refuse(f"{self.lk} の排他を {self.wait} 秒で取れない（他の処理が更新中）．やり直す")
                time.sleep(0.05)
    def _break(self):
        """期限切れの錠を破る．破る処理を別の錠（.brk）で 1 つに絞り，その中で期限を確かめ直す：期限切れと見た後に他の処理が破って取り直した錠を消さない（監査 30-6）"""
        b = self.lk + ".brk"
        try: os.close(os.open(b, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        except OSError:
            try:
                if time.time() - os.path.getmtime(b) > 60: os.remove(b)  # 破る途中で落ちた処理の残り
            except OSError: pass
            return False
        try:
            if time.time() - os.path.getmtime(self.lk) <= 60: return False
            os.remove(self.lk); return True
        except FileNotFoundError: return True
        except OSError: return False
        finally:
            for _ in range(20):
                try: os.remove(b); break
                except FileNotFoundError: break
                except OSError: time.sleep(0.05)
    def __exit__(self, *e):
        os.close(self.fd)
        for i in range(41):  # Windows は他の処理（ウイルス検査・索引）が開いている間の削除を拒否する．1 回で諦めると錠が 60 秒残り，30 秒待つ側が全て失敗した（12/26 test_fix18_core の F4）
            try:
                with open(self.lk, encoding="utf-8") as h: mine = h.read() == self.tok
                if not mine: return  # 60 秒を超えて破られた後は，次の持ち主の錠を消さない（チャットの査読 A16-H13）
                if i < 40: os.remove(self.lk)
                else: os.utime(self.lk, (0, 0))  # 2 秒でも消せない：次の持ち主が期限切れとして破れるようにする．この後は消さない（次の持ち主の錠を消し得る）
                return
            except FileNotFoundError: return
            except OSError: time.sleep(0.05)


def jupdate(p, fn):  # 排他の中で読み，fn(o) で変え，書く．fn の返り値を返す
    with locked(p):
        o = jload(p); r = fn(o); jsave(p, o); return r


def _words(cmd):
    """シェルの命令を語に分ける：引用の中の空白を保ち，; & | を区切りにする（監査 V06-04）"""
    import shlex
    try: return shlex.split(re.sub(r"[;&|]", " ", cmd.replace("\\", "/")))
    except ValueError: return [x.strip("\"'") for x in cmd.split()]


_CALLERS = set()  # caller_session が絞れなかった時の候補（拒否の文言に示す）


def caller_session():
    """呼び出し元の会話 ID（票の所有者の照合に使う．査読 I02）．ctx_guard が aros.py を呼ぶシェルの命令を記録しているので，
    窓の中の記録のうち，この命令（argv）を含むものが 1 つだけなら，その会話．環境変数 AROS_SESSION，次に CLAUDE_CODE_SESSION_ID が優先．特定できなければ None"""
    v = os.environ.get("AROS_SESSION")
    # 監視の名乗り（acct-watch-<pid>）は監視のプロセス自身のものだけを信じる．監視が起動した VS Code を通じて全会話の
    # シェルへ継承され，全会話が監視を名乗って別テーマの古い交代票を自分の票と取り違えた（12/22 届け出 1be5ee3c：R3415aa7d）
    if v and not (v.startswith("acct-watch-") and v != f"acct-watch-{os.getpid()}"): return v
    # Claude Code が道具のシェルごとに付ける会話 ID．時間の窓に依存しない（12/23 A94f5fc61：過負荷で受領が命令の 68 秒後になり，
    # 自分の記録が 60 秒の窓を外れ，同じ指示文で同じ命令を後から出した別の会話の記録だけが残って，その会話を受領者と記録した）
    v = os.environ.get("CLAUDE_CODE_SESSION_ID") or ""
    if re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", v): return v.lower()
    sub = sys.argv[1:3] if sys.argv[1:2] != ["-p"] else sys.argv[3:5]  # 命令と最初の引数（票の番号・交代票）を語の並びで照合する（監査 V05b-5）
    if not sub: return None
    hits = []
    for f in glob.glob(os.path.join(STATE_DIR, "calls", "*.json")):
        try:
            r = jload(f)
            # 窓は 60 秒：負荷時は門の記録から本体の起動までに 10 秒を超え，交代の受領が会話を特定できず失敗した（12/15 R3fd4fdba）
            if time.time() - r.get("t", 0) >= CALL_WINDOW or "aros.py" not in r.get("cmd", ""): continue
            w = _words(r["cmd"])
            if any(w[i:i + len(sub)] == sub and w[i - 1].endswith("aros.py") or w[i:i + len(sub)] == sub and i >= 3 and w[i - 3].endswith("aros.py") and w[i - 2] == "-p" for i in range(1, len(w))): hits.append((r.get("t", 0), r["sid"], r.get("cwd")))
        except Exception: pass
    sids = {h[1] for h in hits}; _CALLERS.clear()
    if len(sids) > 1:  # 別の会話が同じ命令を窓の中で呼んだ：作業フォルダで絞り，なお複数なら特定しない（監査 V06-01）
        cw = os.path.normcase(os.path.abspath(os.getcwd()))
        _CALLERS.update(sids); sids = {h[1] for h in hits if os.path.normcase(os.path.abspath(h[2] or "")) == cw}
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
    c.execute("create table if not exists family(name text primary key, principle text, diff text, t text)")  # 研究の停滞の検出（系統・実験・即時の旗・見直し）．追記だけ
    c.execute("create table if not exists exp(id integer primary key, t text, req_id text, family text, hyp text, verdict text, metric text, dir text, value real, learned text, cause text, task int, who text)")
    c.execute("create table if not exists exp_flag(id integer primary key, t text, req_id text, kind text, text text)")
    c.execute("create table if not exists replan(id integer primary key, t text, req_id text, path text, sha text, last_exp int, last_flag int, max_exp int)")
    c.execute("create table if not exists stag_hold(req_id text, key text, exp int, text text, primary key(req_id, key, exp))")  # 線に届いた事実．しきい値を後で緩めても消えない（監査 42-中1）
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


# ---------- 研究の停滞：実験の台帳・検出・見直し（決定の記録 knowledge/DECISIONS/20261226_stagnation_engine.md） ----------
STAG_DEF = {"same_cause": 2, "same_family": 3, "no_gain": 5, "no_learn": 10, "review_every": 10, "min_gain": 0.01}  # 資料「行き詰まりの打破」4.2 の推奨値．運用の初期値であり普遍の値ではない
VERDICTS, FLAGS = ("支持", "棄却", "判別不能", "無効"), ("矛盾", "評価器", "予算")
LAYERS = ("模型", "問題設定", "制約", "評価指標", "目的")
_NONE = {"", "なし", "無し", "無", "-", "ー", "none"}
DIRECTOR = """## 検討役への依頼（この節は定型文．研究の経緯は含まない）
あなたはこの研究の経緯を知らない独立の検討役である．上の目的・要求・事実だけを材料にし，今の手法を続ける前提を置かない．日本語で，次の順に答える．
1. 反復の判定：事実の表の系統は，原理から見て本当に別の手法か．名前だけが違う同じ系統を挙げ，理由を書く．
2. 対立仮説：改善しない理由の仮説を 3 つ以上．互いに両立しないものを含め，各仮説を棄却する観測を書く．
3. 解の存在：要求を満たす解が存在するための必要条件を，保存則・上限・次元・概算から書き，今の事実と矛盾しないかを判定する．
4. 次の 12 の思考操作のうち原理の異なる 4 つ以上を別々に使い，未使用の系統の案を出す（操作の名を書く）：
   第一原理思考（物理法則・数学的定義から組み直す）／逆問題化（欲しい結果が成り立つ条件から逆算）／双対問題化（別の数学的表現へ変換）／制約緩和（どの制約が解の存在を妨げるか）／極限解析（変数を 0 や無限大へ）／最小問題化（最小の構成でも起きるか）／反例探索（今の理論を破る例を作る）／異分野転用（同じ数学的構造を持つ他分野）／アブダクション（異常を説明する仮説を作る）／問題分解（独立に解ける部分へ分ける）／問題再定義（解くべき問題を立て直す）／負の結果の研究化（成り立たない条件を成果として評価する）
5. 判別実験：実験・棄却する仮説・棄却と判定する結果・費用の表．棄却できる仮説の数 ÷ 費用の大きい順．
6. 見直すべき階層（模型・問題設定・制約・評価指標・目的）と理由．最も疑わしい前提を 1 つ名指しする．
"""


def _nk(s): return unicodedata.normalize("NFKC", str(s or "")).strip()
def _nn(s): return re.sub(r"\s+", "", _nk(s)).casefold()  # 空白・全角半角・大小の違いだけの文を同じとみなす比較用


def stag_conf():  # (しきい値，誤りの一覧)．誤った値は既定に替え，check に出す
    raw = CFG.get("stagnation"); v, bad = dict(STAG_DEF), []
    if raw is None: return v, bad
    if not isinstance(raw, dict): return v, [f"設定の誤り：stagnation は辞書で書く（今の値 {raw!r}）．既定の値で判定している"]
    for k, x in raw.items():
        if k not in STAG_DEF: bad.append(f"設定の誤り：stagnation.{k} という項目は無い（{'・'.join(STAG_DEF)}）")
        elif isinstance(x, bool) or not (isinstance(x, (int, float)) and 0 <= x < 1 if k == "min_gain" else isinstance(x, int) and x >= 1):
            bad.append(f"設定の誤り：stagnation.{k} は{'0 以上 1 未満の数' if k == 'min_gain' else '1 以上の整数'}（今の値 {x!r}）．既定の {STAG_DEF[k]} で判定している")
        else: v[k] = x
    return v, bad


def family_add(c, name, principle, diff=""):
    """系統の登録．名前だけ替えた同じ手法を新しい系統と数えさせない"""
    name, principle, diff = _nk(name), _nk(principle), _nk(diff); old = c.execute("select * from family").fetchall()
    if not name or re.search(r"[:|\n]", name): raise Refuse("系統の名は空にせず，「：」「|」・改行を含めない")
    if len(_nn(principle)) < 10: raise Refuse("系統の原理（何によって要求を満たすか）を 10 字以上で書く")
    for r in old:
        if _nn(r["name"]) == _nn(name): raise Refuse(f"系統 {r['name']} は登録済み（原理：{r['principle'][:60]}）")
        if _nn(r["principle"]) == _nn(principle): raise Refuse(f"原理が登録済みの系統 {r['name']} と同じ．名前だけを替えた系統は登録しない")
    if old and len(_nn(diff)) < 10: raise Refuse("2 つ目からの系統は，既存の系統（" + "・".join(r["name"] for r in old[:8]) + "）との原理の違いを 10 字以上で書く")
    c.execute("insert into family values(?,?,?,?)", (name, principle, diff, now())); return name


def _family(c, name): return next((r["name"] for r in c.execute("select name from family") if _nn(r["name"]) == _nn(name)), None)


def _metric(s):  # 「名:大=値」「名:小=値」「名=値」→ (名, 向きか "", 値)
    m = re.fullmatch(r"\s*([^=]+?)\s*(?::\s*(大|小))?\s*=\s*(\S+)\s*", _nk(s))
    try: v = float(m[3].replace(",", "")) if m else math.nan
    except ValueError: v = math.nan
    if not math.isfinite(v): raise Refuse(f"指標は「<名>:大=<値>」か「<名>:小=<値>」（大きい・小さい方が良い）．値は有限の数だけ，単位は名に書く（例 損失[W]:小=3.2）：{s}")
    return m[1], m[2] or "", v


def exp_add(c, root, req, fam, hyp, verdict, metric, learned, cause="", who=None, task=""):
    if req not in reqs(root): raise Refuse(f"要求ID {req} が REQUIREMENTS.json に無い")
    f = _family(c, fam); verdict, hyp = _nk(verdict), _nk(hyp)
    if not f: raise Refuse(f"系統 {fam} が未登録．先に `family <名> <原理> <既存の系統との違い>`（登録済み：{'・'.join(r[0] for r in c.execute('select name from family')) or 'なし'}）")
    if verdict not in VERDICTS: raise Refuse("判定は " + "・".join(VERDICTS))
    hp = os.path.join(root, "knowledge", "HYPOTHESES.md"); ht = _nk(open(hp, encoding="utf-8", errors="replace").read()) if os.path.exists(hp) else ""
    if not re.fullmatch(r"\S*\d\S*", hyp) or not re.search(r"(?<![A-Za-z0-9_.-])" + re.escape(hyp) + r"(?![A-Za-z0-9_-])", ht):
        raise Refuse(f"仮説 {hyp} が knowledge/HYPOTHESES.md に無い．仮説（H1 のように数字を含む ID）と，それを棄却する結果を先に書く")
    learned, cause = (("" if _nn(x) in _NONE else str(x).strip()) for x in (learned, cause))
    if verdict == "無効" and not cause: raise Refuse("無効（不具合・中断）にした理由を最後の引数に書く（回数に数えないので，失敗を無効と書かない）")
    if verdict == "無効" and _nn(metric) in _NONE: n = d = v = None
    else:
        n, d, v = _metric(metric); old = next((r for r in c.execute("select metric,dir from exp where req_id=? and metric is not null and verdict!='無効' order by id", (req,)) if _nn(r["metric"]) == _nn(n)), None)
        if old: n = old["metric"]
        if old and d and d != old["dir"]: raise Refuse(f"指標 {n} の向きは最初の記録で「{old['dir']}」と決まっている．評価の仕方を変えたなら別の名にする")
        if not old and not d: raise Refuse(f"指標 {n} は初めて使う．大きい方が良いなら「{n}:大=…」，小さい方が良いなら「{n}:小=…」")
        d = d or old["dir"]
    tk = c.execute("select id,owner from task where req_id=? and status='doing' order by id", (req,)).fetchall()
    if task:
        r = get(c, task); tk = [r]
        if r["req_id"] != req or r["status"] not in ("ready", "doing", "stale"): raise Refuse(f"票 {r['id']} は要求 {req} の続いている票でない（要求 {r['req_id']}，{r['status']}）")
    elif len(tk) > 1:  # 並行する票の実験を取り違えない（監査 34-中4）
        tk = [r for r in tk if who and r["owner"] == who]
        if len(tk) != 1 and reqs(root)[req].get("kind") == "research": raise Refuse(f"要求 {req} の着手中の票が複数ある．どの票の実験かを --task <票> で示す")
    i = c.execute("insert into exp(t,req_id,family,hyp,verdict,metric,dir,value,learned,cause,task,who) values(?,?,?,?,?,?,?,?,?,?,?,?)",
                  (now(), req, f, hyp, verdict, n, d, v, learned, cause, tk[0]["id"] if len(tk) == 1 else None, who)).lastrowid
    c.executemany("insert or ignore into stag_hold values(?,?,?,?)", [(req, k, e, x) for k, (e, x) in stag_state(c, req)["hold"].items()]); return i


def exp_flag(c, root, req, kind, text):
    kind = _nk(kind)
    if req not in reqs(root): raise Refuse(f"要求ID {req} が REQUIREMENTS.json に無い")
    if kind not in FLAGS: raise Refuse("種類は 矛盾（理論と観測の矛盾）・評価器（評価の欠陥）・予算（予算の超過）")
    if len(_nn(text)) < 10: raise Refuse("内容（何と何が食い違うか・どの値が超えたか）を 10 字以上で書く")
    return c.execute("insert into exp_flag(t,req_id,kind,text) values(?,?,?,?)", (now(), req, kind, text.strip())).lastrowid


def stag_state(c, req):
    """要求 1 件の停滞の状態．改善・新しい知見・初めての棄却は全ての記録で判定し，回数は最後の replan より後の無効でない実験だけで数える"""
    K = stag_conf()[0]; P = c.execute("select last_exp,last_flag,max_exp from replan where req_id=? order by id", (req,)).fetchall()
    e0, f0 = (P[-1]["last_exp"], P[-1]["last_flag"]) if P else (0, 0)
    # 数える区間（始点，終点）：最後の見直しの材料より後の全て．加えて，見直しの前の数え方で，材料の後・見直しの前に線へ届いた停滞も残す（監査 39-重大1）
    segs = [dict(b=b, end=p["max_exp"], old=1) for b, p in zip([0] + [p["last_exp"] for p in P], P) if (p["max_exp"] or 0) > e0] + [dict(b=e0, end=math.inf, old=0)]
    for g in segs: g.update(n=0, ng=0, nl=0, causes=Counter(), fam=Counter(), hold={})
    best, known, dead = {}, set(), set(); seen = 0; label = {}; late = set()
    for r in c.execute("select * from exp where req_id=? and verdict!='無効' order by id", (req,)):
        m, v = _nn(r["metric"]), r["value"]; up_ = False
        seen += 1
        if m not in best:
            best[m] = v  # 最初の値は基準．改善に数えない（指標の付け替えで逃げられない）
            if seen > K["no_gain"]: late.add((m, r["id"]))  # 後から足した指標の改善は，見直しを経るまで数えない（新しい名と小さな改善の組を繰り返して逃げられない．監査 34-中3）
        else:
            up = (v - best[m]) * (1 if r["dir"] == "大" else -1)
            if up > 0 and up >= K["min_gain"] * abs(best[m]) * (1 - 1e-9): up_ = True; best[m] = v  # 微小な改善は，累計が min_gain に届いた時に数える
        k = _nn(r["learned"]); learn = bool(k) and k not in known; known.add(k)
        h = _nn(r["hyp"]); first = r["verdict"] == "棄却" and h not in dead
        if r["verdict"] == "棄却": dead.add(h)
        cz = _nn(r["cause"]); f = r["family"]; label[cz] = r["cause"]
        for g in segs:
            if not g["b"] < r["id"] <= g["end"]: continue
            gain = up_ and not any(q == m and i > g["b"] for q, i in late); hold = g["hold"]
            g["n"] += 1; g["ng"] = 0 if gain else g["ng"] + 1; g["nl"] = 0 if learn else g["nl"] + 1
            if r["cause"] and not gain: g["causes"][cz] += 1
            g["fam"][f] = g["fam"][f] + 1 if not gain and (r["cause"] or r["verdict"] == "判別不能" or not (first or learn)) else 0  # 改善は原因の記入があっても 0 に戻す
            # 線に届いた事実と，届いた時の実験の番号を残す：後の実験が改善しても，解くのは見直し（replan）だけ（監査 34-重大1）
            def hit(key, x, line, text):
                if x >= line: hold[key] = (r["id"] if x == line or key not in hold else hold[key][0], text)
            if r["cause"] and not gain: hit(("c", cz), g["causes"][cz], K["same_cause"], f"同じ原因の失敗 {g['causes'][cz]} 回（{label[cz][:40]}）")
            hit(("f", f), g["fam"][f], K["same_family"], f"系統「{f}」の失敗が系統の中で連続 {g['fam'][f]} 回")
            hit("g", g["ng"], K["no_gain"], f"有効な実験 {g['ng']} 回で指標の改善なし" + ("（途中から足した指標の改善は，見直しまで数えない）" if any(i > g["b"] for _, i in late) else ""))
            hit("l", g["nl"], K["no_learn"], f"有効な実験 {g['nl']} 回で新しい知見なし")
    hold = {}
    for r in c.execute("select key,exp,text from stag_hold where req_id=? and exp>? order by exp", (req, e0)): hold[r["key"]] = (r["exp"], r["text"])  # 記録した時に届いていた線．解くのは，その実験を材料に含む見直しだけ
    for g in segs: hold.update({json.dumps(k, ensure_ascii=False): (i, x) for k, (i, x) in g["hold"].items() if not g["old"] or i > e0})
    n = segs[-1]["n"]
    why = [x for _, x in hold.values()] + [f"{r['kind']}：{r['text'][:60]}" for r in c.execute("select kind,text from exp_flag where req_id=? and id>? order by id", (req, f0))]
    return {"why": why, "hold": hold, "n": n, "review": n >= K["review_every"]}


def stagnant(c, review=False):
    """停滞で止める要求 → 理由．review=True なら，止めずに俯瞰を求める要求 → 有効な実験の回数．古い state.db（表が無い）は停滞なし"""
    try: S = {r[0]: stag_state(c, r[0]) for r in c.execute("select req_id from exp union select req_id from exp_flag").fetchall()}
    except sqlite3.OperationalError as e:
        if "no such table" in str(e): return {}
        raise
    return {k: s["n"] for k, s in S.items() if s["review"] and not s["why"]} if review else {k: s["why"] for k, s in S.items() if s["why"]}


def stag_text(req, why): return f"要求 {req} は停滞で止めている（{'／'.join(why)}）．同じ系統を続けず，`brief {req}` → 独立の検討役 → `replan {req}` で見直すと票を再び渡す"


def stag_probs(c):
    out = []
    for k, why in stagnant(c).items():
        d = [r[0] for r in c.execute("select id from task where req_id=? and status='doing'", (k,))]
        out.append(stag_text(k, why) + (f"．着手中の票 {d} は done か fail で閉じる" if d else ""))
    return out + [f"要求 {k} は前の見直しから有効な実験が {n} 回：俯瞰を 1 回行う（`brief {k}` → 独立の検討役 → `replan {k}`．票は止めていない）" for k, n in stagnant(c, True).items()]


def exp_required(c, root, r, no_exp=""):  # "kind":"research" の要求の票は，着手の後の実験の記録が無いまま終えられない（記録が無いと停滞を検出できない）
    if not root or reqs(root).get(r["req_id"], {}).get("kind") != "research": return
    t0 = r["claimed"] or (c.execute("select min(t) from log where task=? and event='add'", (r["id"],)).fetchone()[0] or "")
    if c.execute("select count(*) from exp where task=? and t>=?", (r["id"], t0)).fetchone()[0]: return
    if not no_exp.strip(): raise Refuse(f"票 {r['id']} は研究の要求 {r['req_id']} の票で，着手（{t0}）の後の，この票の実験の記録が無い．`exp {r['req_id']} <系統> <仮説ID> <支持|棄却|判別不能|無効> <指標:大か小=値> <新しく分かったこと|なし> [失敗の原因] --task {r['id']}` で記録してから終える（文献の整理など，実験を伴わない票は --no-exp \"<理由>\"．所有者の確認を越える --force とは別）")
    ev(c, r["id"], "exp-missing", no_exp)


def _facts_file(root, req, kind):
    """新しい材料・見直しの文書のパス．同じ秒に作っても別の名にし，空のファイルを先に作って上書きを防ぐ（監査 39-中2）"""
    d = os.path.join(root, "knowledge", "REPLANS"); os.makedirs(d, exist_ok=True)
    p = os.path.join(d, f"{kind}_{re.sub(r'[^0-9A-Za-z_-]', '_', req)}_{datetime.datetime.now():%Y%m%d_%H%M%S}_{os.urandom(4).hex()}.md"); open(p, "x").close(); return p


def _link_text(h):
    """見出しのリンクを表示の文字に直す．宛先の対になる括弧・<> の囲み・\\ の打ち消し・引用符付きの題を読み飛ばす（監査 45-中2・46-中4）"""
    def close(i):  # h[i] の「(」に対応する「)」の位置．無ければ -1
        n, j = 0, i
        while j < len(h):
            c = h[j]
            if c == "\\": j += 2; continue
            if c == "<" and not h[i + 1:j].strip() or c in "\"'" and h[j - 1] in " \t":
                k = h.find(">" if c == "<" else c, j + 1)
                while k > 0 and h[k - 1] == "\\": k = h.find(">" if c == "<" else c, k + 1)
                if k > 0: j = k + 1; continue
            n += (c == "(") - (c == ")"); j += 1
            if n == 0: return j - 1
        return -1
    out, i, rx = "", 0, re.compile(r"\[([^\]]*)\]")
    while i < len(h):
        m = rx.match(h, i)
        if not m: out += h[i]; i += 1; continue
        out += m[1]; i = m.end(); j = close(i) if h[i:i + 1] == "(" else h.find("]", i) if h[i:i + 1] == "[" else -1
        if j >= 0: i = j + 1
    return out


HTML_TAG = re.compile(r"""</[A-Za-z][A-Za-z0-9-]*\s*>|<[A-Za-z][A-Za-z0-9-]*(?:\s+[A-Za-z_:][A-Za-z0-9_.:-]*(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'=<>`]+))?)*\s*/?>""")  # CommonMark のタグの構文だけ．「a<b の制約と c>d」は残す（監査 48-中3）


def _charter_facts(root):
    """CHARTER から目的・成功条件・範囲外・制約・締切・資源の節だけを抜く．現状の仮説など，他の節は名も載せず数だけ書く（監査 34-中8）"""
    out, on, omit, goal = [], False, 0, False; bar = re.compile("仮説|原因|経緯|現状|解釈|方針|知見|判定(の?結果)?([\\s（(:：].*)?$"); keep = False; cut = 0; code = ""  # cut：除いた小見出しの深さ．それより深い見出しは全て除く（監査 39-中1）
    X = open(os.path.join(root, "governance", "CHARTER.md"), encoding="utf-8").read().splitlines()
    for i, x in enumerate(X):  # コード囲みは，始まりと同じ記号で始まり以上の長さの行だけが閉じる．閉じる行の無い囲みは囲みとみなさず，後の仮説の節を漏らさない（監査 40-中2）
        shut = lambda y: re.fullmatch(r" {0,3}" + re.escape(code[0]) + "{%d,}[ \\t]*" % len(code), y); f = re.match(r" {0,3}(`{3,}(?=[^`]*$)|~{3,})", x); was = code
        if code: code = "" if shut(x) else code
        elif f: code = f[1]; code = code if any(shut(y) for y in X[i + 1:]) else ""
        m = None if was or code else re.match(r" {0,3}(#+)\s+(.*)", x); lv = len(m[1]) if m else 0; h = re.sub(r"[ \t]+#+[ \t]*$", "", m[2])if m else ""  # 閉じる #・末尾の空白・強調を除いてから分類する（監査 42-中2）
        h = _link_text(HTML_TAG.sub("", h)); h = re.sub(r"[*`\[\]]|~~|(?<!\w)_+|_+(?!\w)", "", h).strip(" \t　")  # 一部分だけの強調・リンクも表示の文字に直す（監査 43-中2）
        h = re.sub(r"判定[\s　]+(?=(の[\s　]*)?(基準|方法|条件|指標)[\s　]*($|[（(:：]))", "判定", h)  # 「判定 基準」は成功条件なので残す（監査 43-中1）
        if lv == 1: on = keep = False; cut = 0; continue
        if lv == 2: on = keep = bool(re.search("目的|成功条件|範囲外|制約|締切|資源", h)) and not bar.search(h); cut = 0; goal |= on and "目的" in h; omit += not on
        elif lv and keep and not (cut and lv > cut): on = not bar.search(h); cut = 0 if on else lv; omit += not on
        if on: out.append("##" + x.lstrip() if m else x)
    return out + ([] if goal else ["（CHARTER に目的の節が無い．要求の文だけから考える）"]) + ([f"（目的・条件でない節 {omit} つは載せていない）"] if omit else [])


def brief(c, root, req):
    """独立の検討役に渡す材料：目的・要求・事実だけ．判定・原因・知見・仮説は設計固着を招くので入れず，件数だけを示す"""
    R = reqs(root)
    if req not in R: raise Refuse(f"要求ID {req} が REQUIREMENTS.json に無い")
    E = c.execute("select e.*,f.principle from exp e left join family f on f.name=e.family where req_id=? order by e.id", (req,)).fetchall(); V = [r for r in E if r["verdict"] != "無効"]
    G = c.execute("select * from exp_flag where req_id=? order by id", (req,)).fetchall(); scope = [max([r["id"] for r in q], default=0) for q in (E, G)]
    if not V and not G: raise Refuse(f"要求 {req} の有効な実験も即時の旗も記録が無い．先に exp か exp-flag で事実を記録する")
    cell = lambda s: re.sub(r"[|\r\n]+", "／", str(s or ""))
    L = ["# 独立の検討の材料", "", "## 目的（governance/CHARTER.md の抜粋）", *_charter_facts(root), "", f"## 要求 {req}", f"- 文：{R[req].get('text', '')}", f"- 合格基準：{R[req].get('acceptance', '')}"]
    L += ["", "## 使った系統と原理"] + [f"- {k}：{p}" for k, p in {r["family"]: r["principle"] for r in V}.items()]
    L += ["", f"## 事実（有効な実験 {len(V)} 件．無効 {len(E) - len(V)} 件は除いた．実験者の判定・原因・知見・仮説は，見方を固定させないため載せていない）", "| 番号 | 日時 | 系統 | 指標（良い向き） | 値 |", "|---|---|---|---|---|"]
    L += [f"| {r['id']} | {r['t']} | {cell(r['family'])} | {cell(r['metric'])}（{r['dir']}） | {r['value']:g} |" for r in V]
    if G: L += ["", "## 即時の旗（記録者の申告．観測そのものか解釈かを疑って読む）"] + [f"- {r['t']} {r['kind']}：{cell(r['text'])}" for r in G]
    p = _facts_file(root, req, "brief"); write_atomic(p, "\n".join(L) + "\n\n" + DIRECTOR)
    ev(c, None, "brief", json.dumps({"req": req, "file": os.path.basename(p), "sha": sha_norm(p), "exp": scope[0], "flag": scope[1]}, ensure_ascii=False)); return p  # 見直しは，この材料が見た範囲だけを解く


REPLAN_FORM = """# 見直し：要求 {req}（{day}）
> 「> 」で始まる行は書式の案内で，検査の前に除かれる．残しても消してもよい．
## 止まった理由
{why}
## 対立仮説
> `- <仮説ID>：<内容>` を 3 つ以上（今の説明と両立しないものを含める）．ID は knowledge/HYPOTHESES.md にも書く．
## 判別実験
> 全ての仮説が「棄却する仮説」に 1 回は現れる．費用は正の数（全ての行で同じ単位）．
| 実験 | 棄却する仮説 | 棄却と判定する結果 | 費用 |
|---|---|---|---|
## 見直した階層
> `- <模型か問題設定か制約か評価指標か目的>：<何をなぜ変えるか>` を 1 つ以上．目的・成功条件を変えるときは，元の条件と並べてユーザーに示し，承認（request-approval）を通す．
## 未使用の系統
> `- <family で登録した名>：<選ぶ理由>` を 2 つ以上（この要求で有効な実験がまだ無い系統）．
## 使用済みの系統の再評価
> 問題設定・制約・評価指標・目的を見直した時だけ，未使用の系統の代わりに数える（上と合わせて 2 つ以上）．`- <使用済みの系統>：<見直しで前の結果が無効になる理由．20 字以上>`．解が存在しないと結論した時は，見直しでなく票を `infeasible` で終える．
## 解の存在の必要条件
> 要求を満たす解が存在するための条件と，今の事実との照合（20 字以上）．
## 独立の検討役の回答
> `- <テーマの中の回答のファイル>`．`brief {req}` の出力を経緯を渡さずに検討役へ渡し，回答をそのまま `answer_…md`（材料の brief_ を answer_ に替えた名）へ保存する．材料の後に増えた実験・旗は，この見直しでは解けない．
## 次の実験
> `- <判別実験の表の実験の名>：<選ぶ理由>`
"""


def replan_new(c, root, req):
    if req not in reqs(root): raise Refuse(f"要求ID {req} が REQUIREMENTS.json に無い")
    p = _facts_file(root, req, "replan"); w = stag_state(c, req)["why"]
    write_atomic(p, REPLAN_FORM.format(req=req, day=now()[:10], why="\n".join("- " + x for x in w) or "- 停滞の検出なし（定期の俯瞰）")); return p


def replan(c, root, req, path):
    """見直しの文書を検査し，合格なら要求の停止を解く．機械が確かめるのは形だけで，中身の質は独立の検討役の回答に依る"""
    if req not in reqs(root): raise Refuse(f"要求ID {req} が REQUIREMENTS.json に無い")
    p = os.path.abspath(path if os.path.isabs(path) or os.path.exists(path) else os.path.join(root, path)); bad = []
    if not os.path.isfile(p) or not inside(p, root): raise Refuse(f"見直しの文書がテーマの中に無い：{path}")
    sha = sha_norm(p); prev = c.execute("select * from replan where req_id=? order by id desc limit 1", (req,)).fetchone()
    if c.execute("select 1 from replan where sha=?", (sha,)).fetchone(): raise Refuse("この文書は前の見直しで使った．新しい事実で書き直す")
    raw, S, cur = [x for x in open(p, encoding="utf-8").read().splitlines() if not x.lstrip().startswith(">")], {}, None
    for x in raw:
        if x.startswith("## "): cur = _nk(x[3:]); S.setdefault(cur, [])
        elif cur: S[cur].append(x)
    sec = lambda k: S.get(k, [])
    items = lambda k: [(_nk(m[1]).strip("` "), _nk(m[2])) for x in sec(k) for m in [re.match(r"\s*[-*]\s*(.+?)\s*(?:[：:]\s*(.*))?$", x)] if m]
    H = {}
    for i, x in items("対立仮説"):
        if re.fullmatch(r"\S*\d\S*", i) and len(_nn(x)) >= 5 and _nn(x) not in {_nn(y) for y in H.values()}: H.setdefault(i, x)
    if len(H) < 3: bad.append(f"対立仮説が {len(H)} つ（3 つ以上．`- H1：<内容>` の形で，同じ文は 1 つと数える）")
    T = {}; hs = {_nn(k): k for k in H}
    for x in sec("判別実験"):
        if not x.strip().startswith("|"): continue
        q = [_nk(y) for y in x.strip().strip("|").split("|")]
        if q[0] == "実験" or all(re.fullmatch(r":?-+:?", y) for y in q): continue
        if len(q) != 4: bad.append(f"判別実験の行の欄が 4 つでない：{x.strip()[:50]}"); continue
        kill = {_nn(y) for y in re.split(r"[,、\s・]+", q[1]) if y}
        try: cost = float(q[3].replace(",", ""))
        except ValueError: cost = 0
        e = [w for w, no in ((f"仮説 {sorted(kill - set(hs))} が対立仮説に無い", kill - set(hs)), ("棄却する仮説が空", not kill), ("棄却と判定する結果が 5 字未満", len(_nn(q[2])) < 5), ("費用が正の数でない", not (math.isfinite(cost) and cost > 0)), ("実験の名が空か重複", not q[0] or q[0] in T)) if no]
        if e: bad.append(f"判別実験「{q[0]}」：" + "，".join(e))
        else: T[q[0]] = (kill, cost)
    miss = [k for n, k in hs.items() if n not in set().union(*(x[0] for x in T.values()))]
    if miss or not T: bad.append(f"判別実験で棄却できない仮説がある：{miss}" if T else "判別実験の表に有効な行が無い")
    lay = [k for k, x in items("見直した階層") if k in LAYERS and len(_nn(x)) >= 10]
    if not lay: bad.append("見直した階層が無い（" + "・".join(LAYERS) + " のどれかと，何をなぜ変えるかを 10 字以上）")
    used = {r[0] for r in c.execute("select distinct family from exp where req_id=? and verdict!='無効'", (req,))}
    fams = {_family(c, k) for k, _ in items("未使用の系統")} - {None} - used
    redo = {_family(c, k) for k, x in items("使用済みの系統の再評価") if len(_nn(x)) >= 20} & used if set(lay) - {"模型"} else set()
    if len(fams) + len(redo) < 2: bad.append(f"未使用の系統が {len(fams)} つ，認められる再評価が {len(redo)} つ（合わせて 2 つ以上．未使用の系統はfamily に登録済みで，この要求で有効な実験の無いもの．使用済みの系統の再評価は，模型以外の階層を見直し，前の結果が無効になる理由を 20 字以上書いた時に数える．使用済み：{'・'.join(sorted(used)) or 'なし'}）")
    if len(_nn("".join(sec("解の存在の必要条件")))) < 20: bad.append("解の存在の必要条件が 20 字未満")
    a = next((re.sub(r"^\s*[-*]\s*", "", x).strip().strip("`") for x in sec("独立の検討役の回答") if x.strip()), ""); m = re.match(r"\[[^\]]*\]\((.+)\)$", a); a = m[1] if m else a
    ap = os.path.abspath(os.path.join(root, a)) if a else ""
    if not ap or not os.path.isfile(ap) or not inside(ap, root) or os.path.getsize(ap) < 200: bad.append(f"独立の検討役の回答のファイルがテーマの中に無いか，200 バイト未満：{a or '未記入'}")
    elif os.path.normcase(ap) == os.path.normcase(p) or os.path.basename(ap).startswith(("brief_", "replan_")): bad.append("検討役の回答に，この文書・材料（brief_…）・見直しの文書を指定している")
    else:  # 回答を，それが見た材料に結び付ける（別件・古い材料の回答で解かない．監査 34-中9）
        bn = re.sub(r"^answer_", "brief_", os.path.basename(ap)); bp = os.path.join(os.path.dirname(ap), bn); logs = [json.loads(r[0]) for r in c.execute("select detail from log where event='brief' order by rowid desc")]
        src = next((o for o in logs if o["file"] == bn and o["req"] == req), None)
        if not src: bad.append(f"回答 {os.path.basename(ap)} に対応する材料（brief {req} が作った {bn}）の記録が無い．回答は材料の名の brief_ を answer_ に替えた名で保存する")
        elif not os.path.isfile(bp) or sha_norm(bp) != src["sha"]: bad.append(f"材料 {bn} が無いか，作った後に書き換えられた．`brief {req}` からやり直す")
        elif os.path.getmtime(ap) < os.path.getmtime(bp) - 2: bad.append("検討役の回答が材料より古い")
        elif prev and (c.execute("select 1 from log where event='replan' and detail like ?", (f'%"{bn}"%',)).fetchone() or src["exp"] < prev["last_exp"] or src["flag"] < prev["last_flag"]): bad.append(f"検討役の回答が前の見直しより古い．今の事実で検討し直す（`brief {req}`）")
    nx = [k for k, x in items("次の実験") if k in T and len(_nn(x)) >= 10]
    if not nx: bad.append("次の実験が無い（判別実験の表の実験の名と，選ぶ理由を 10 字以上）")
    if bad: raise Refuse("見直しの文書が要件を満たさない：\n- " + "\n- ".join(bad))
    c.execute("insert into replan(t,req_id,path,sha,last_exp,last_flag,max_exp) values(?,?,?,?,?,?,(select coalesce(max(id),0) from exp where req_id=?))", (now(), req, os.path.relpath(p, root).replace("\\", "/"), sha, src["exp"], src["flag"], req))  # 材料を作った後の記録は検討されていないので，解く範囲に入れない（監査 34-重大3）
    ev(c, None, "replan", json.dumps({"req": req, "brief": bn, "answer_sha": sha_norm(ap)}, ensure_ascii=False)); left = stag_state(c, req)["why"]
    rank = sorted(((len(k) / w, n) for n, (k, w) in T.items()), reverse=True)
    return ("見直しを記録したが，材料の後の記録で止まったまま（" + "／".join(left) + f"）．`brief {req}` からもう一度見直す" if left else "見直しを記録し，要求の停止を解いた") + "．棄却できる仮説の数 ÷ 費用の順：" + "，".join(f"{n} {s:.3g}" for s, n in rank) + ("" if nx[0] == rank[0][1] or dict((n, s) for s, n in rank)[nx[0]] == rank[0][0] else f"\n注意：次の実験「{nx[0]}」は最も効率の良い「{rank[0][1]}」と違う．理由が妥当かを確かめる") + \
        ("\n目的を見直した：元の条件と並べてユーザーに示し，request-approval の承認を得るまで CHARTER.md を変えない" if "目的" in lay else "")


def ready(c):  # 優先度が先，同じ優先度なら着手中が先（P0 の新しい票は着手中の P4 に割り込む．査読 P04）
    wake(c); st = {x[0]: x[1] for x in c.execute("select id,status from task")}; stop = stagnant(c)  # 停滞した要求の票は，見直し（replan）まで渡さない
    rs = [r for r in c.execute("select * from task where status in ('ready','doing')") if r["req_id"] not in stop and not deps_state(c, r, st)[0]]
    return sorted(rs, key=lambda r: (PRI[r["priority"]], r["status"] != "doing", r["id"]))


def blocked(c):
    st = {x[0]: x[1] for x in c.execute("select id,status from task")}
    return [(r, deps_state(c, r, st)[1]) for r in c.execute("select * from task where status='ready'") if deps_state(c, r, st)[1]]


def claim(c, owner):
    root = root_of(c.execute("pragma database_list").fetchone()[2])
    if root and jload(pj_path(root)).get("state") == "paused": raise Refuse("停止中のテーマ（resume で再開）")
    c.execute("begin immediate")  # 2 つのスレッドが同じ票を取らない（監査 A11）
    try:
        stop = stagnant(c); mine = next((r for r in c.execute("select * from task where status='doing' and owner=? order by id", (owner,)).fetchall() if r["req_id"] not in stop), None)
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
    stop = stagnant(c)
    if r["req_id"] in stop: raise Refuse(stag_text(r["req_id"], stop[r["req_id"]]))
    cur = c.execute("update task set status='doing',owner=?,claimed=?,updated=? where id=? and status='ready'", (owner, now(), now(), r["id"]))
    if cur.rowcount != 1: raise Refuse(f"票 {r['id']} は {get(c, i)['status']}．start できるのは ready だけ")
    ev(c, r["id"], "start", owner or "")


def own_check(r, caller, force):  # 所有者の照合（査読 I02）．呼び出し元が特定でき，所有者と違えば拒否（--force "<理由>" で記録して通す）
    if r["owner"] and caller and r["owner"] != caller and not force:
        raise Refuse(f"票 {r['id']} の所有者は {r['owner'][:8]}（呼び出し元 {caller[:8]}）．他の会話の票は完了・失敗にしない（理由があれば --force \"<理由>\"）")


def done(c, root, i, caller=None, force="", no_exp=""):
    r = get(c, i)
    if r["status"] not in ("ready", "doing", "stale"): raise Refuse(f"票 {r['id']} は {r['status']}．done にできるのは ready・doing・stale だけ")
    own_check(r, caller, force)
    if deps_state(c, r)[0]: raise Refuse(f"票 {r['id']} の依存が未完了：{deps_state(c, r)[0]}（依存を飛ばした完了を記録しない）")
    exp_required(c, root, r, no_exp)
    crit = json.loads(r["criteria"] or "{}")
    if crit and fingerprint(root, crit) != crit:
        bad = [k for k, v in fingerprint(root, crit).items() if v != crit[k]]
        raise Refuse(f"票 {r['id']} の評価基準のファイル {bad} が登録の後に変わった．基準を変えて合格させない：変更が正当なら `criteria-reset {r['id']} \"<理由>\"` で記録してから done（記録は報告に出る）")
    seen = lambda: fingerprint(root, watched(root, json.loads(r["watch"] or "[]")))
    f1 = seen()
    for _ in range(2):  # 判定した成果物と記録する成果物を同じにする（チャットの査読 A16-C01）．判定が成果物を作り直す票のため，変わった時は 1 回だけ判定をやり直す
        f0 = f1
        try:
            p = subprocess.run(**_sh(r["done_check"]), capture_output=True, text=True, cwd=root,
                               encoding="utf-8", errors="replace", timeout=600)  # 日本語の cp932 の出力でも落ちない（監査 A2）
            rc, out = p.returncode, (p.stdout or "") + (p.stderr or "")
        except subprocess.TimeoutExpired:
            rc, out = -1, "完了判定が 600 秒で終わらない"
        f1 = seen()
        if rc != 0 or f1 == f0: break
    if rc == 0 and f1 != f0 and not force:
        raise Refuse(f"票 {r['id']} の成果物 {sorted(k for k in set(f0) | set(f1) if f0.get(k) != f1.get(k))[:5]} が，2 回の完了判定の間にどちらも変わった．判定した版と記録する版が一致しないので完了にしない：書き換えている処理を止めてからやり直す．判定のコマンド自身が毎回違う中身を書く票は，生成を判定から分ける（理由があれば --force \"<理由>\"）")
    if rc == 0 and crit and fingerprint(root, crit) != crit: raise Refuse(f"票 {r['id']} の評価基準のファイルが完了判定の間に変わった．基準を戻してからやり直す")
    if rc == 0:
        fp = json.dumps(f1, ensure_ascii=False)
        evd = json.dumps({"t": now(), "out_sha": hashlib.sha256(out.encode()).hexdigest()[:16], "out_tail": out[-400:], "by": caller, "force": force}, ensure_ascii=False)
        cur = c.execute("update task set status='done',updated=?,done_fp=?,evidence=? where id=? and status=? and attempts=?", (now(), fp, evd, r["id"], r["status"], r["attempts"]))
        if cur.rowcount != 1: raise Refuse(f"票 {r['id']} の状態が判定の間に他の処理で変わった．status で確かめてやり直す")
        ev(c, r["id"], "done", evd); return True
    fail(c, r["id"], f"完了判定が不合格（終了コード {rc}）: " + out[-300:], caller, force, no_exp); return False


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
                                   capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, env={**os.environ, "LC_ALL": "C"})  # 下の判定は英語の文面による
                empty = "does not have any commits" in (g.stderr or "")  # commit が 0 件の倉庫には数える対象が無い（監査 L4）．枝の参照が消えた倉庫も同じ文面なので，ほかの枝か操作の記録に commit があれば告げる（0.5.25 の監査 低2）
                if empty:
                    h = subprocess.run(["git", "-C", root, "rev-list", "-n1", "--all", "--reflog"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, env={**os.environ, "LC_ALL": "C"}); empty = h.returncode == 0 and not h.stdout.strip()
                if g.returncode != 0 and not empty and "not a git repository" not in (g.stderr or ""):
                    out.append(f"逸脱の検知（commit と票の対応）が働かない：git の失敗 {(g.stderr or '').strip()[:80]}")
                ts = [x for x in (g.stdout.splitlines() if g.returncode == 0 else []) if x.strip()
                      and not re.search(r"票\s*\d+|監査|査読", x.split(" ", 1)[1] if " " in x else "")  # 票・監査に結び付けた commit は数えない（監査：done の直後の直しの誤検知）
                      and datetime.datetime.fromisoformat(x.split(" ", 1)[0]).astimezone().replace(tzinfo=None).isoformat(timespec="seconds") > last]
            except (OSError, subprocess.TimeoutExpired, ValueError) as e:  # 黙って 0 件にすると，過負荷の間の検知漏れが「逸脱なし」に見える（LESSON-029）
                ts = []; up = os.path.abspath(root); repo = lambda d: os.path.isfile(os.path.join(d, ".git")) or os.path.exists(os.path.join(d, ".git", "HEAD"))  # HEAD の無い .git は git も倉庫と認めない（中身の無い残骸で誤検知した）
                while not repo(up) and os.path.dirname(up) != up: up = os.path.dirname(up)
                if not isinstance(e, FileNotFoundError) or repo(up):  # git も倉庫も無い PC では調べる対象が無い（監査 中2）
                    out.append(f"逸脱の検知（commit と票の対応）が働かない：{'git log が 30 秒で終わらない（PC の負荷．後で drift をやり直す）' if isinstance(e, subprocess.TimeoutExpired) else type(e).__name__ + ' ' + str(e)[:80]}")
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


def fail(c, i, why, caller=None, force="", no_exp=""):
    r = get(c, i)
    if r["status"] not in ("ready", "doing", "stale"): raise Refuse(f"票 {r['id']} は {r['status']}．fail にできるのは ready・doing・stale だけ")
    own_check(r, caller, force); exp_required(c, root_of(c.execute("pragma database_list").fetchone()[2] or os.sep), r, no_exp)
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
    元の票に依存する票の依存を新しい票へ付け替える．元の失敗の記録は消さない（check の停滞の集計に残る：置き換えで停滞を隠さない）．
    検査と付け替えは 1 つのトランザクションで行う（途中で落ちても，間に他の処理が依存を変えても，半端な状態を残さない．Codex 69-中2）"""
    c.execute("begin immediate")
    try: _supersede(c, i, j, why); c.execute("commit")
    except BaseException:
        try: c.execute("rollback")
        except sqlite3.Error: pass  # 巻き戻しの失敗で元の原因を隠さない
        raise


def _supersede(c, i, j, why):
    r, n = get(c, i), get(c, j)
    if not why.strip(): raise Refuse("置き換えの理由が要る")
    if r["id"] == n["id"]: raise Refuse("同じ票には置き換えられない")
    if r["status"] not in ("ready", "doing", "stale", "stalled", "infeasible", "deferred"): raise Refuse(f"票 {r['id']} は {r['status']}．置き換えられるのは ready・doing・stale・stalled・infeasible・deferred だけ")
    if n["status"] == "superseded": raise Refuse(f"置き換え先の票 {n['id']} 自体が置き換え済み")
    if n["req_id"] != r["req_id"]: raise Refuse(f"置き換え先は同じ要求の票にする（{r['req_id']} と {n['req_id']}）")
    dep = {t["id"]: json.loads(t["depends"]) for t in c.execute("select id,depends from task").fetchall()}; seen, todo = set(), [n["id"]]
    while todo:  # 間接の依存も辿る：付け替えると循環し，どの票も着手できなくなる
        x = todo.pop()
        if x in seen: continue
        seen.add(x); todo += dep.get(x, [])
    if r["id"] in seen: raise Refuse(f"置き換え先の票 {n['id']} が元の票に依存している（間接を含む）")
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


_ASSENT = re.compile(r"承認|了承|許可|OK|Ok|ok")
_AP = r"AP-[0-9A-F]{6}"; _IDS = rf"{_AP}(?: ?(?:と|・|/|および) ?{_AP}){{0,5}}"; _PART = r"(?: ?(?:を|は|も|の件[はをも]?|について[は]?))?"
_REQ = r"(?:お願い(?:(?:し|致し|いたし)ます)?|(?:よろしく|宜しく)(?:お願い(?:(?:し|致し|いたし)ます)?)?)"
_YES = rf"(?:承認|了承|許可|OK|Ok|ok)(?: ?(?:し(?:ます|ました|た)|する|です|だ|よ|(?:いた|致)し(?:ます|ました)|で(?:良い|よい|いい)(?:です)?|[でを]?{_REQ}))?"
_OBJ = r"(?: ?の)? ?(?:目的|要求(?:の?台帳)?|内容|変更)(?:の変更)?"  # 承認の対象の名（approve の対象は目的と要求だけ）：「AP-… 要求の台帳を承認します」を拒否していた（test_package）
_FORM = re.compile(rf"(?:(?:はい|了解|では|それでは) ?)?(?:{_IDS}(?:{_OBJ})?{_PART} ?[：:]? ?{_YES}(?: {_REQ})?|(?:承認|了承|許可|OK|Ok|ok)(?: ?(?:し(?:ます|ました)|です))? ?[：:]? ?{_IDS})")
_BARE = re.compile(rf"{_IDS}{_PART} ?[：:]?"); _YES1 = re.compile(_YES)
_PLUS = re.compile(rf"はい|了解(?:です|しました)?|では|それでは|(?:(?:内容|差分|変更|要約)を?)?確認(?:した|しました|済み(?:です)?)|{_REQ}|ありがとう(?:ございます)?|(?:続けて|進めて)(?:ください|下さい)?|続けて進めて(?:ください|下さい)?|問題(?:ない|無い|なし|ありません)(?:です)?|以上(?:です)?")


def _own_words(t):
    """発言から，エディタが自動で付ける札（<ide_…>）だけを除く．発言の全体が 1 つの貼り付けなら，その中身を発言とする（利用者が承認の文を貼って送った．33 字の短い貼り付けにも印が付く．12/25 集計）"""
    out, p, rx = [], 0, re.compile(r"<(ide_[a-z_]{1,40})>")
    while True:
        m = rx.search(t, p); e = t.find(f"</{m[1]}>", m.end()) if m else -1
        if e < 0: break
        out.append(t[p:m.start()]); p = e + len(m[1]) + 3
    t = ("".join(out) + t[p:]).strip(); m = re.match(r"<pasted_content[^>]{0,200}>", t); k = t.rfind("</pasted_content") if m else -1
    if k >= m.end() if m else False:
        if re.fullmatch(r"</pasted_content[^>]{0,200}>", t[k:]): t = t[m.end():k].strip()
    return t


def _assented(t, aid):
    """承認の依頼番号を含む発言 t が，ユーザー自身の承認か（チャットの査読 A16-H05）．
    発言の全体を句読点と改行で節に切り，全ての節が，承認の形（_FORM：「AP-… 承認」「AP-… を承認します」など），番号だけの節（_BARE）と承認の語だけの節（_YES）の隣り合い，
    固定の付け足し（_PLUS：はい・よろしくお願いします・確認しました など）のどれかと全文一致した時だけ真．それ以外は拒否し，決まった形で書き直してもらう（害は書き直し 1 回）．
    以前の，番号の節だけを形で照合し前後の文を禁止語で調べる方式は，「AP-… 承認，後で」「まだ，AP-… 承認」「以下は悪い見本：…」などを承認と誤り，反例が尽きなかった（12/25 の独立監査で 58 件）"""
    t = _own_words(t)
    if len(t) > 300: return False
    t = re.sub(r"[ \t\u3000\xa0]+", " ", t); t = re.sub(r"[「『“\"`] ?(" + _AP + r") ?[」』”\"`]", r"\1", t)
    m = re.fullmatch(r"[「『“\"`]([^「」『』“”\"`\n]*)[」』”\"`][．。]?", t); t = m[1] if m else t
    ids = lambda x: re.findall(_AP, x); form, seq = False, []
    for x in re.split(r"[．。.！!、，,｡､\r\n]", t):
        x = x.strip()
        if not x or _PLUS.fullmatch(x): continue
        if _FORM.fullmatch(x): form |= aid in ids(x); seq.append("F")
        elif _BARE.fullmatch(x): seq.append(x)
        elif _YES1.fullmatch(x): seq.append("Y")
        else: return False
    bare = [k for k, x in enumerate(seq) if x not in ("F", "Y")]
    if not bare: return form
    if len(bare) != 1 or seq.count("Y") != 1 or abs(seq.index("Y") - bare[0]) != 1: return False  # 承認の語がどの番号のものかを決められない
    return form or aid in ids(seq[bare[0]])


def _queued_human(o):
    """作業中に届いた人の発言なら本文（文字列か text の並び）を，違えば None を返す．Claude Code は手番の途中の発言を type=user でなく attachment（queued_command）の行に残す．
    背景の処理の完了通知も同じ形で残るので，出どころ（origin.kind=human）と種別（commandMode=prompt）の両方が一致する行だけを人の発言とする"""
    a = o.get("attachment") if o.get("type") == "attachment" else None
    if not isinstance(a, dict) or a.get("type") != "queued_command" or a.get("commandMode") != "prompt" or a.get("isMeta"): return None
    g = a.get("origin")
    return a.get("prompt") if isinstance(g, dict) and g.get("kind") == "human" and isinstance(a.get("prompt"), (str, list)) else None


def _injected(o):
    """type=user の行が，属性から見て自動の注入（技能の本文・要約・内部エージェント・背景の完了通知）か．人の発言には origin.kind=human が付くか，origin が無い（12/26 の記録 40 本で確認）"""
    g = o.get("origin"); return bool(o.get("isMeta") or o.get("isCompactSummary") or o.get("isSidechain") or (isinstance(g, dict) and g.get("kind") not in (None, "human")))


def _human_text(o):
    """記録の 1 行（復号済み）から，人の発言の本文を返す（作業中に届いた形を含む．人の発言でなければ None）．道具の結果も type=user の行に残るが，本文に数えない"""
    if not isinstance(o, dict): return None
    m = _queued_human(o)
    if m is None and o.get("type") == "user" and not _injected(o) and isinstance(o.get("message"), dict): m = o["message"].get("content")
    if isinstance(m, list): m = "".join(x["text"] for x in m if isinstance(x, dict) and x.get("type") == "text" and isinstance(x.get("text"), str))
    return m if isinstance(m, str) else None


def user_said(quote, root=None, days=60, session=None, after=None, aid=None):
    """ユーザーの発言（Claude Code の記録の type=user の本文と，作業中に届いた人の発言＝_queued_human の行．調査係・要約・自動の注入は除く）に引用が実在するか．
    探すのはテーマのフォルダで開いたスレッドの記録だけ（全体は大きすぎて数分かかる）．別のフォルダで承認したときは
    session（会話の ID）を指定して，その 1 本だけを読む．行は引用の文字列で先に絞る．"""
    q = re.sub(r"\s+", "", _own_words(quote))  # 発言と同じく，エディタの札を除いてから比べる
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
                        if key not in line and ekey not in line and '"queued_command"' not in line: continue  # \\uXXXX で保存された記録も拾う（Codex 15）
                        try: o = json.loads(line)
                        except Exception: continue
                        if not isinstance(o, dict): continue
                        qa = _queued_human(o)  # 作業中に届いた人の発言（12/26：1/4 までの特例の指示がこの形で届き，根拠として見つからなかった）
                        if qa is None and o.get("type") != "user" or _injected(o): continue
                        if "交代票 R" in line or "（交代票" in line: continue  # 交代の指示文はエージェントが書く（承認の偽装の経路．監査 0.5-3）
                        m = (o.get("message") or {}).get("content") if qa is None else qa
                        t = m if isinstance(m, str) else "".join(x["text"] for x in m if isinstance(x, dict) and x.get("type") == "text" and isinstance(x.get("text"), str)) if isinstance(m, list) else ""
                        if "交代票 R" in t or "（交代票" in t: continue  # \uXXXX で保存された行は復号した本文で除く（監査 usersaid-重大1）
                        tn = re.sub(r"\s+", "", _own_words(t)); i = tn.find(q)  # エディタで選択中のファイルの中身（<ide_selection>）は，ユーザーの言葉でない（自己監査 38）
                        if i < 0: continue
                        if not session and os.path.basename(os.path.dirname(f)).lower() != proj_key(root).lower():  # 名前の似た兄弟テーマの記録を混ぜない（Codex 14）
                            cw = o.get("cwd")
                            if not isinstance(cw, str) or not os.path.isabs(cw): continue  # 所属を確かめられない行を，この処理の作業フォルダで補わない（監査 usersaid2-重大1）
                            cw = os.path.normcase(os.path.abspath(cw))
                            rt = os.path.normcase(os.path.abspath(root))
                            if cw != rt and not cw.startswith(rt.rstrip("\\/") + os.sep): continue  # 名前の前方が同じ兄弟フォルダを除く（監査 usersaid-重大2）
                        if not aid and NEG.search(tn[i:i + len(q) + 12]): continue  # 「承認しません」等の否定の発言は証拠にしない（Codex 1）．依頼番号のある承認は _assented が全ての節を照合する：「承認。問題ありません」を「ません」で拒否していた（監査 audit22-1）
                        if aid and not _assented(t, aid): continue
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
    if not _ASSENT.search(quote): raise Refuse("引用に承認の意思の語（承認・了承・OK など）が無い")
    src = user_said(quote, root, session=session, after=rq["ts"] - 2, aid=rq["id"])
    if not src: raise Refuse("その引用（依頼番号を含む）はユーザーの承認の発言として記録に見つからない（引用・例示・問いの中の番号は承認にしない．「AP-XXXXXX 承認」のように，番号と承認の語だけの節で書かれた発言が要る）．承認はユーザーの発言の原文を引用して行う")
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
    if CFG.get("home") and os.path.normcase(os.path.abspath(root)) == os.path.normcase(os.path.abspath(CFG["home"])):  # 届け出は本体のテーマだけに出す
        probs += [f"不具合の届け出 {o['id']}（{o.get('t')}，{os.path.basename(str(o.get('cwd') or ''))}）：{o['text'][:200]}．内容は他の会話の報告として確かめてから直し，`issue-done {o['id']} <処置>`" for o in issues_open()[:5]]
        probs += gate_py_probs() + list(filter(None, [_py_cfg_prob(), _watch_task_prob()]))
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
    probs += stag_probs(c) + drift(c, root)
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
    out = stag_conf()[1]
    try: st = jload(ACCT_F) if os.path.exists(ACCT_F) else {}
    except Exception: return out
    w = (st.get("quota") or {}).get("warn") if isinstance(st.get("quota"), dict) else None
    if w: out.append(f"設定の誤り：{w}")
    iv = CFG.get("official_query_s")
    if iv is not None and (not _num(iv) or iv < 0): out.append(f"設定の誤り：official_query_s は 0 以上の数で書く（今の値 {iv!r}）．公式の使用率を問い合わせていない")
    if st.get("rc_warn"): out.append(f"設定の誤り：{st['rc_warn']}")
    if IS_BODY and isinstance(st.get("hung"), dict): out += [f"{os.path.basename(k)}：窓が固まっている（{v.get('since')} から．{v.get('why')}）．{HUNG_PROBE_S / 60:.0f} 分ごとに開き直しを試している．続くなら，その窓を閉じて開き直す" for k, v in st["hung"].items()]
    if IS_BODY and isinstance(st.get("vsstale"), dict): out.append(_stale_msg(st["vsstale"]))
    if IS_BODY and isinstance(st.get("orphans"), dict): out += [f"{k}：{v}（自動の再開が届かない）" for k, v in st["orphans"].items()]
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


def write_now(c, root, fresh=None):
    """fresh：True＝載せない，False＝条件を満たせば必ず載せる（交代の未成立の巻き戻し），None＝受領待ち・予約の票があれば載せない．
    交代の直前に新しい会話のために書く（旧い会話の文脈に基づく「交代せよ」の節を載せない．票 24：開始時に誤った指示が載っていた）"""
    rs = ready(c)[:3]; st = list(c.execute("select id,req_id,title,note from task where status='stalled'"))
    bl = blocked(c); probs = check(c, root, run_tests=False)
    les = [l for l in jload(os.path.join(root, "knowledge", "LESSONS.json"))["lessons"] if l.get("status") == "approved"]
    pj = jload(pj_path(root))
    m = [f"# 現在の状況（aros.py が自動で書く．手で編集しない．{now()}）", f"テーマの恒久 ID：{pj.get('theme_id', '未登録（aros.py register）')}", ""]
    if pj.get("state") == "paused":
        m += [f"## 停止中（{pj.get('paused_at','')}：{pj.get('paused_why','')}）", "- ユーザーが再開を指示するまで作業票に着手しない．再開は `aros.py resume`．", ""]
    ctx = last_context(root); soft, hard = ctx_limits()
    if fresh is None: fresh = _rot_waiting(root)  # 予約・受領待ちの交代票がある：新しい会話が読む NOW に旧い会話向けの交代の節を戻さない（監査 1fc4955-中1）
    if ctx and ctx >= soft and not fresh:
        m += [f"## セッションの交代（直近の文脈 {ctx:,} トークン ≥ 目安 {soft:,}．{hard:,} を超えると門が交代以外の道具を拒否する）",
              "- ユーザーに頼まず自分で交代する：今の小さな区切りで `aros.py handoff` を書き，`aros.py rotate` で新しい会話を開く．新しい会話が `takeover` で受領すると，この会話の道具は門が拒否する．", ""]
    m += ["## 次の作業票（確認を挟まず上から着手する）"]
    if rs: m += [f"- #{r['id']} {r['priority']} {r['req_id']} {r['title']}（{r['status']}．完了判定：`{r['done_check']}`）" for r in rs]
    elif bl or st or stagnant(c) or c.execute("select count(*) from task where status='infeasible'").fetchone()[0]: m += ["- 着手できる票なし：停滞・実行不能・阻まれた票の解消（要対処を参照）が先"]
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
    pj = jload(pj_path(root)); T = list(c.execute("select * from task order by id")); stop = stagnant(c)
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
        rows.append(f"- {k} {v.get('text','')[:40]}：{s}{'（研究の停滞で停止中）' if k in stop else ''}．{a_s}")
    def _forced(d):
        try: return bool(json.loads(d or "{}").get("force"))
        except Exception: return False
    rows += ["", "### 基準の変更・強制の記録（査読 Q07．監査で確かめる）"] + ([f"- 票 {r[0]} {r[1]}：{r[2][:120]}" for r in c.execute("select task,event,detail from log where event in ('criteria-reset','exp-missing','done')") if r[1] != "done" or _forced(r[2])] or ["- なし"])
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
         *([f"<p><a href='{_esc(pathlib.Path(shared('usage.html')).as_uri())}'>全アカウントの使用状況とシフトの案</a></p>"] if os.path.exists(shared("usage.html")) else []),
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
    r = subprocess.run([_py(), "-X", "utf8", pa, "--days", str(days), "--out", outd, "--cache", os.path.join(outd, "cache.json")],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3600)
    if r.returncode: raise Refuse("性能監査が失敗：" + (r.stderr or "")[-500:])
    dashboard(); return r.stdout


# ---------- スレッドの交代（文脈が目安を超えたら，スレッド自身が新しい会話を開いて続きを渡す．headless は使わない） ----------
def _child_env():
    """起動する外部の道具（VS Code など）へ名乗り AROS_SESSION を渡さない．渡すと，その道具の下で動く全ての会話が同じ名乗りを継いで
    呼び出し元の特定を誤る（12/22 届け出 1be5ee3c）"""
    return {k: v for k, v in os.environ.items() if k not in ("AROS_SESSION", "CLAUDE_CODE_SESSION_ID")}


def open_uri(u):
    if os.environ.get("AROS_NO_OPEN"): return "（試験のため開かない）"
    if os.name == "nt":  # startfile は環境を指定できない：起動の間だけ名乗りを外す（1be5ee3c）
        v = {k: os.environ.pop(k) for k in ("AROS_SESSION", "CLAUDE_CODE_SESSION_ID") if k in os.environ}
        try: os.startfile(u)
        finally: os.environ.update(v)
    elif sys.platform == "darwin": subprocess.Popen(["open", u])
    else: subprocess.Popen(["xdg-open", u])
    return "開いた"


ROT_D = os.path.join(STATE_DIR, "rotations")


def _rot_lim():  # 受領待ちの票を「生きている」とみなす期間（takeover の失効の判定と同じ）
    return max(float(os.environ.get("AROS_ROTATE_WAIT", "300")), float(os.environ.get("AROS_ROTATE_TOTAL", "540"))) + 60


_ROT = {"d": None, "m": {}, "t": 0.0, "n": 0}  # 交代票の写し {名: [更新時刻 ns, 大きさ, 中身]}・置き場・最後に書いた時刻・書いていない変化の数


def _rot_sum(m): return hashlib.sha256(json.dumps(m, ensure_ascii=False, sort_keys=True).encode("utf-8", "surrogatepass")).hexdigest()


def _rot_all():
    """全ての交代票 [(パス, 中身)]．読むだけに使い，中身を書き換えない（書き換える処理は錠の中で jload する）．読めない票は除き，次の回に読み直す．
    フォルダの一覧だけで変化を調べ，変わった票だけを開く．写しは 1 つのファイルに残す：PC の起動の直後は 1,414 件を 1 件ずつ開く間，会話の復旧が進まなかった（12/28．20261228_hdd_bottleneck.md）"""
    f = os.path.join(STATE_DIR, "rot_cache.json"); m = _ROT["m"]
    if _ROT["d"] != ROT_D:
        try: m = jload(f); m = {k: v for k, v in m["m"].items() if isinstance(v, list) and len(v) == 3 and isinstance(v[2], dict)} if m.get("d") == ROT_D and m.get("h") == _rot_sum(m["m"]) else {}  # 照合の値が合わない写しは，構文が正しくても使わない（監査 38・39・42 の重大4）
        except Exception: m = {}  # 無い・壊れている：全て読み直す
        _ROT.update(d=ROT_D, t=0.0, n=0)
    new, out, n = {}, [], 0
    try:
        with os.scandir(ROT_D) as it: L = [e for e in it if e.name.endswith(".json")]
    except OSError: L = []
    for e in L:
        try:
            s_ = e.stat(); v = m.get(e.name)
            if not v or v[0] != s_.st_mtime_ns or v[1] != s_.st_size:
                v = [s_.st_mtime_ns, s_.st_size, jload(e.path)]; n += 1
                if not isinstance(v[2], dict): continue
        except (OSError, ValueError): continue
        new[e.name] = v; out.append((os.path.join(ROT_D, e.name), v[2]))
    _ROT["m"] = new; _ROT["n"] += n
    if _ROT["n"] and (_ROT["n"] >= 20 or time.time() - _ROT["t"] > 600):  # 写しが古くても，次の起動で開く票が少し増えるだけ
        try: write_atomic(f, json.dumps({"d": ROT_D, "h": _rot_sum(new), "m": new}, ensure_ascii=False)); _ROT.update(t=time.time(), n=0)
        except Exception: _ROT["t"] = time.time()
    return out


def _same_theme(a, b): return bool(a and b) and norm(a) == norm(b)  # ドライブ名の大文字・小文字の違いを同じフォルダとみなす（12/16：2 枚の票で大小文字が違った）


def _rot_waiting(root):
    """root のテーマに受領待ち（pending．期限内）か予約（reserved．期限内）の交代票があるか（監査 1fc4955-中1）"""
    tn = time.time()
    for q, o in _rot_all():
        if not _same_theme(o.get("root"), root): continue
        st = o.get("status")
        if st == "pending" and tn - (o.get("t") or 0) <= _rot_lim(): return True
        if st == "reserved" and tn - (o.get("reserved_t") or o.get("t") or 0) <= _RES_TTL: return True
    return False


def _rot_issue(rec, rp):
    """交代票を発行する．12/16 磁気：rotate が Claude Code により背景へ回され，会話が状況の確認のつもりで rotate を再び呼び，
    1 枚目の受領の 4 秒後に 2 枚目が出て交代先が 2 つでき，同じ組版フォルダを消し合った．発行の排他の中で，同じ交代元の受領済みの票，
    または同じ交代元か同じテーマの受領待ちの票があれば発行せずにその票を返す（テーマごとに有効な票は 1 枚）"""
    frm = str(rec.get("from") or "").lower()
    with locked(os.path.join(ROT_D, "_issue")):
        hit = None
        for q, o in _rot_all():
            st, of = o.get("status"), str(o.get("from") or "").lower()
            if st == "accepted" and frm and of == frm and o.get("tag") not in _rot_undone() and _same_theme(o.get("root"), rec.get("root")): return dict(o)  # この会話は既に交代した（別テーマの票は名乗りの取り違えなので返さない．届け出 1be5ee3c・91e32da4 の多重防御）
            if st == "reserved" and time.time() - o.get("reserved_t", o.get("t", 0)) <= _RES_TTL and ((frm and of == frm) or _same_theme(o.get("root"), rec.get("root"))): hit = o  # 予約（票 16）も 1 テーマ 1 枚
            if st == "pending" and time.time() - o.get("t", 0) <= _rot_lim() and ((frm and of == frm) or _same_theme(o.get("root"), rec.get("root"))): hit = o
        if hit: return dict(hit)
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
    if not frm and not os.environ.get("AROS_NO_OPEN"): raise Refuse("呼び出し元の会話を特定できない（門 ~/.aros/env/ctx_guard.py がこの命令を記録していない：門が古い版で命令の形（空白を含む引用付きのパスなど）を認めないか，PreToolUse に無い）．本体の門と diff し，違えば本体で release-check，PreToolUse に無ければ `aros.py setup --apply-hooks`")
    fc = next((c for c in (_jsonl_cwd(p) for p in glob.glob(os.path.join(transcripts_root(), "*", str(frm) + ".jsonl"))) if c), None) if frm and root else None
    if fc:  # 12/25 R94c59332：あるテーマの交代が別のテーマの会話を交代元と記録し，その別のテーマの交代先が作られないまま止まった
        ab = [[os.path.normcase(f(x)).rstrip("\\/") + os.sep for x in (fc, root)] for f in (os.path.abspath, os.path.realpath)]  # 接合点を通した同じ実体（監査 audit22-5）も，テーマの中の接合点が外を指すフォルダ（監査 audit23-2）も，別のフォルダと取らない
        if not any(a_.startswith(b_) or b_.startswith(a_) for a_, b_ in ab): raise Refuse(f"呼び出し元の会話 {str(frm)[:8]} は別のフォルダ（{fc}）の会話で，テーマ {root} の交代元にできない．そのテーマの会話から rotate する")
        rf = root_of(fc)  # テーマの中の接合点が別のテーマを指すと，上の照合は通る．会話のテーマは root_of で決まる（監査 audit24-5）
        if rf and os.path.normcase(os.path.realpath(rf)) != os.path.normcase(os.path.realpath(root)): raise Refuse(f"呼び出し元の会話 {str(frm)[:8]} は別のフォルダのテーマ（{rf}）の会話で，テーマ {root} の交代元にできない．そのテーマの会話から rotate する")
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
    # 2027-01-01：新しい会話が毎回読む文なので，命令 1 つにした（旧 313〜655 字）．進め方は受領の出力とテーマの CLAUDE.md が伝え，先に別の道具を使えば門が絶対パスの命令を返す．
    # 先頭の「（交代票 TAG）」は，交代先の判定（ctx_guard.tag_in）・承認の偽装よけ・人の発言との区別（perf_compare・baseline の AUTO）が読む
    ap = ".aros/aros.py" if root and me == os.path.join(root, ".aros", "aros.py") else f"\"{rec['aros']}\""  # 窓はテーマのフォルダで開く
    prompt = f"（交代票 {tag}）`python -X utf8 {ap} takeover {tag}`{prompt_head}{extra}".strip()
    # 全体の締切を 1 つにする（監査 V13-M1）：呼び出しの Bash の timeout 600 秒より前に，画面の待ち・送信・受領の待ち・失効の処理まで終える
    t0 = time.time(); deadline = t0 + float(os.environ.get("AROS_ROTATE_DEADLINE", "570"))
    sw = min(t0 + float(os.environ.get("AROS_SCREEN_WAIT", "300")), deadline - 440)  # 窓の切替（最長約 145 秒）・送信（1 回目の確認 130 秒と打ち直し 1 回で最長約 200 秒．監査 merge20261223-10e）・受領の待ち（最低 90 秒）を残す（監査 V14-M2）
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
        ok_, fmsg = focus_folder(root, limit=deadline - 260)  # 送信（最長約 200 秒）と受領の待ち（60 秒）を残す（査読 codex_merge20261223-9）
        if not ok_ and "が使用中" in fmsg and not os.environ.get("AROS_NO_OPEN"):  # 錠を直前に取られた：失効させず予約にする（票 16）
            r = _reserve(rp, prompt, root or os.getcwd(), fmsg, uncount=True)
            if r.get("status") in ("accepted", "reserved"): return tag, r
        if not ok_:  # 別テーマの窓に指示文を入れない（監査 V07-4）
            r = _expire(fmsg)
            if r.get("status") == "accepted": return tag, r
            raise Refuse(f"交代は未成立（{fmsg}）．交代票は失効させた．この会話で続け，次の区切りで再び rotate する")
        try: res = fmsg + "．" + (sidebar_send(prompt, root, tag, frm, until=deadline - 60) if CFG.get("rotate_sidebar", True) else open_uri("vscode://anthropic.claude-code/open?prompt=" + urllib.parse.quote(prompt)) + "．" + autosend(tag, folder=root))
        except Refuse as e:  # 送信の失敗で票を pending のまま残さない（12/15：R4814bb0d が残った）．入力欄に残った指示文を後で送れば takeover の late で受領できる
            _expire(str(e))
            raise
        try:  # 送信済みの印：以後の例外では票を失効させず，交代先の takeover を通す（監査 b62d6a6-中）
            with locked(rp):
                r = jload(rp)
                if r.get("status") == "pending": r["sent_t"] = time.time(); jsave(rp, r)
        except Exception: pass
    finally: gui_release()
    # 交代先の起動と読み込みに約 100 秒（12/15 実測）．全体（窓の切替・送信を含む）を予算 AROS_ROTATE_TOTAL（既定 340 秒）に収め，
    # 呼び出しの Bash の timeout 360000 より前に失効の処理まで終える（監査 V07-5）
    wait = float(os.environ.get("AROS_ROTATE_WAIT", "300"))
    end = min(time.time() + wait, max(deadline, min(time.time() + min(60.0, wait), deadline + 20))); wait = end - rec["t"]  # 締切まで受領を待つ（rotate の Bash の timeout は 600 秒．監査 V13-M1）
    hard = max(end, deadline)
    while time.time() < end or (time.time() < hard and _takeover_called(tag, frm, rec["t"])):  # 交代先が takeover を呼び始めていれば，全体の締切まで失効させない
        r = jload(rp)
        if r.get("status") == "accepted": return tag, r
        time.sleep(2)
    wait = max(wait, time.time() - rec["t"])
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


def _takeover_called(tag, frm, since):
    """交代先の会話が takeover を呼んだ記録（門が道具の実行の前に書く calls/<sid>.json）があるか．メモリの逼迫で takeover の起動に約 5 分かかり，
    受領の直前に票が失効した（12/19 03:17）"""
    for f in glob.glob(os.path.join(STATE_DIR, "calls", "*.json")):
        try:
            if os.path.getmtime(f) < since - 1: continue  # 更新時刻は粗い時計（time.time() より最大約 16 ミリ秒遅れる．12/24 実測で約半数を見落とした）：正確な判定は下の記録の時刻
            o = jload(f); w = _words(str(o.get("cmd") or ""))
            if str(o.get("sid")).lower() != str(frm or "").lower() and o.get("t", 0) >= since and any(w[i:i + 2] == ["takeover", tag] for i in range(len(w))): return True
        except Exception: pass
    return False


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


def _input_state():
    """見えている全ての窓の入力言語（HKL）と IME の開閉を記録する（12/20 ユーザー「また変換キーがおかしい」：
    この PC は日本語と中国語の入力を持ち，左 Alt+Shift で言語が替わる．交代の自動打鍵 Ctrl+Alt+Shift+F9〜F12 と AttachThreadInput の後に
    VS Code の全窓で IME が閉じていた）．自動打鍵の前後で記録し，変わった窓だけ元へ戻す"""
    out = {}
    if os.name != "nt": return out
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32; imm = ctypes.windll.imm32
        u.GetKeyboardLayout.restype = ctypes.c_void_p; imm.ImmGetDefaultIMEWnd.restype = wintypes.HWND; imm.ImmGetDefaultIMEWnd.argtypes = [wintypes.HWND]
        u.SendMessageTimeoutW.argtypes = [wintypes.HWND, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t, ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_size_t)]
        def ime_open(h):
            w = imm.ImmGetDefaultIMEWnd(h); r = ctypes.c_size_t(0)
            if not w or not u.SendMessageTimeoutW(w, 0x283, 5, 0, 2, 500, ctypes.byref(r)): return None  # WM_IME_CONTROL・IMC_GETOPENSTATUS．応答の無い窓で止まらない
            return int(r.value)
        u.GetForegroundWindow.restype = wintypes.HWND; fg = u.GetForegroundWindow()
        @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
        def cb(h, _):
            if u.IsWindowVisible(h) and u.GetWindowTextLengthW(h) > 0:
                b = ctypes.create_unicode_buffer(256); u.GetWindowTextW(h, b, 256)
                tid = u.GetWindowThreadProcessId(h, None)
                if tid and ("Visual Studio Code" in b.value or h == fg):  # 自動打鍵が届くのは VS Code の窓だけ．他のアプリの窓は触らない（監査 IME-中1）
                    out[int(h)] = (u.GetKeyboardLayout(tid) or 0, ime_open(h))
            return True
        u.EnumWindows(cb, 0)
    except Exception: pass
    out["t"] = time.time()
    return out


def _post_lang(h, hkl):
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32; u.PostMessageW.argtypes = [wintypes.HWND, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    u.PostMessageW(h, 0x50, 0, hkl)  # WM_INPUTLANGCHANGEREQUEST（非同期）


def _set_open(h, op):
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32; imm = ctypes.windll.imm32
    imm.ImmGetDefaultIMEWnd.restype = wintypes.HWND; imm.ImmGetDefaultIMEWnd.argtypes = [wintypes.HWND]
    u.SendMessageTimeoutW.argtypes = [wintypes.HWND, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t, ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_size_t)]
    w = imm.ImmGetDefaultIMEWnd(h); r = ctypes.c_size_t(0)
    if w: u.SendMessageTimeoutW(w, 0x283, 6, op, 2, 500, ctypes.byref(r))  # WM_IME_CONTROL・IMC_SETOPENSTATUS


def _restore_input(before, log=None):
    """_input_state の記録から変わった窓の入力言語と IME の開閉を戻す．戻した窓の数を返す．
    結果は毎回 1 行記録する（復元が一度も働かない状態に気づけるように．監査 IME2-低6）"""
    if not before or os.name != "nt": return 0
    n = 0; msg = None
    try:
        if _idle_s() < time.time() - before.get("t", time.time()):  # 送信の間に利用者が自分で打った：その切替を打ち消さない（監査 IME-中1）
            d = _input_state_diff(before, _input_state())
            msg = f"入力状態：利用者の入力が間にあったので戻さない（変わった窓 {len(d)} 個）"
            return 0
        now_ = _input_state(); changed = _input_state_diff(before, now_)
        if not changed:
            msg = "入力状態：変化なし"; return 0
        langs = [(h, hkl) for h, (hkl, op) in _wins(before) if h in changed and hkl and now_.get(h, (0, None))[0] and now_[h][0] != hkl]
        for h, hkl in langs: _post_lang(h, hkl)
        if langs:  # 言語の切替は非同期．反映を最大 3 秒見てから IME を戻す（切替が IME の既定の状態を上書きするため．監査 IME2-低5）
            e = time.time() + 3.0
            while time.time() < e:
                time.sleep(0.25); now_ = _input_state()
                if not any(now_.get(h, (0, None))[0] not in (0, hkl) for h, hkl in langs): break
        for attempt in range(2):
            for h, (hkl, op) in _wins(before):
                op2 = now_.get(h, (0, None))[1]
                if op is not None and op2 is not None and op2 != op: _set_open(h, op)
            now_ = _input_state(); left = _input_state_diff(before, now_)
            if not left: break
            time.sleep(0.5)
        n = len(changed)
        msg = f"入力状態：変わった窓 {n} 個（言語 {len(langs)} 個）を戻した（戻らない窓 {len(left)} 個）"
    except Exception as e:
        msg = f"入力状態：戻しの途中で例外 {type(e).__name__}：{e}"
    finally:
        if log and msg: log(msg)
    return n


def _wins(st):
    return [(h, v) for h, v in st.items() if h != "t"]


def _input_state_diff(a, b):
    """記録 a と b で言語か IME の開閉が違う窓の集合（両方で読めた値だけ比べる）"""
    out = set()
    for h, (hkl, op) in _wins(a):
        if h not in b: continue
        hkl2, op2 = b[h]
        if (hkl and hkl2 and hkl != hkl2) or (op is not None and op2 is not None and op != op2): out.add(h)
    return out


def sidebar_send(prompt, folder, tag, frm=None, until=None, since=None):
    """入力状態（言語・IME の開閉）を保ったまま _sidebar_send を行う（12/20）"""
    with _keep_input(): return _sidebar_send(prompt, folder, tag, frm, until, since)


import contextlib, threading
_KEEP = threading.local()


@contextlib.contextmanager
def _keep_input():
    """自動打鍵の前後の入力状態の保護．入れ子では最も外側だけが記録し戻す（内側で汚れた状態を基準にしない．監査 IME2-高1・中3）"""
    if getattr(_KEEP, "d", 0) or os.environ.get("AROS_NO_OPEN"):  # 試験（窓を開かない）では全窓の読み取り（窓ごと最大 0.5 秒）をしない
        yield; return
    _KEEP.d = 1; before = _input_state()
    try: yield
    finally:
        _KEEP.d = 0; _restore_input(before, _ime_log)


def _ime_log(m):
    try:
        with open(os.path.join(STATE_DIR, "account_watch.log"), "a", encoding="utf-8") as f: f.write(f"{datetime.datetime.now().isoformat(timespec='seconds')} {m}\n")
    except OSError: pass


def _sidebar_send(prompt, folder, tag, frm=None, until=None, since=None):
    """新しい会話を VS Code の右側のサイドバーで開き，指示文を貼り付けて送る（12/15 ユーザー「会話はサイドバー側で立ち上げて」．
    URI /open?prompt= は拡張の仕様で編集領域のタブに固定され，送信の Enter も届かず交代が不成立だった）．
    キー割り当て（%APPDATA%/Code/User/keybindings.json：ctrl+alt+shift+f9 サイドバー，f10 新しい会話，f11 入力欄）を前面の窓に送る．
    12/15 根本原因（交代 Re32ce9fd）：貼り付けの後，Enter の直前に利用者が別の窓へ移ったため中止し，指示文が入力欄に残り利用者が手で Enter を押した
    （ユーザー「常に自動的に全スレッドで」）．改め（独立監査 V12 の H1〜H3・M1〜M3 を反映）：
    利用者の入力（自分の合成入力を除く）が AROS_SEND_IDLE 秒止まるのを待ち，窓を前面にしてから「コピー→F9→F10→F11→貼付→F11→Enter」を待ちを挟まない一続きで打つ．
    途中で前面が変われば新しい会話を開き直す（最大 3 回）．Enter を打った後の打ち直しは，130 秒待っても記録が無い時の 1 回だけ（直前の Enter から 160 秒以内．until＝戻るべき時刻に間に合わない時は打たない）．成否は「このテーマのフォルダの，交代元でない，開始後に作られた会話の記録に，番号を含む利用者の行があるか」で確かめる．
    Enter を一度も打てなければ Refuse（呼び出し側が票を失効させる）．打った後に確認できないだけなら Refuse にせず戻り，受領の待ちに任せる（成功した交代を壊さない）"""
    # 既存の会話へ送る経路（into）は廃止した（12/22 再監査 R2-01：サイドバーに出ている会話を打鍵の前に確かめる手段が無く，承認待ちの別の会話へ「続き」が届いた）．
    # 再開は全て新しい会話への引継ぎ（交代票と受領で宛先を保証する）で行う
    if os.environ.get("AROS_NO_OPEN") or os.name != "nt": return "（試験のため開かない）"
    import ctypes
    u = ctypes.windll.user32; nm = os.path.basename(str(folder).rstrip("/\\")) if folder else ""
    t0 = time.time(); until = until or t0 + 345; end = min(t0 + float(os.environ.get("AROS_SEND_BUDGET", "150")), until - 30); ck = float(os.environ.get("AROS_SEND_CHECK", "130")); idle_need = float(os.environ.get("AROS_SEND_IDLE", "2"))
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
    pressed = 0; created = False; mis = 0; tnew = 3.0  # mis＝交代元へ入った回数，tnew＝新しい会話の表示を待つ秒
    class Late(Exception): pass
    def again():  # 打ち直しの途中（冒頭の確認から Enter まで約 7 秒）に，前の打鍵の記録が出来たら打たない（12/24 R7230f8c9：待ちの終わりの 3.5 秒後に出来た）
        if pressed:
            h, m = _new_transcript(folder, t0 - 5, frm, tag)
            if h or m: raise Late(h)
        if since and _new_transcript(folder, since - 5, frm, tag)[0]: raise Late(True)  # 送り直し：以前の打鍵（票の発行の後）の記録が今できた（監査 26-重大1）
    for attempt in range(4):
        if not ensure(): break
        # 前面化を待つ間に，前の打鍵の会話の記録が遅れてできた・別の票で交代が済んだ時は，余分な会話を開かない（12/18 AROS：同じ票の会話が 2 分 30 秒差で 2 つできた）
        hit, mk = _new_transcript(folder, t0 - 5, frm, tag) if pressed else (False, False)
        if hit: return f"サイドバーの新しい会話に貼り付けて送信した（{tag}．{attempt} 回目で確認）"
        if mk: created = True; break
        if _accepted_from(frm): raise Refuse("交代元は別の票で交代済み")
        set_clipboard(prompt)  # 貼り付けの直前にコピーする（監査 V12-M1）
        try:
            chord(0x78); time.sleep(2.0)   # F9：サイドバーを開く
            again(); chord(0x79); time.sleep(tnew)   # F10：新しい会話（claude-vscode.newConversation）．打ち直しも新しい会話を開き直す（監査 V12-M2）
            chord(0x7A); time.sleep(0.5)   # F11：入力欄
            again(); key(0x11, 0x56); time.sleep(0.8)   # Ctrl+V
            rec = _rec_of(frm); chord(0x7A); time.sleep(0.3); again(); key(0x0D); pressed += 1   # 入力欄に戻って Enter
        except Moved: continue
        except Late as e:
            if e.args[0] and not pressed: return f"既に届いていた（送らない．{tag}）"
            if e.args[0]: return f"サイドバーの新しい会話に貼り付けて送信した（{tag}．{attempt} 回目で確認）"
            created = True; break
        # 見つかれば直ちに抜ける．打ち直しは新しい会話を開くので，届いた送信を未達と誤ると会話が増える：20 秒の待ちで二重（12/24 R8058b3dc・R7271d60e），三重（同 R202b6e00）になった．
        # R202b6e00 は拡張ホストが約 2 分止まり，Enter から記録まで 95〜129 秒かかった（45 秒の待ちでも三重になる時刻だった）ので，130 秒待ってから 1 回だけ打ち直す．
        # 入力欄へ Enter だけを打ち直す方式は採らない：サイドバーに出ている会話を確かめられず，承認待ちの別の会話へ届く（12/22 R2-01）
        e0 = time.time(); w = max(min(ck if pressed == 1 else min(ck, 50.0), until - e0), 0.0)
        while time.time() < e0 + w:
            hit, mk = _new_transcript(folder, t0 - 5, frm, tag)
            if hit: return f"サイドバーの新しい会話に貼り付けて送信した（{tag}．{attempt + 1} 回目で確認）"
            created |= mk
            if not mk and _landed_in(rec, tag, prompt): mis += 1; break  # 交代元へ入った：新しい会話には届いていないので，確認の時間を待たずに打ち直す
            time.sleep(1.0)
        if pressed > 1: break
        if mis and not created: tnew = 12.0; end = min(time.time() + 60, until - 36); continue  # 新しい会話の表示を長く待つ．36 秒＝打鍵 16 秒＋確認 20 秒
        end = min(time.time() + 30, until - 27)  # 27 秒＝打鍵 7 秒＋届いたかの確認 20 秒．打ち直しの期限は直前の Enter から数える：開始から数えると，画面の待ちが 13 秒を超えただけで，届かなかった送信を打ち直さなかった（監査 audit20-2）
        if created: break  # 新しい会話の記録はできた：打ち直すと許可の画面などに Enter が入りうるので止める（監査 V12-M3）
    if pressed and not created and (pressed > 1 or w >= ck): return f"送信は未確認（Enter {pressed} 回，新しい会話の記録が一度もできない：{f'指示文が交代元の会話へ {mis} 回入った' if mis else '拡張ホストの停止の疑い'}．{tag}）"
    if mis and not created: return f"送信は未確認（Enter {pressed} 回，新しい会話の記録が一度もできない：指示文が交代元の会話へ {mis} 回入った．{tag}）"  # 打ち直す時間が無かった：監視の送り直しに任せる
    if pressed: return f"送信は未確認（Enter {pressed} 回．受領を待つ．{tag}）"
    raise Refuse(f"窓「{nm}」で一度も送信できない（{end - t0:.0f} 秒．前面に来ないか利用者の操作が続いた）")


_OWN_TICK = [0]


def _mark_own():
    try: _OWN_TICK[0] = ctypes_tick()
    except Exception: pass


def ctypes_tick():
    import ctypes
    return ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF


def _own_input(dw, own):
    """最後の入力の時刻 dw が自分の打鍵の印 own の近く（-100〜+200 ms）か．印は打鍵の後に付けるので，GetTickCount の刻み（約 16 ms）で
    dw が印より前に出る．符号なしの差では前に出た時に巨大な値へ巻き戻り，自分の打鍵を利用者の入力と誤る（監査 IME2-中2：実測 6 回中 1 回）"""
    if not own: return False
    d = ((dw - own + 0x80000000) & 0xFFFFFFFF) - 0x80000000
    return -100 <= d < 200


def _idle_s():
    """利用者の最後のキー・マウスの入力からの秒数（GetLastInputInfo）．自分の合成入力の直後の入力時刻は利用者のものとみなさない（監査 V12-H3）"""
    try:
        import ctypes
        class LII(ctypes.Structure): _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
        x = LII(); x.cbSize = ctypes.sizeof(LII)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(x)): return 1e9
        if _own_input(x.dwTime, _OWN_TICK[0]): return 1e9  # 最後の入力は自分の打鍵
        return ((ctypes_tick() - x.dwTime) & 0xFFFFFFFF) / 1000.0
    except Exception: return 1e9


def _proj_key(folder):
    """Claude Code の記録のフォルダ名（英数字以外を - にした作業フォルダ．大文字小文字は揺れるので小文字で比べる）"""
    return re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(str(folder))).lower()


def _rec_of(sid):
    """会話の記録のパスと今の大きさ（無ければ None, 0）"""
    q = next(iter(glob.glob(os.path.join(transcripts_root(), "*", str(sid) + ".jsonl"))), None) if sid else None
    try: return q, os.path.getsize(q) if q else 0
    except OSError: return None, 0


def _landed_in(rec, tag, prompt):
    """指示文が，rec（パス，打鍵の前の大きさ）の会話へ入ったか．重い時は「新しい会話」の表示が間に合わず，貼り付けと Enter が，表示中の交代元へ入る（12/26 R4a5370aa）．
    数えるのは，送った指示文と全文が同じ利用者の発言の行（作業中に届いた形を含む）だけ：番号への言及や道具の結果で数えると，遅れて届く送信に重ねて打ち，会話が二重になる（監査 35-重大2）"""
    q, n = rec; want = re.sub(r"\s+", "", prompt)
    if not q: return False
    try:
        with open(q, "rb") as f: f.seek(n); b = f.read()
    except OSError: return False
    for ln in b.decode("utf-8", "replace").splitlines():
        if tag not in ln: continue
        try: o = json.loads(ln)
        except ValueError: continue
        if want and want == re.sub(r"\s+", "", _own_words(_human_text(o) or "")): return True  # VS Code が自動で足す札（<ide_opened_file> など．実物の交代文 115 件のうち 20 件に付く）は除いて比べる（自己監査 38）．引用や追記のある発言は数えない（監査 36-重大2）．空白だけは，貼り付けで改行の形が変わるので無視する
    return False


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
                    if tag not in ln: continue
                    try: x = _human_text(json.loads(ln))
                    except ValueError: continue  # 書き込みの途中の行
                    if x is not None and tag in _own_words(x): hit = True; break  # 道具の結果に出た番号は送信の証拠でない（監査 35-重大3）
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


def focus_folder(root, limit=None):
    """_focus_folder を入力状態の保護で包む（前面化の F24 と AttachThreadInput で IME が閉じうる．監査 IME2-高1）"""
    with _keep_input(): return _focus_folder(root, limit)


def _focus_folder(root, limit=None):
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
        if _MG_HOLD and not had: gui_release(); return False, "VS Code の本体が繰り返し消えているので，窓を新しく開かない"
        try:  # 出力を受けない：code.cmd の孫（Code.exe）がパイプを継いでいると，時間切れの後の読み取りで戻らない（監査 V18-3）
            subprocess.run([exe, root], env=_child_env(), timeout=min(float(os.environ.get("AROS_CODE_TIMEOUT", "90")), max(10.0, limit - time.time() - 30) if limit else 1e9), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired: _CODE_TIMEOUT_AT[root] = time.time(); gui_release(); return False, "窓の切替が時間切れ（PC の負荷）"
        except Exception as e: gui_release(); return False, f"窓の切替に失敗（{e}）"
    if os.name != "nt": time.sleep(float(os.environ.get("AROS_FOCUS_WAIT", "8"))); return True, "テーマのフォルダの窓を開いた（前面の確認なし）"
    # 12/15：新しい窓は 8 秒では読み込みが終わらず URI が届かなかった．前面の題名にフォルダ名が出るまで待ち，新しい窓なら拡張の起動を待つ
    # 12/15 根本原因：`code` は VS Code の主プロセスに窓の前面化を頼むだけで，利用者が別の窓（別のアプリ，応答なしの窓の代理）を使っていると
    # Windows の前面のロックで拒否され，題名を待つだけの処理が 90 秒で失敗した（交代 5 回不成立）．5 秒で前面に来なければ Windows の API で直接前面にする
    end = time.time() + float(os.environ.get("AROS_FOCUS_TIMEOUT", "90")); end = min(end, max(limit - 25, time.time() + 5)) if limit else end; kick = time.time() + 5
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


def _find_window(name, prefix="", hung=False):
    """題名のフォルダ欄が name で，応答のある VS Code の窓（題名が prefix で始まるもの）．無ければ None．hung：応答の無い窓も含める（Codex 66-重大2）"""
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32; found = []
    P = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    u.EnumWindows.argtypes = [P, wintypes.LPARAM]; u.IsWindowVisible.argtypes = [wintypes.HWND]; u.IsHungAppWindow.argtypes = [wintypes.HWND]
    u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    def cb(h, _):
        if u.IsWindowVisible(h) and (hung or not u.IsHungAppWindow(h)):
            b = ctypes.create_unicode_buffer(512); u.GetWindowTextW(h, b, 512)
            if "Visual Studio Code" in b.value and b.value.startswith(prefix) and _title_has(b.value, name): found.append(h)
        return True
    u.EnumWindows(P(cb), 0)
    return found[0] if len(found) == 1 else None  # 同名のフォルダの窓が複数あれば，どれか決められないので前面化しない（監査 V10-M5）


def _force_fg(h):
    with _keep_input(): return _force_fg_raw(h)


def _force_fg_raw(h):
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
    u.keybd_event(0x87, 0, 0, 0); u.keybd_event(0x87, 0, 2, 0); _mark_own(); u.SetForegroundWindow(h)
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
    with _keep_input(): return _autosend(tag, wait, folder)


def _autosend(tag, wait=20, folder=None):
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
                u = ctypes.windll.user32; u.keybd_event(0x0D, 0, 0, 0); u.keybd_event(0x0D, 0, 2, 0); _mark_own()  # 自分の打鍵の印（監査 IME3-高1）
                return f"新しいタブ「{t[:40]}」で送信した"
            nm = os.path.basename(folder.rstrip("/\\")) if folder else ""
            h = _find_window(nm, "Claude Code") if nm else None  # URI で開いたタブの窓が裏にあれば前面にする（12/15：利用者が別の窓にいて送信できなかった）
            if h: _force_fg(h)
            time.sleep(0.5)
        return "新しいタブが前面に来ないため送信しない"
    finally: gui_release()


def _now_imported(root, cwd=None):
    """開始時に root の CLAUDE.md が NOW を読み込んだか：CLAUDE.md に @management/NOW.md があり，会話の作業フォルダが root かその下（監査 a395a8c-7）"""
    cm = os.path.join(root, "CLAUDE.md")
    try:
        with open(cm, encoding="utf-8") as f: has = "@management/NOW.md" in f.read()
    except (OSError, UnicodeDecodeError): return False  # 監査 1fc4955-低4：閉じ忘れ・符号の誤りで落とさない（読めなければ全文を示す側へ）
    if not has: return False
    cwd = os.path.normcase(os.path.abspath(cwd or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())); r = os.path.normcase(os.path.abspath(root))
    return cwd == r or cwd.startswith(r.rstrip("\\/") + os.sep)


def _keep_move_all(frms, to, root, put=True):
    """続行の印（keep-running）を交代元の全てから交代先へ移す．印を置く・外す命令が受領・交代の直後の拒否の主因だった（12/25 の計測）．返り値 (知らせる文, 移し残した交代元, 交代先に置けたか)．
    会話ごとの印の置き場は config の keep_dir（無ければテーマの .claude/keep-running の owner の行だけ）．失敗しても受領は止めない．
    先に全てのメモを読み，1 回で書き，確かめてから元を消す（監査 26-中7：1 件ずつ移すとメモを失った）．put=False はやり直し：交代先の印が無ければ，利用者が外したものとして作らない（監査 26-中8）"""
    d = os.environ.get("AROS_KEEP_DIR") or (None if os.environ.get("AROS_STATE_DIR") else CFG.get("keep_dir")); to = str(to or "").lower()
    frms = [f for f in dict.fromkeys(str(x or "").lower() for x in frms) if UUID_RE.match(f) and f != to]; bad, done, put_ok, lost = {}, False, True, []
    if not UUID_RE.match(to): return "", [], True
    if d and os.path.isdir(d):
        t = os.path.join(d, to); notes, have = [], []
        for f in frms:
            try:
                with open(os.path.join(d, f), encoding="utf-8", errors="replace") as h: x = "\n".join(l for l in h.read().splitlines() if not l.startswith(("owner:", "wait:", "waiting:"))).strip()  # 待ちの行は交代元だけのもの
            except FileNotFoundError: continue
            except OSError as e: bad[f] = type(e).__name__; continue
            have.append(f)
            if x and x not in notes: notes.append(x)
        try:
            cur = None
            if os.path.exists(t):
                with open(t, encoding="utf-8", errors="replace") as h: cur = h.read()
            if cur is None and not put: lost = notes
            else:
                new = "\n".join([x for x in [(cur or "").rstrip("\n")] if x] + [x for x in notes if x not in (cur or "")])
                if cur is None or new != cur.rstrip("\n"):
                    tmp = os.path.join(d, f".{to}.tmp")  # 会話 ID の名でない：書きかけを印と読まれない
                    with open(tmp, "w", encoding="utf-8") as h: h.write(new + "\n" if new else "")
                    os.replace(tmp, t)
                done = True
            for f in have:
                try: os.remove(os.path.join(d, f)); done = True
                except FileNotFoundError: pass
                except OSError as e: bad[f] = type(e).__name__
        except OSError as e: put_ok = False; bad.update({f: type(e).__name__ for f in have})
    p = os.path.join(root, ".claude", "keep-running") if root else ""
    if p and os.path.isfile(p) and frms:
        try:
            with locked(p):
                with open(p, encoding="utf-8", newline="") as h: s = h.read()
                n = re.sub(rf"(?mi)^(owner:\s*)(?:{'|'.join(frms)})\b", lambda m: m.group(1) + to, s)
                if n != s:
                    with open(p + ".tmp", "w", encoding="utf-8", newline="") as h: h.write(n)
                    os.replace(p + ".tmp", p); done = True
        except Exception as e: bad.update({f: type(e).__name__ for f in frms})
    out = []; hook = os.environ.get("AROS_KEEP_HOOK") or (None if os.environ.get("AROS_STATE_DIR") else os.path.join(os.path.expanduser("~"), ".claude", "hooks", "keep-running.js"))
    nod = not (d and os.path.isdir(d)) and bool(hook) and os.path.exists(hook)
    if nod: out.append("続行の印（keep-running）は" + ("，テーマの印（.claude/keep-running）だけをこの会話へ移した．会話ごとの印は" if done else "") + "移していない（置き場 keep_dir が config に無いか，フォルダが無い）：続ける作業があればこの会話で置く")  # 監査 30-1：移していないのに，置く命令は要らないと案内した．監査 31-4：テーマの印だけを移した時も同じ
    if not put_ok: out.append("続行の印（keep-running）を移せない：続ける作業があればこの会話で置く")
    elif done and not nod: out.append("続行の印（keep-running）はこの会話へ移した（置く命令は要らない．全ての作業が終わったら外す）")
    if bad: out.append("続行の印（keep-running）を移し残した：" + "，".join(f"{f[:8]}（{e}）" for f, e in bad.items()) + "．同じ takeover をもう一度実行すると残りだけをやり直す")
    if lost: out.append("外された続行の印の元のメモ：" + "／".join(lost))
    return "\n".join(out), list(bad), put_ok


def _keep_move(frm, to, root): return _keep_move_all([frm], to, root)[0]


def _chain_accept(r, rp, me, tag, redo):
    """交代元が受領前に止まった交代先なら，その元の票も受領済み（to=me，遅れ）にする．元の票の chain も辿り，三段以上の交代の全ての交代元を返す（監査 codex_t29re3-重大1，26-重大5）"""
    prev, seen, todo = [], {os.path.normcase(rp)}, list(r.get("chain") or [])
    while todo:
        cp = os.path.join(ROT_D, re.sub(r"[^A-Za-z0-9]", "", str(todo.pop(0))) + ".json")
        if os.path.normcase(cp) in seen or not os.path.exists(cp): continue
        seen.add(os.path.normcase(cp))
        with locked(cp):
            c0 = _jload_safe(cp); pf = str(c0.get("from") or "")
            if not (redo and pf and c0.get("status") == "accepted" and c0.get("chained_by") == tag and str(c0.get("to") or "").lower() == str(me).lower()):
                if c0.get("status") not in ("pending", "expired", "reserved") or not pf or pf.lower() in (str(me).lower(), str(r.get("from")).lower()) or _accepted_from(pf) or not _same_theme(c0.get("root"), r.get("root")): continue
                c0.update(status="accepted", to=me, accepted_t=time.time(), late=True, chained_by=tag); jsave(cp, c0)
        if pf not in prev: prev.append(pf)
        todo += list(c0.get("chain") or [])
    return prev


def takeover(tag):
    """交代先の会話が引継ぎを受領する：交代票を accepted にし，交代元の作業を門が止める．目的・現状・引継ぎの要点を表示する"""
    rp = os.path.join(ROT_D, re.sub(r"[^A-Za-z0-9]", "", tag) + ".json")
    if not os.path.exists(rp): raise Refuse(f"交代票 {tag} が無い")
    me = caller_session()
    with locked(os.path.join(ROT_D, "_issue")), locked(rp):  # 監査 codex_t29re3-重大2：同じ交代元の別の票の受領と，受領済みの照合から受領の保存までを排他する（錠の順は _issue→票．逆順で取る所は無い）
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
        redo = r.get("status") == "accepted" and r.get("fin") is False and bool(me) and str(me).lower() == str(r.get("to") or "").lower()  # 受領の保存の後に処理が落ちた票：受領者本人が残り（旧い会話の退き・票の所有者・NOW）をやり直す（チャットの査読 A16-C02）
        if r.get("status") == "accepted" and r.get("to") and not redo:  # 二重に送られた指示文（12/24 届け出 07e2c098）：残った会話が迷わず止まれるように受領者を示す
            raise Refuse(f"交代票 {tag} は会話 {str(r['to'])[:8]} が受領済み．" + ("この会話が受領者なので，そのまま作業を続ける" if me and str(me).lower() == str(r["to"]).lower() else "この会話は作業を始めずに閉じてよい" if me else "この会話の ID が受領者と同じならそのまま作業を続け，違えば作業を始めずに閉じてよい"))
        if r.get("status") != "pending" and not late and not redo: raise Refuse(f"交代票 {tag} は {r.get('status')}（受領できるのは pending か，失効の後に交代元が動いていないものだけ）")
        if not me and len(_CALLERS) > 1: raise Refuse(f"受領する会話を特定できない：同じ命令を {CALL_WINDOW} 秒の内に呼んだ会話が {len(_CALLERS)} つある（{'，'.join(sorted(str(s)[:8] for s in _CALLERS))}）．{CALL_WINDOW} 秒おいてやり直す")
        if not me: raise Refuse("受領する会話を特定できない（門 ~/.aros/env/ctx_guard.py がこの命令を記録していない：門が古い版で命令の形（空白を含む引用付きのパスなど）を認めないか，PreToolUse に無い）．本体の門と diff し，違えば本体で release-check，PreToolUse に無ければ `aros.py setup --apply-hooks` の後にやり直す")
        if me == r.get("from"): raise Refuse("交代元の会話は自分の交代票を受領できない．指示文が誤ってこの会話へ入った．新しい会話への送り直しは自動で行うので，この会話は何もせずに終える")
        if not redo: r.update(status="accepted", to=me, accepted_t=time.time(), late=late, fin=False); jsave(rp, r)
        prev = _chain_accept(r, rp, me, tag, redo)
    out = [f"受領：交代票 {tag}（交代元 {str(r.get('from'))[:8]} の道具は以後拒否される）"]
    if r.get("from"): out.append(spawn_archive(r["from"]))
    for pf in prev:
        out.append(f"受領前に止まった交代先 {str(r.get('from'))[:8]} の元の交代元 {pf[:8]} も退かせる"); out.append(spawn_archive(pf))
    root = r.get("root"); kp = (r.get("keep") if redo else None) or {"left": [r.get("from")] + prev, "put": False}  # 移した結果を票に残し，受領のやり直しでは残りだけを移す（監査 26-中6・中8）
    if kp["left"] or not kp["put"]:
        km, left, put_ok = _keep_move_all(kp["left"], me, root, put=not kp["put"]); kp = {"left": left, "put": put_ok, "t": now()}
        jupdate(rp, lambda o: o.__setitem__("keep", kp))
        if km: out.append(km)
    if root:
        def f(pj):
            L = pj.setdefault("rotations", [])
            if not (redo and any(isinstance(x, list) and len(x) > 3 and x[1] == tag and x[3] == str(me)[:8] for x in L)): L.append([now(), tag, str(r.get("from"))[:8], str(me)[:8], "成立"])
        jupdate(pj_path(root), f)
        c = db(root)
        if me:
            for f_ in [r.get("from")] + prev: c.execute("update task set owner=? where status='doing' and owner=?", (me, f_))
            ev(c, 0, "takeover", f"{tag} {r.get('from')}→{me}" + (f"（元の交代元 {','.join(p[:8] for p in prev)} も）" if prev else ""))
        write_now(c, root, fresh=True)  # 新しい会話の NOW に旧い会話向けの交代の節を載せない（監査 a395a8c-5）
        out += ["", "## 目的（governance/CHARTER.md の冒頭）", head(os.path.join(root, "governance", "CHARTER.md"), 1200), ""]
        cm = os.path.join(root, "CLAUDE.md"); nw = rtext(os.path.join(root, "management", "NOW.md"))
        if _now_imported(root):  # 開始時に読み込み済みの NOW を再掲しない（票 24：文脈の重複）．変わり得る要対処だけ示す
            k = nw.find("\n## 要対処")
            out.append("現在の状況・前回の引継ぎは開始時に CLAUDE.md が読み込んだ management/NOW.md のとおり（再掲しない）．確認を挟まず次の一手に着手する．" + ("\n\n## " + nw[k:].split("\n## ", 2)[1] if k >= 0 else ""))
        else: out.append(nw + "\n確認を挟まず次の一手に着手する．")
    if not kp["left"] and kp["put"]: jupdate(rp, lambda o: o.__setitem__("fin", True))  # ここまで済んだ印．移し残しがあれば，受領のやり直しを通す
    return "\n".join(out)


def _proc_ctime(pid):
    """処理 pid の作成の時刻（FILETIME）．権限で開けない処理も，処理の一覧（NtQuerySystemInformation）から読む．分からなければ None．
    門は site-packages を読まない形（python -I -S）で動くので psutil は使えない（監査 0.5.18 の再監査の中1）"""
    import ctypes
    try:
        f = ctypes.WinDLL("ntdll").NtQuerySystemInformation; size = 1 << 20; got = ctypes.c_ulong()
        if ctypes.sizeof(ctypes.c_void_p) != 8: return None  # 下の位置は 64 ビット版の配置
        for _ in range(6):
            buf = ctypes.create_string_buffer(size); rc = f(5, buf, ctypes.c_ulong(size), ctypes.byref(got)) & 0xFFFFFFFF
            if rc != 0xC0000004: break  # 0xC0000004＝置き場が小さい
            size = max(size * 2, got.value + 65536)
        if rc: return None
        p = 0
        while p + 88 <= size:
            if int.from_bytes(buf[p + 80:p + 88], "little") == pid: return int.from_bytes(buf[p + 32:p + 40], "little") or None
            n = int.from_bytes(buf[p:p + 4], "little")
            if not n: return None
            p += n
    except Exception: pass
    return None


def _reused(o, ct, f):
    """登録 o（ファイル f）の番号を，作成の時刻 ct（FILETIME）の別の処理が使い回しているか．壊れた登録は，登録の更新より 120 秒を超えて後に作られた処理なら使い回しとする"""
    if o.get("bad"):
        try: return ct > (os.path.getmtime(f) + 11644473600 + 120) * 10 ** 7
        except OSError: return False
    return str(o.get("procStart") or "").isdigit() and abs(int(o["procStart"]) - ct) > 2 * 10 ** 7


def _sess_live(sid, quiet=120):
    """会話 sid が動いているか．True：登録（~/.claude/sessions）の処理が生きているか，記録が quiet 秒以内に進んだ．False：どちらも無い．None：調べられない（動いているとみなす側に倒す）．
    PC の再起動で交代先が消えた後も受領済みの票だけを見て交代元を止め続け，テーマを進める会話が 0 本になった（12/29 届け出 6dbb1161）"""
    import ctypes
    s = str(sid or "").lower(); home = os.path.expanduser("~"); d = os.environ.get("AROS_SESS_DIR") or os.path.join(home, ".claude", "sessions")
    try: names = os.listdir(d)
    except OSError: return None
    for n in names:
        if not n.endswith(".json"): continue
        try: o = jload(os.path.join(d, n))
        except FileNotFoundError: continue
        except (ValueError, OSError): o = {"sessionId": s, "pid": n[:-5], "bad": 1}  # 空・書き換えの途中・読めない（票 56）：名前の番号の処理が無いか，登録より後に作られていれば飛ばし，他は判定しない（PC の停止で空の登録が残る）
        if not isinstance(o, dict) or str(o.get("sessionId") or "").lower() != s: continue
        try: pid = int(o.get("pid") or 0)
        except (TypeError, ValueError): return None
        if os.name != "nt":
            try: os.kill(pid, 0); return True
            except ProcessLookupError: continue
            except OSError: return True
        k = ctypes.WinDLL("kernel32", use_last_error=True); k.OpenProcess.restype = ctypes.c_void_p
        h = k.OpenProcess(0x1000, False, pid)
        if not h:
            if ctypes.get_last_error() == 87: continue  # その番号の処理は無い
            ct = _proc_ctime(pid)  # 権限で開けない処理：再起動の後に別の処理が番号を使うと，消えた会話が動いて見えた（監査 0.5.18 の中1）
            if ct and _reused(o, ct, os.path.join(d, n)): continue
            return None if o.get("bad") else True
        try:
            code = ctypes.c_ulong(); t = [ctypes.c_ulonglong() for _ in range(4)]; H = ctypes.c_void_p(h)
            if k.GetExitCodeProcess(H, ctypes.byref(code)) and code.value != 259: continue
            if k.GetProcessTimes(H, *(ctypes.byref(x) for x in t)) and _reused(o, t[0].value, os.path.join(d, n)): continue
            return None if o.get("bad") else True
        finally: k.CloseHandle(ctypes.c_void_p(h))
    root = os.environ.get("AROS_TRANSCRIPTS") or os.path.join(home, ".claude", "projects")
    for p in glob.glob(os.path.join(glob.escape(root), "*", glob.escape(s) + ".jsonl")):
        try:
            if time.time() - os.path.getmtime(p) < quiet: return True
        except OSError: return None
    return False


def reclaim(tag):
    """交代元が担当を取り戻す：交代先の処理が動いていない時だけ，票を reclaimed にし，交代先から自分への受領済みの票を作る（交代先が後で開かれても二重に作業しない）．12/29 届け出 6dbb1161
    どの時点で止まっても，同じ命令のやり直しで続きから終える：逆向きの票が在れば使い回し，元の票は全ての移しが済んだ最後に reclaimed にする．それまで門は交代元を止めて reclaim を案内し続ける（監査 0.5.18 の中2・低3，再監査の低3）"""
    rp = os.path.join(ROT_D, re.sub(r"[^A-Za-z0-9]", "", tag) + ".json")
    if not os.path.exists(rp): raise Refuse(f"交代票 {tag} が無い")
    me = str(caller_session() or "").lower()
    if not me: raise Refuse("呼び出し元の会話を特定できない（門の記録が無い）")
    with locked(os.path.join(ROT_D, "_issue")), locked(rp):
        r = jload(rp); to = str(r.get("to") or "").lower()
        if r.get("status") != "accepted" or str(r.get("from") or "").lower() != me: raise Refuse(f"交代票 {tag} は，この会話を交代元とする受領済みの票ではない")
        if not to: raise Refuse(f"交代票 {tag} に交代先の記録が無い")
        al = [o for _, o in _rot_all() if o.get("status") == "accepted"]; acc = [o for o in al if str(o.get("from") or "").lower() == to]
        un = {o["reclaim_of"] for o in al if o.get("reclaim_of")}  # 取り戻しの途中の票は，交代済みの証拠に使わない
        if [o for o in al if str(o.get("from") or "").lower() == me and o.get("tag") != tag and o.get("tag") not in un]: raise Refuse("この会話は別の交代票で既に交代している．担当はその先の会話")
        half = next((o for o in acc if o.get("reclaim_of") == tag and str(o.get("to") or "").lower() == me), None)  # 前の取り戻しが 2 枚の票を書く間に止まった：逆向きの票を使い回して続きから行う（両方の会話が互いに止まるのを防ぐ）
        if [o for o in acc if o is not half]: raise Refuse(f"交代先 {to[:8]} は更に別の会話へ交代している．担当はその先の会話")
        if _pending_from(me): raise Refuse("この会話の続きを新しい会話へ引き継いでいる途中（監視が送った）．二重にしないため，この会話は何もせずに終える")
        if _pending_from(to): raise Refuse(f"交代先 {to[:8]} の続きを新しい会話へ引き継いでいる途中．二重にしないため，この会話は何もせずに終える")
        lv = False if half else _sess_live(to)  # 逆向きの票が在れば交代先は既に道具を使えない：動いていても続きを行う（両方が止まったままになるのを防ぐ）
        if lv is not False: raise Refuse(f"交代先 {to[:8]} は" + ("動いている" if lv else "動いているかを調べられない") + "．担当は移さない")
        nt = half["tag"] if half else "C" + os.urandom(4).hex(); t = time.time()
        while not half and os.path.exists(os.path.join(ROT_D, nt + ".json")): nt = "C" + os.urandom(4).hex()
        if not half: jsave(os.path.join(ROT_D, nt + ".json"), {"tag": nt, "from": to, "to": me, "root": r.get("root"), "t": t, "status": "accepted", "accepted_t": t, "aros": r.get("aros"), "reclaim_of": tag, "fin": True})
    out = [f"取り戻した：交代票 {tag}（以後 {to[:8]} の道具は拒否される）．この会話で作業を続ける"]
    def retry(f):  # ウイルス検査などの一時の失敗はその場でやり直す．続く失敗は知らせて先へ進む：ここで止まると，門が両方の会話を止めたままになり，壊れたファイルも直せない（監査 0.5.18 v3 の中1）
        for i in range(3):
            try: return f(), None
            except Exception as e: er = f"{type(e).__name__}: {e}"[:200]
            if "locked" in er: break  # DB の錠は 1 回で 30 秒待っている：重ねると命令の時間切れ（120 秒）で最後まで進めない
            if i < 2: time.sleep(0.5)
        return None, er
    km = None
    def keep():
        nonlocal km
        km, left, put_ok = _keep_move_all([to], me, r.get("root"))
        if left or not put_ok: raise OSError("移し残しがある")
    if retry(keep)[1]: km = f"続行の印（keep-running）を移し切れない：続ける作業があれば，この会話の印が在るかを確かめ，無ければ置く．テーマの .claude/keep-running の owner が {to} のままなら，この会話 {me} に書き換える"
    if km: out.append(km)
    for af in glob.glob(os.path.join(transcripts_root(), "*", me, "archived.json")):  # 一覧に戻す
        try: os.remove(af)
        except OSError as e: out.append(f"一覧へ戻せなかった：{e}")
    root = r.get("root")
    if root and os.path.exists(pj_path(root)):
        def own(): c = db(root); c.execute("update task set owner=? where status='doing' and owner=?", (me, to)); ev(c, 0, "reclaim", f"{tag} {to}→{me}")
        er = retry(own)[1]
        if er: out.append(f"作業票の所有者を移せない（{er}）：原因を直す．doing の票の所有者は {to[:8]} のままなので，完了は done <票> --force \"<理由>\" で行う（--force は成果物の変化の検査も省くので，判定の間は成果物を書き換えない）")
        er = retry(lambda: write_now(db(root), root, fresh=True))[1]
        if er: out.append(f"management/NOW.md を更新できない（{er}）：原因を直してから handoff を書く")
    x, er = retry(lambda: spawn_archive(to)); out.append(x or f"交代先 {to[:8]} をアーカイブできない（{er}）")
    with locked(rp): r = jload(rp); r.update(status="reclaimed", reclaimed_t=time.time(), why=f"交代先 {to[:8]} の処理が動いていないので交代元が取り戻した（{nt}）"); jsave(rp, r)  # 最後に書く
    return "\n".join(out)


UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def _pending_from(sid, ttl=None):
    """sid からの交代票が受領待ちか．待ちの間に送り直すと交代先の会話が二重にできる．期限は発行（_rot_issue）と同じ：発行した処理が窓の開き直しで消えると票が pending のまま残り，
    1800 秒の間，再開を妨げた（12/24 EMS Rb17e3f57）．期限の後に遅れて届いた交代先は，交代元が別の票で交代済みなら takeover が拒む"""
    return sid in _pending_all(ttl)


def _pending_all(ttl=None):
    """受領待ちの交代票の交代元の集合．多くの会話を調べる時は 1 回だけ作って使い回す（12/24：会話ごとに 921 枚の票を開き直し，孤立の走査 1 回に 150 秒と Defender の負荷を生んだ）"""
    ttl = _rot_lim() if ttl is None else ttl; out = set()
    for q, o in _rot_all():
        try:
            if o.get("status") == "pending" and time.time() - o.get("t", 0) < ttl: out.add(str(o.get("from")).lower())
        except Exception: pass
    return out


def _accepted_from(sid):
    s = str(sid or "").lower()
    if not s: return False
    for q, o in _rot_all():
        if str(o.get("from") or "").lower() == s and o.get("status") == "accepted" and o.get("tag") not in _rot_undone(): return True
    return False


_TAKE_RE = re.compile(r"aros\.py\"?\s+takeover\s+([A-Za-z0-9]{4,16})")


def _chain_of(t):
    """会話 t が受領前に止まった交代先なら，その元の票（未受領）の名前を返す（監査 codex_t29re3-重大1）．
    記録の最初の人の発言（交代の指示文）から takeover の票を読み，その票が未受領で交代元が別の票で交代していなければ返す"""
    try:
        with open(t["jsonl"], encoding="utf-8", errors="replace") as f:
            for i, ln in enumerate(f):
                if i > 400: break
                if '"user"' not in ln: continue
                try: o = json.loads(ln)
                except ValueError: continue
                if not isinstance(o, dict) or o.get("type") != "user" or o.get("isSidechain") or _machine_user(o): continue
                c = (o.get("message") or {}).get("content")
                s = c if isinstance(c, str) else " ".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text") if isinstance(c, list) else ""
                m = _TAKE_RE.search(s)
                if not m: return None  # 最初の人の発言が交代の指示でなければ交代先ではない
                o2 = _jload_safe(os.path.join(ROT_D, m.group(1) + ".json")); pf = str(o2.get("from") or "")
                if o2.get("status") in ("pending", "expired", "reserved") and pf and pf.lower() != str(t.get("sid")).lower() and not _accepted_from(pf): return m.group(1)
                return None
    except (OSError, KeyError, TypeError): pass
    return None


def _accepted_live(sid, root):
    """sid の受領済みの票のうち，受領先 to の記録が実在し同じテーマ（root）の会話のものがあるか（監査 codex_t29re3-重大3）．
    受領先の記録が無い・別テーマの票は偽の受領として expired にする（why に理由）．偽の票を信じて孤立したテーマを再開しない誤りを防ぐ"""
    s = str(sid or "").lower(); ok = False
    if not s: return False
    for q, o in _rot_all():
        if str(o.get("from") or "").lower() != s or o.get("status") != "accepted" or o.get("tag") in _rot_undone(): continue
        to = str(o.get("to") or "").lower()
        hs = glob.glob(os.path.join(glob.escape(transcripts_root()), "*", glob.escape(to) + ".jsonl")) if UUID_RE.match(to) else []
        cw = next((c for c in map(_jsonl_cwd, hs) if c), None)
        rt = root_of(cw) if cw else None
        if hs and (not root or cw is None or (rt and _same_theme(rt, root))): ok = True; continue  # 記録の cwd を読めない時は真の受領を壊さない側に倒す
        with locked(q):
            o = _jload_safe(q)
            if o.get("status") == "accepted": o.update(status="expired", expired_t=time.time(), fake_to=o.get("to"), why="受領先の記録が無い" if not hs else f"受領先の記録が別のテーマ（{cw}）"); jsave(q, o)
    return ok


def _rot_undone():
    """取り戻しの途中の票：逆向きの受領済みの票が既に在り，まだ reclaimed になっていない元の票の名前．交代元が退いた証拠に使わない．
    途中で PC が止まると，交代元と交代先の両方が退いたとみなされ，常駐の監視が誰も再開しなかった（監査 0.5.18 v3 の中2）"""
    return {o["reclaim_of"] for _, o in _rot_all() if o.get("status") == "accepted" and o.get("reclaim_of")}


def _rot_retired():
    """担当でなくなった会話の集合：受領済みの票の交代元と，二重の交代の後発の受領者（同じ交代元の票のうち 2 番目以降に受領した側）．
    12/16 磁気：身を引いた後発の会話がフォルダの最新だったため，常駐の監視が利用制限の解除の「続き」をそちらへ送った"""
    acc = {}; un = _rot_undone()
    for q, o in _rot_all():
        if o.get("status") == "accepted" and o.get("from") and o.get("tag") not in un: acc.setdefault(str(o["from"]).lower(), []).append(o)
    out = set(acc)
    for os_ in acc.values():
        os_.sort(key=lambda o: o.get("accepted_t", 0))
        out |= {str(o.get("to") or "").lower() for o in os_[1:]}
    out.discard("")
    return out


def archive_session(sid, idle=_first_num(60.0, 0, AROS_ARCHIVE_IDLE=os.environ.get("AROS_ARCHIVE_IDLE")), timeout=3600.0):  # 12/15：180 秒では利用者が先に手でアーカイブした．静止後の書き込みは書き直すので 60 秒で足りる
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


def _proc_created(pid):
    """(処理名の小文字, 作成時刻の UNIX 秒)．取れなければ None"""
    try:
        import psutil
        p = psutil.Process(int(pid)); return p.name().lower(), p.create_time()
    except Exception: return None


def _kill_exact(pid, created, wait_s=10):
    """作成時刻が created（UNIX 秒）の処理だけを終了する．Windows では照合から終了まで同じハンドルを持つので，間に PID が再利用されても別の処理を終了しない（査読 codex_merge20261223-2）"""
    if os.name != "nt":
        import psutil
        p = psutil.Process(pid)
        if abs(p.create_time() - created) > 2: raise RuntimeError("PID が別の処理に再利用された")
        p.terminate(); p.wait(wait_s); return
    import ctypes
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True); k.OpenProcess.restype = ctypes.c_void_p; k.OpenProcess.argtypes = (w.DWORD, w.BOOL, w.DWORD)
    k.GetProcessTimes.argtypes = (ctypes.c_void_p,) + (ctypes.POINTER(w.FILETIME),) * 4; k.TerminateProcess.argtypes = (ctypes.c_void_p, w.UINT)
    k.WaitForSingleObject.argtypes = (ctypes.c_void_p, w.DWORD); k.CloseHandle.argtypes = (ctypes.c_void_p,)
    h = k.OpenProcess(0x100000 | 0x1000 | 0x0001, False, int(pid))  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION | TERMINATE
    if not h: raise ctypes.WinError(ctypes.get_last_error())
    try:
        f = [w.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(h, *map(ctypes.byref, f)): raise ctypes.WinError(ctypes.get_last_error())
        if abs(((f[0].dwHighDateTime << 32) + f[0].dwLowDateTime) / 1e7 - 11644473600 - created) > 2: raise RuntimeError("PID が別の処理に再利用された")
        if not k.TerminateProcess(h, 1): raise ctypes.WinError(ctypes.get_last_error())
        if k.WaitForSingleObject(h, int(wait_s * 1000)) != 0: raise TimeoutError("終了を確認できない")
    finally: k.CloseHandle(h)


def _ppid_map():
    """PID → 親の PID．Windows の psutil は ppid を 1 本読むたびに全処理を走査し直す（12/23：1088 本で推定 37 秒，一括なら 0.03 秒）ので，psutil の一括の表を使う"""
    import psutil
    f = getattr(psutil, "_ppid_map", None)  # children() が内部で使う表．無い版では 1 本ずつ読む
    if f is not None:
        try: return dict(f())
        except Exception: pass
    return {p.info["pid"]: p.info["ppid"] for p in psutil.process_iter(["pid", "ppid"])}


def _kids_map():
    """親の PID → 子の PID の一覧．全処理の走査は 1 回で済ませる（会話ごとに children() を呼ぶと 1 本で数秒から数十秒かかる）"""
    m = {}
    for c, p in _ppid_map().items(): m.setdefault(p, []).append(c)
    return m


_MCP_GEN = {"python", "python3", "pythonw", "py", "pyw", "dotnet", "java", "javaw", "deno", "bun", "bunx", "perl", "ruby", "wscript", "cscript", "rundll32", "node", "npx", "uv", "uvx", "cmd", "powershell", "pwsh", "bash", "sh", "docker"}


def _mcp_marks_live():
    """(目印, 覚えてよい目印)．設定（~/.claude.json）と，入っているプラグイン（.mcp.json）にある MCP の接続の起動の命令を見分ける語（汎用の実行役 python・cmd などは除く）．
    12/28：同期されたプラグインの server-pdf を作業と数え，退いた会話を 1 本も終了できず，処理が 900 本を超えた"""
    d = _jload_safe(os.environ.get("AROS_CLAUDE_JSON") or os.path.expanduser("~/.claude.json")); out, keep = set(), set()
    pl = os.environ.get("AROS_PLUGINS_D") or os.path.expanduser("~/.claude/plugins"); ps = []
    for f in glob.glob(os.path.join(pl, "synced", "*", "*", ".mcp.json")) + glob.glob(os.path.join(pl, "cache", "*", "*", "*", ".mcp.json")):  # 公開の目録（marketplaces）と捨てた物（.trash）は読まない
        x = _jload_safe(f); x = x if isinstance(x, dict) else {}; x = x.get("mcpServers", x); ps.append(x if isinstance(x, dict) else {})
    for m in [d.get("mcpServers")] + [p.get("mcpServers") for p in (d.get("projects") or {}).values() if isinstance(p, dict)] + ps:
        for v in (m.values() if isinstance(m, dict) else ()):
            if not isinstance(v, dict): continue
            ar = v.get("args"); ar = [str(a or "").replace("\\", "/").lower() for a in ar] if isinstance(ar, list) else []
            c = re.sub(r"\.(exe|cmd|bat)$", "", str(v.get("command") or "").replace("\\", "/").lower().rsplit("/", 1)[-1])
            out |= {a for a in [c] + ar if len(a) >= 6 and not a.startswith("-") and a not in _MCP_GEN}
            keep |= _mcp_keep(c, ar)
    return out, keep


def _mcp_keep(c, ar):
    """ファイルに覚えてよい目印：実行ファイルの名，スクリプトの絶対パス，npx・uvx のパッケージ名，python -m の部品名（「-m 名」の形のまま）だけ．引数には鍵・接続先・作業のフォルダも書かれるので，
    他は覚えない（平文で残る．広い語は実の作業を接続と取り違える．票 66 の監査-重大1・中2）"""
    out = {c} | {a for i, a in enumerate(ar) if re.fullmatch(r"([a-z]:)?/[^=?*\"<>|:]+\.(py|js|mjs|cjs|exe)", a) and not (i and ar[i - 1].startswith("--"))}
    if re.fullmatch(r"(python[\d.]*w?|py)", c) and "-m" in ar[:-1]:
        i = ar.index("-m"); s = next((j for j, a in enumerate(ar) if re.search(r"\.pyw?$", a)), i)  # スクリプトの後の -m は，そのスクリプトへの引数
        if i <= s and re.fullmatch(r"[a-z_]\w*(\.\w+)*", ar[i + 1]): out.add("-m " + ar[i + 1])
    fr = next((i for i, a in enumerate(ar[:-1]) if a == "--from"), None) if c in ("uvx", "uv") else None
    if fr is not None and re.fullmatch(r"[a-z0-9][a-z0-9._-]*(\[[a-z0-9,._-]+\])?((==|@)[a-z0-9._-]+)?", ar[fr + 1]): out.add("--from " + ar[fr + 1])  # git+https://… は鍵を含み得るので覚えない
    elif c in ("npx", "uvx"):
        a = next((a for a in ar if a not in ("-y", "--yes", "-q", "--quiet")), "")  # 値を取る指定が先にあれば，次の語は鍵かもしれないので覚えない
        if re.fullmatch(r"(@[a-z0-9._-]+/)?[a-z0-9][a-z0-9._-]*(@[a-z0-9._-]+)?", a): out.add(a)
    gen = lambda a: re.fullmatch(r"python[\d.]+w?", b := re.sub(r"\.exe$", "", a.rsplit("/", 1)[-1])) or b in _MCP_GEN  # 実行役は絶対パスでも覚えない：登録を外した後に，同じ実行役で動く作業を接続と取り違える（監査 3-低6）
    return {a for a in out if len(a) >= 6 and not gen(a)}


MCP_MARK_DAYS = 14  # 登録を外した接続の目印を覚えておく日数（設計値：外す前に始まった会話が残り得る期間より長い）


def _mcp_marks():
    """今の登録の目印と，最近まで登録されていた接続の目印．登録を外しても，外す前に始まった会話の接続は動き続ける
    （2027-01-01：colab-mcp と pc2 の登録を外すと，動作中の接続を作業と数え，退いた会話の自動終了が止まった）．
    覚えは STATE_DIR/mcp_marks.json の {目印: 最後に登録を見た時刻}．読み書きに失敗しても今の登録の目印は返す．誤って覚えた目印は，このファイルの該当の行を消せば効かなくなる"""
    live, keep = _mcp_marks_live(); f = os.path.join(STATE_DIR, "mcp_marks.json"); t = time.time()
    def old():
        o = _jload_safe(f); o = o if isinstance(o, dict) else {}
        return {k: min(v, t) for k, v in o.items() if len(k) >= 6 and type(v) in (int, float) and v >= t - MCP_MARK_DAYS * 86400}  # 時計が戻った時の未来の時刻は，今とみなす
    o = old()
    if any(t - o.get(m, 0) > 3600 for m in keep):  # 新しい目印か，1 時間以上前の時刻がある時だけ書く
        try:
            os.makedirs(STATE_DIR, exist_ok=True)
            with locked(f, wait=1): o = {**o, **old(), **dict.fromkeys(keep, t)}; jsave(f, o)  # 終了の直前の照合の途中で長く待たない．書けなければ次の回に書く
        except Exception as e: print(f"{now()} MCP の目印を覚えられない：{type(e).__name__}: {e}", file=sys.stderr)
    return live | set(o)


def _is_work(p, marks):
    """会話の直下の子が，接続（MCP・端末の部品）でなく作業か．見分けられないものは作業とみなす"""
    try:
        if p.name().lower() == "conhost.exe": return False
        cl = " ".join(p.cmdline()).replace("\\", "/").replace("^", "").replace('"', "").lower()
    except Exception: return True
    if any(x in cl for x in ("shell-snapshots", "bash_versinfo", "chcp.com 65001")): return True  # 道具（Bash・PowerShell）の命令
    return not any(m in cl for m in marks)


def _is_search(p):
    """会話の処理が自分で起動する検索の常駐（rg --ant-search-server）か．作業でない（監査 merge20261223-D2）"""
    try: return "--ant-search-server" in p.cmdline()
    except Exception: return False


PS_PARSERS = {"767368c4a05c4d173ba6c44e59ca40c3302efe44b84ec4bd6bd34e02eaab3ef2"}  # 全文を読んで，構文を調べて結果を返すだけと確かめた補助（12/26 の Claude Code．動いていた 19 本が全て同じ）．Claude Code の更新で変われば記録に指紋が出るので，全文を読んでから足す
_PS_SEEN = set()


def _is_ps_parser(p):
    """Claude Code が PowerShell の命令の構文を調べるために残す補助（標準入力を読み Language.Parser で解析するだけの pwsh）か．作業でない．
    12/26：これを背景の作業と数え，退いた会話が 498 分・212 分残った．全文の指紋が既知のものだけを補助とし，復号できない・形が違うものは作業とみなす（監査 35-重大1：2 つの語を含むだけで補助とし，後ろに実の作業が続く形を見逃した）"""
    try:
        import base64
        if p.name().lower() not in ("pwsh.exe", "powershell.exe", "pwsh", "powershell"): return False
        a = p.cmdline(); j = len(a) - 2
        if j < 1 or a[j].lower() != "-encodedcommand" or not {"-noprofile"} <= {x.lower() for x in a[1:j]} <= {"-noprofile", "-noninteractive", "-nologo"}: return False  # -File のスクリプトへの引数を，実行する命令と取り違えない（監査 36-重大4）．利用者の設定（プロファイル）を読む形は，全文が同じでも動作が変わり得る（監査 37-低）
        s = base64.b64decode(a[j + 1], validate=True).decode("utf-16-le")
        h = hashlib.sha256(s.encode("utf-8")).hexdigest()
        if h in PS_PARSERS: return True
        if h not in _PS_SEEN and "[Console]::In.ReadToEnd()" in s and "[System.Management.Automation.Language.Parser]::ParseInput(" in s:
            _PS_SEEN.add(h); _RES_LOG.append(f"退いた会話の処理：構文解析の補助に似た未知の pwsh（指紋 {h}）を作業と数えた．補助と確かめたら PS_PARSERS に足す")
        return False
    except Exception: return False


def _late_children(pid, t0, grace=300.0, kids=None):
    """今も動く背景の作業の数：会話の開始から grace 秒より後に生まれた子孫と，それより前に生まれた，MCP の接続でない直下の子
    （開始の直後に投入した長い計算も守る．査読 codex_merge20261223-3）．調べられなければ None"""
    try:
        import psutil
        kids = _kids_map() if kids is None else kids; q, seen, n = [(int(pid), t0)], {int(pid)}, 0; marks = None; aux = set()
        while q:
            p, tp = q.pop()
            for c in kids.get(p, []):
                if c in seen: continue
                seen.add(c)
                try: pc = psutil.Process(c); tc = pc.create_time()
                except psutil.NoSuchProcess: continue
                if tc < tp - 1: continue  # 親より先に生まれた＝PID の再利用で，子ではない
                if p == int(pid) and _is_search(pc): pass
                elif p == int(pid) and _is_ps_parser(pc): aux.add(c)
                elif p in aux and pc.name().lower() == "conhost.exe": pass  # 補助の端末の部品．それ以外の子は作業と数える
                elif tc > t0 + grace: n += 1
                elif p == int(pid):
                    marks = _mcp_marks() if marks is None else marks; n += _is_work(pc, marks)
                q.append((c, tc))
        return n
    except Exception: return None


RES_CHURN = 4  # 走査（約 60 秒ごと）で見えた後に終わった子がこの数に達した木は，走査の間に終わる子の CPU 時間が数えられないので重いとみなす（監査 merge20261223-B1．設計値：4 並列のビルドは次の走査で達し，受領の命令（子 1〜2 本）は達しない）


def _retire_check(f, retired, idle_s, tnow, kids=None):
    """処理の登録 ~/.claude/sessions/<pid>.json の 1 件が「終了してよい退いた会話」か．(可否, 理由, 情報)"""
    try: o = jload(f); pid = int(o["pid"]); sid = str(o["sessionId"]).lower(); ps = int(o["procStart"]) / 1e7 - 11644473600  # FILETIME → UNIX 秒
    except Exception: return False, "登録が読めない", {}
    i = {"pid": pid, "sid": sid, "name": str(o.get("name") or ""), "created": ps}
    if sid not in retired: return False, "交代済みでない", i
    if o.get("status") != "idle": return False, f"状態が idle でない（{o.get('status')}）", i
    js = glob.glob(os.path.join(transcripts_root(), "*", sid + ".jsonl"))
    if len(js) != 1: return False, f"記録が {len(js)} 件", i
    if not _hidden(js[0], sid, unknown=False, notices=True): return False, "一覧から隠していない（隠した後に使われた会話を含む）", i
    if tnow - max(os.path.getmtime(js[0]), _sub_mtime(js[0], sid)) < idle_s: return False, "最近の書き込みがある（内部エージェントの記録を含む）", i
    c = _proc_created(pid)
    if not c: return False, "処理が無い", i
    if c[0] not in ("claude.exe", "claude") or abs(c[1] - ps) > 2: return False, "PID が別の処理に再利用された", i
    n = _late_children(pid, c[1], kids=kids)
    if n is None or n: return False, f"背景の作業が動いている（{n}）", i
    return True, "", i


def retire_procs(kill=False, idle_s=3600.0):
    """交代済み・隠し済みで 1 時間以上動きの無い会話の処理を一覧にする．kill は設定 retire_procs: true（利用者の承認の記録）がある時だけ効く．
    アーカイブは一覧から隠すだけで処理は残り，メモリを使い続ける（12/19：退いた会話が 30 本以上残り，余裕が 0.5 GB）．終了の直前に 1 件ずつ全条件を照合し直す"""
    if kill and CFG.get("retire_procs") is not True: return ["終了しない：設定 retire_procs が true でない（利用者の承認が要る）"]
    sd = os.environ.get("AROS_SESSIONS_D") or os.path.expanduser("~/.claude/sessions"); ret = _rot_retired(); out = []
    try: kids = _kids_map()
    except Exception: return ["調べられない：処理の一覧が取れない（psutil）"]
    _mcp_marks()  # 終了の候補が無い回も，今の登録の目印を覚える（次の回までに登録が外れても見分けられる）
    for f in sorted(glob.glob(os.path.join(sd, "*.json"))):
        ok, why, i = _retire_check(f, ret, idle_s, time.time(), kids)
        if not ok: continue
        tag = f"{i['sid'][:8]}（PID {i['pid']}，{i['name'][:30]}）"
        if not kill: out.append("対象：" + tag); continue
        ok, why, j = _retire_check(f, _rot_retired(), idle_s, time.time())  # 直前の照合
        if not ok or j != i: out.append(f"見送り：{tag} {why}"); continue
        try:
            _kill_exact(i["pid"], i["created"]); out.append("終了：" + tag)
        except Exception as e: out.append(f"終了できない：{tag} {type(e).__name__}")
    return out


def spawn_archive(sid):
    """受領の時点で交代元のアーカイブ待ちを切り離して起動する（LLM の手順の記憶に頼らない．交代元の rotate が殺されても走る）"""
    if os.environ.get("AROS_NO_ARCHIVE"): return "（交代元のアーカイブは無効：AROS_NO_ARCHIVE）"
    if not UUID_RE.match(str(sid).lower()): return f"（交代元 {str(sid)[:20]} は会話 ID の形でないのでアーカイブしない）"
    base = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == "nt" else 0
    for fl in ((base | 0x01000000, base) if os.name == "nt" else (0,)):  # 0x01000000＝CREATE_BREAKAWAY_FROM_JOB：Bash のジョブの終了で殺されない（監査 V09-1）
        try:
            subprocess.Popen([_py(), "-X", "utf8", os.path.abspath(__file__), "archive-wait", str(sid)], creationflags=fl, start_new_session=(os.name != "nt"),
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


def _email_md5():
    """今のアカウントのメールの md5（小文字・前後の空白を除いて）．設定にメールそのものを書かずにアカウントを名指す（12/18 ユーザー：2 つ目のアカウントも同じ規則）"""
    try:
        d = jload(os.environ.get("AROS_CLAUDE_JSON") or os.path.expanduser("~/.claude.json"))
        e = (d.get("oauthAccount") or {}).get("emailAddress")
        return hashlib.md5(str(e).strip().lower().encode()).hexdigest() if e else None
    except Exception: return None


def _quota_override_on(name, t=None):
    """設定 quota_override {"until": ISO, "names": [quota_stop / quota_week_stop], "quote", "source"} が期限内で name を含むか．
    型の誤り・期限の読めない値は特例を無効（＝元の線で止める．安全側）とする"""
    o = CFG.get("quota_override")
    ns = o.get("names") if isinstance(o, dict) else None
    if not isinstance(ns, list) or not all(isinstance(x, str) for x in ns) or name not in ns: return False  # 型の誤り（整数・文字列・辞書）は例外にせず無効（監査 t29re3-中3）
    try: until = datetime.datetime.fromisoformat(str(o.get("until"))).timestamp()
    except (ValueError, TypeError): return False
    return (time.time() if t is None else t) < until


def quota_override(root, until, quote, names=("quota_stop", "quota_week_stop")):
    """線の期限つきの特例を記録する．ユーザーの発言の記録に実在する引用（8 字以上）だけを根拠に受け付ける．until=off で解除"""
    if str(until).lower() == "off":
        def f0(o): o.pop("quota_override", None)
        jupdate(CONFIG_PATH, f0); _cfg_refresh(); return "特例を解除した（元の線で止める）"
    try: ut = datetime.datetime.fromisoformat(str(until))
    except ValueError: raise Refuse(f"期限 {until!r} が ISO の形でない（例 2026-12-25T07:00）")
    if ut.timestamp() <= time.time(): raise Refuse("期限が過去")
    if ut.timestamp() > time.time() + 8 * 86400: raise Refuse("期限は 8 日以内（週を越える特例は受け付けない．延長はユーザーの発言を得て記録し直す）")
    if len(re.sub(r"\s+", "", quote or "")) < 8: raise Refuse("ユーザーの発言の原文を 8 字以上引用する")
    src = user_said(quote, root)
    if not src: raise Refuse("その引用はユーザーの発言の記録に見つからない．特例はユーザーの発言の原文を引用して行う")
    def f(o): o["quota_override"] = {"until": ut.isoformat(timespec="minutes"), "names": list(names), "quote": quote, "source": src, "t": now()}
    jupdate(CONFIG_PATH, f); _cfg_refresh()
    return f"特例を記録：{ut:%m/%d %H:%M} まで {', '.join(names)} の線で止めない（根拠 {src}）．期限後は自動で元の線に戻る"


def _quota_thr(u8, name="quota_stop"):
    """設定 quota_stop からこのアカウントの閾値（0 より大きく 1 以下）を返す．型・範囲の誤りは黙って無効にせず警告を返す（監査 88b3cfe-1）．
    注：使用率はこの PC の会話の記録だけから推定する．Web 版・他の PC での利用は数えないので，保証は「この PC の記録に現れる利用」に限る"""
    if "quota_stop" not in CFG and not QUOTA_DEF and (u8 or "").lower() in {str(k).lower() for k in (CFG.get("rc_off") or {})} if isinstance(CFG.get("rc_off"), dict) else False:  # 個人の規則のあるアカウントに限る：公開版の新規導入で常時の要対処を出さない（監査-中1）  # 設定の作り直し・複製で項が消えたとき黙って停止を失わない（監査 8a31c5b-中2）．止めないのが意図なら {} を明示する
        return None, "設定 ~/.aros/config.json に quota_stop の項が無い：5 時間枠の停止はどのアカウントにも働かない（不要なら \"quota_stop\": {} と明示）"
    wk = "週" if name == "quota_week_stop" else "5 時間枠"
    if _quota_override_on(name): return None, ""  # ユーザーが承認した期限つきの特例（12/22「上限は、今週のみ無視して良い」）：期限まで線で止めない．期限を過ぎれば自動で元の線へ戻る
    q = CFG.get(name) or (QUOTA_DEF if name == "quota_stop" else {})
    if not isinstance(q, dict): return None, f"設定 {name} の型が誤り（{{アカウントの先頭 8 字かメールの md5: 0〜1 の使用率}}）．{wk}の停止が働かない"
    bad = [k for k in q if not re.fullmatch(r"[0-9a-f]{8}|[0-9a-f]{32}", str(k), re.I)]
    bw = f"設定 {name} の鍵 {bad!r} がアカウントの先頭 8 字（16 進 8 桁）でもメールの md5（16 進 32 桁）でもない．その鍵は無視する" if bad else ""
    q = {str(k).lower(): x for k, x in q.items() if k not in bad}  # 誤った鍵だけ除き，正しい鍵の停止は保つ（監査-中2）  # 大文字で書いた鍵も当てる（監査 8a31c5b-低3）
    key = (u8 or "").lower(); v = q.get(key)
    if v is None:
        em = _email_md5() if u8 and u8 == acct_uuid8() else None  # メールで名指したアカウント（今のアカウントのときだけ照合する）
        if em and em in q: key, v = em, q[em]
    if v is None: return None, bw
    if not _num(v) or not 0 < v <= 1: return None, f"設定 {name} の {key} の値 {v!r} が 0 より大きく 1 以下の数でない（80% は 0.8）．{wk}の停止が働かない"
    return float(v), ""


def _quota_f_ok(o):
    """quota.json の型の検査（型の誤りで監視が毎回例外で落ち，80% を検知できなくなるのを防ぐ．監査 bef3463-2）"""
    w = o.get("win") or {}  # null は空とみなす（監査 1fc4955-低3）
    # week_seed_by は検査しない：壊れた seed 1 件で quota.json 全体が不正になり較正値（calib_by・full_by）を失うため，読む側で不正な項だけを捨てる（監査 b62d6a6-低3）
    return (isinstance(w, dict) and all(isinstance(v, dict) and all(_num(v.get(k)) for k in ("start", "end")) for v in w.values())
            and (o.get("full") is None or (_num(o["full"]) and o["full"] > 0))
            and all(isinstance(o.get(k) or [], list) for k in ("calib", "calib_seen")) and all(_num(x) for x in o.get("calib") or [])
            and all(isinstance(o.get(k) or {}, dict) and all(_num(x) and x > 0 for x in (o.get(k) or {}).values()) for k in ("full_by", "full_week_by"))
            and isinstance(o.get("calib_by") or {}, dict) and all(isinstance(x, list) and all(_num(y) for y in x) for x in (o.get("calib_by") or {}).values()))
            # null の項は空とみなす（_full5・_full_week と同じ扱い．監査 a395a8c-4）


def _qupd(fn):
    """quota.json を錠の中で読み直し fn(o) で変えて書く．監視の周期（win・自動較正）と quota-obs（手動の較正）が互いの項を
    古い写しで上書きしない（監査 a395a8c-1）．壊れた・型の誤ったファイルは .bad に写して空から始める（黙って消さない．監査 a395a8c-3）"""
    with locked(QUOTA_F):
        o = None
        if os.path.exists(QUOTA_F):
            try: o = jload(QUOTA_F)
            except (ValueError, OSError): o = None
            if not (isinstance(o, dict) and _quota_f_ok(o)):
                try: shutil.copyfile(QUOTA_F, QUOTA_F + ".bad")
                except OSError: pass
                o = None
        o = o if o is not None else {}
        for k in [k for k, v in o.items() if v is None]: o.pop(k)  # null の項を除き setdefault が使えるようにする
        r = fn(o); jsave(QUOTA_F, o); return r


def _quota_stop_ok(o):
    """停止の印の型の検査：acct・until・sids が無い印（空の {} を含む）は壊れた物として扱う（監査 bef3463-3）"""
    return isinstance(o.get("acct"), str) and _num(o.get("until")) and isinstance(o.get("sids", []), list)


def _full5(q, cur):
    """5 時間枠の 100% の値：アカウント別（full_by）> 共通の既定（full．12/18 までの較正）> QUOTA_FULL0（監査 670b375-3：プランが違えば 100% が違う）"""
    v = (q.get("full_by") or {}).get(cur) if isinstance(q.get("full_by"), dict) else None
    return float(v) if _num(v) and v > 0 else float(q.get("full") or QUOTA_FULL0)


def _full_week(q, cur):
    v = (q.get("full_week_by") or {}).get(cur) if isinstance(q.get("full_week_by"), dict) else None
    if _num(v) and v > 0: return float(v)
    fw = q.get("full_week")
    return float(fw) if _num(fw) and fw > 0 else QUOTA_WEEK_R0 * _full5(q, cur)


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


_QSNAP = {"on": False, "from": None, "paths": []}  # 監視の 1 周の間だけ使う，読み終えた記録の一覧


def _recent_records(t_from):
    """t_from 以降に書かれ得る記録（内部エージェントを含む）のパス．<プロジェクト>/<会話>/ の下は，親の記録 <会話>.jsonl が t_from の 1 日前より古ければ開かない．
    全フォルダの巡回（3,125 個）は，C: の HDD が混む起動の直後に使用率の段だけで 810 秒かかり，5 テーマの復旧を遅らせた（12/28）．絞ると 138 個．
    内部エージェントの記録が親より後に書かれた例は 679 本中 0（同日の実測）．親の記録が無い・時刻が読めないフォルダは開く"""
    out, old = [], t_from - 86400
    def ls(d):
        try:
            with os.scandir(d) as it: return list(it)
        except OSError: return []  # 走査の途中で消えた・読めないフォルダ
    def isdir(e):
        try: return e.is_dir()
        except OSError: return False
    def walk(d):
        for e in ls(d):
            if isdir(e): walk(e.path)
            elif e.name.endswith(".jsonl"): out.append(e.path)
    for d in ls(transcripts_root()):
        if not isdir(d):
            if d.name.endswith(".jsonl"): out.append(d.path)
            continue
        mt, sub = {}, []
        for e in ls(d.path):
            if isdir(e): sub.append(e)
            elif e.name.endswith(".jsonl"):
                out.append(e.path)
                try: mt[e.name[:-6]] = e.stat().st_mtime
                except OSError: pass
        for e in sub:
            new = mt.get(e.name, old) >= old
            try: new = new or e.stat().st_mtime >= old  # 親が古くても，会話のフォルダに子が新しく作られていれば開く（一覧が返す時刻なので，追加の読みは無い．監査 38・39・42 の中6）
            except OSError: new = True
            if new: walk(e.path)
    return out


def _quota_events(t_from):
    """全ての記録（内部エージェントを含む）から t_from 以降の応答の (時刻, 重み) を返す．増分で読み，同じ応答の分割行は応答 id で 1 回に数える"""
    out = {}
    if _QSNAP["on"] and _QSNAP["from"] is not None and t_from >= _QSNAP["from"]:  # 監視の同じ周の 2 回目以降：一覧を作り直さず，読み終えた分から取り出す
        for p in _QSNAP["paths"]: out.update({k: v for k, v in _QCACHE[p][1].items() if v[0] >= t_from})
        return list(out.values())
    seen_ = []
    for p in _recent_records(t_from):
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
                if w <= 0: continue  # 上限の拒否など使用量 0 の応答は枠を始めない（12/18：切り替え直後の週の上限の拒否を枠の始まりとし，解除を 1 時間早く見積もって 70% の停止が効かなかった）
                c[1][(m.get("id"), o.get("requestId")) if (m.get("id") or o.get("requestId")) else ("u", o.get("uuid") or hashlib.sha1(ln).hexdigest())] = (t, w)  # ID が全て無い応答は行の指紋で区別する（A16-H10）
        old = time.time() - QUOTA_BACK_S - 3600
        if len(c[1]) > 5000 or any(v[0] < old for v in itertools.islice(c[1].values(), 50)): c[1] = {k: v for k, v in c[1].items() if v[0] >= old}
        out.update({k: v for k, v in c[1].items() if v[0] >= t_from}); seen_.append(p)  # 記録をまたぐ同じ応答（会話の複製・再開で写された履歴）は 1 回（監査 V-21-3）
    if _QSNAP["on"]: _QSNAP.update({"from": t_from, "paths": seen_})
    return list(out.values())


def _acct_spans(st, cur, t_from, tnow):
    """今のアカウント cur が使われていた区間（切り替えの記録から）．記録より前から今のアカウントなら t_from から"""
    spans, start = [], None
    sw = [(datetime.datetime.fromisoformat(s[0]).timestamp(), s[1], s[2]) for s in st.get("switches", []) if len(s) >= 3]
    if st.get("acct") and st["acct"] != cur:  # 切り替えがまだ記録されていない（_quota_tick は _account_tick より先に動く）：最後の観測の時刻を切り替えとみなす．
        # 12/18：前のアカウントの使用量まで数えて 145.5% と誤り，全スレッドを止めた．監視が止まっていた間の分は数えない（記録後の扱い＝検知の時刻から，に合わせ直近 300 秒まで）
        sw.append((max(st["scan_t"] if _num(st.get("scan_t")) else 0, tnow - 300), st["acct"], cur))
    if not any(n == cur for _, _, n in sw) or (sw and sw[0][1] == cur): start = t_from
    for t, prev, new in sw:
        if prev == cur and start is not None: spans.append((start, t)); start = None
        if new == cur: start = t
    if start is not None: spans.append((start, tnow))
    return [(max(a, t_from), b) for a, b in spans if b > t_from]


def quota_usage(st, cur, tnow=None):
    """今のアカウントの 5 時間枠の (使用率, 重み付き合計, 枠の始まり, 枠の終わり)．枠は最初の応答から 5 時間（上限の記録の解除時刻があればそれ）"""
    tnow = tnow or time.time(); q = _qload(QUOTA_F, {}, _quota_f_ok)
    full = _full5(q, cur); win = q.setdefault("win", {}).get(cur) or {}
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
            s0 = first[0] // 600 * 600  # 実際の枠は最初の応答を 10 分単位に切り捨てた時刻から始まる（12/18 の上限の記録 3 件で照合．見積りの解除が最大 10 分遅れていた）
            win = {"start": s0, "end": s0 + 5 * 3600}
            if win["end"] > tnow: break
            e0 = win["end"]; win = {}
    if win and (q.get("win") or {}).get(cur) != win: _qupd(lambda o: o.setdefault("win", {}).__setitem__(cur, win))
    used = sum(w for t, w in mine if win and win["start"] <= t <= tnow)
    return used / full, used, win.get("start"), win.get("end")


# 週の使用率（12/18 ユーザー「利用量の認識は少し遅延するから，週間は 80% まで，5 時間は 70% で止める」．対象は設定 quota_week_stop）．
# 7 日分の記録の読み直しは 2 GB・501 秒かかり常駐に向かないので，監視の周期ごとに今のアカウントへ増分を積む：
# 2 時間（WEEK_FREEZE_S）より古い応答は確定として frozen に足し，それより新しい分は毎回数え直す（記録への書き込みの遅れを拾う）．
# 週の 100% の初期値は 5 時間枠の 100% の 5.3 倍：12/17 22:06 の公式の画面で対象のアカウントは週 38%，その週にこのアカウントで
# 5 時間枠を少なくとも 2.0 枠（12/17 00:53 の上限到達 100%・17:10 の停止 80%・22:06 の 20%）使っていた → 2.0/0.38 = 5.3 は下限．
# 下限なので使用率は大きめ（停止は早め＝安全側）に出る．公式の画面の値が分かれば `aros.py quota-obs <5時間%> [週%]` で較正する．
QUOTA_WEEK_R0 = 5.3
WEEK_S = 7 * 86400
WEEK_FREEZE_S = 7200


OFFICIAL_F = os.path.join(STATE_DIR, "official_usage.json")  # 公式への問い合わせの結果（アカウントの記号ごと．票 26）
OFFICIAL_MIN_GB = 2.0  # 問い合わせを見送るメモリの余裕の線．会話の起動の線（4 GB）では逼迫の間ずっと値が古いままになった（12/19）
OFFICIAL_LIVE_S = 900  # 取得からこの秒数以内の公式の値は，較正を介さず判定に直接使う
_OFF, _OFF_LOG, _OFF_TH = {}, [], None


def _official_parse(util, t):
    """公式の使用率の応答 {five_hour: {utilization_precise, utilization, resets_at}, seven_day: …} を {t, 枠: (%, 解除)} にする．不正な枠は捨てる"""
    out = {"t": t}
    idle = [k for k in ("five_hour", "seven_day") if isinstance(util, dict) and isinstance(util.get(k), dict) and util[k].get("utilization") == 0 and not util[k].get("resets_at")]
    if idle: out["idle"] = idle  # 使用 0% で解除の時刻が無い＝まだ始まっていない枠．値の欠落と区別する（査読 codex_merge20261223-6）
    for k in ("five_hour", "seven_day"):
        x = util.get(k) if isinstance(util, dict) else None
        if not isinstance(x, dict): continue
        v = x.get("utilization_precise"); v = v if _num(v) else x.get("utilization")
        if not _num(v) or not 0 <= v <= 100 or not x.get("resets_at"): continue
        try: e = datetime.datetime.fromisoformat(str(x["resets_at"]).replace("Z", "+00:00")).timestamp()
        except (ValueError, OverflowError, OSError): continue
        if e > t: out[k] = (float(v), e)
    return out


def _official_usage(cur):
    """公式の使用率（12/19 ユーザー「真値を取るように」）：Claude Code が ~/.claude.json の cachedUsageUtilization に書く値と，
    監視の問い合わせの結果 OFFICIAL_F の新しい方．認証情報は読まない．今のアカウントの値だけを {t, five_hour: (%, 解除), seven_day: (%, 解除)} で返す．無ければ None"""
    if not cur or cur != acct_now(): return None
    cand = []
    try:
        d = jload(os.environ.get("AROS_CLAUDE_JSON") or os.path.expanduser("~/.claude.json")); c = d.get("cachedUsageUtilization") or {}
        if c.get("accountUuid") and c["accountUuid"] == (d.get("oauthAccount") or {}).get("accountUuid") and _num(c.get("fetchedAtMs")):
            cand.append(_official_parse(c.get("utilization"), c["fetchedAtMs"] / 1000))
    except Exception: pass
    try:
        x = jload(OFFICIAL_F)["by"][cur]; o = {"t": x["t"]} if _num(x["t"]) else None
        for k in ("five_hour", "seven_day"):
            if o and k in x and all(_num(v) for v in x[k]) and len(x[k]) == 2 and 0 <= x[k][0] <= 100 and x[k][1] > x["t"]: o[k] = tuple(x[k])
        if o and isinstance(x.get("idle"), list): o["idle"] = x["idle"]
        if o: cand.append(o)
    except Exception: pass
    cand = [o for o in cand if len(o) > 1 and o["t"] <= time.time() + 60]
    return max(cand, key=lambda o: o["t"]) if cand else None


FULL_HOLD_S = 3600.0  # 満杯の値を信じる古さの上限（設計値）：問い合わせは約 5 分おき．失敗が続く間に枠が早く解放されても，これより長くは待たせない


def _quota_full(tnow=None):
    """今のアカウントの枠が使い切られ，新しい会話が応答できない間，その説明を返す．そうでなければ ""．
    12/27 07:00〜09:17：5 時間枠 100% の間の送信は 1 件も会話にならず，枠が戻ると全て 1 回目で成立した"""
    tnow = time.time() if tnow is None else tnow
    try: o = _official_usage(acct_now())
    except Exception: return ""  # 使用率を読めないことを理由に再開を止めない
    if not o or tnow - o["t"] > FULL_HOLD_S: return ""
    for k, n in (("five_hour", "5 時間枠"), ("seven_day", "週の枠")):
        if k in o and o[k][0] >= 100 and o[k][1] > tnow: return f"{n}が 100%（解除 {datetime.datetime.fromtimestamp(o[k][1]).strftime('%m/%d %H:%M')}）"
    return ""


def _official_live(st, cur, tnow, key, full):
    """取得から OFFICIAL_LIVE_S 以内の公式の値に，取得の後の消費を足した (使用率, 解除)．無ければ None．較正が見送られ続けても判定が真値に従う"""
    o = _official_usage(cur)
    if not o or key not in o or tnow - o["t"] > OFFICIAL_LIVE_S or o[key][1] <= tnow or not full: return None
    return o[key][0] / 100 + _week_sum(st, cur, o["t"], tnow + 1) / full, o[key][1]


def _claude_exe():
    """公式への問い合わせに使う claude の実行ファイル：拡張に同梱の最新のもの，無ければ PATH のもの"""
    n = "claude.exe" if os.name == "nt" else "claude"
    c = glob.glob(os.path.join(os.path.expanduser("~"), ".vscode", "extensions", "anthropic.claude-code-*", "resources", "native-binary", n))
    return max(c, key=os.path.getmtime) if c else shutil.which("claude")


def _official_query(cmd=None, timeout=50):
    """Claude Code 自身の取得機能（get_usage）で公式の使用率を取り，OFFICIAL_F へ書く（12/19 ユーザーが短時間の起動を承認．用途はこれだけ）．
    会話を送らない・記録を残さない・道具なし．認証情報は読まない．取得の前後でアカウントが同じときだけ採用する"""
    import threading
    a0 = acct_now()
    if not a0: raise RuntimeError("アカウントが分からない")
    if cmd is None:
        x = _claude_exe()
        if not x: raise RuntimeError("claude の実行ファイルが無い")
        cmd = [x, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--safe-mode", "--strict-mcp-config", "--tools", "", "--no-session-persistence"]
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("CLAUDE") and k.upper() not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "AROS_SESSION")}
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=STATE_DIR,
                         creationflags=0x08000000 if os.name == "nt" else 0, text=True, encoding="utf-8", errors="replace")
    tm = threading.Timer(timeout, p.kill); tm.daemon = True; tm.start(); lim = None; t = None
    try:
        for i, q in (("1", {"subtype": "initialize"}), ("2", {"subtype": "get_usage", "skip_behaviors": True})):
            p.stdin.write(json.dumps({"type": "control_request", "request_id": i, "request": q}) + "\n"); p.stdin.flush()
        for ln in p.stdout:
            try: o = json.loads(ln)
            except ValueError: continue
            r = o.get("response") if isinstance(o, dict) else None
            if isinstance(r, dict) and r.get("request_id") == "2":
                b = r.get("response"); lim = b.get("rate_limits") if isinstance(b, dict) else None; t = time.time(); break
    finally:
        try: p.stdin.close()
        except OSError: pass
        try: p.wait(5)
        except subprocess.TimeoutExpired: p.kill(); p.wait(5)
        tm.cancel(); p.stdout.close()
    if t is None: raise RuntimeError("応答が無い")
    v = _official_parse(lim, t)
    if len(v) < 2: raise RuntimeError("応答に使用率が無い")
    if acct_now() != a0: raise RuntimeError("取得の間にアカウントが替わった")

    def fn(o):
        if not isinstance(o.get("by"), dict): o["by"] = {}
        o["by"][a0] = v
    bad = False
    try: jupdate_create(OFFICIAL_F, fn)
    except (ValueError, AttributeError): bad = True
    if bad: jsave(OFFICIAL_F, {"by": {a0: v}})  # 壊れたファイルは作り直す．例外の処理中は読みかけのファイルが開いたままで，Windows では置き換えられない
    return v


def _official_bg(run=None, tnow=None):
    """問い合わせを背景の糸で回す（設定 official_query_s 秒ごと．無いか 0 なら行わない＝既定）．アカウントの変化で直ちに取り，その次は 60 秒後．
    失敗は間隔を倍にし最長 30 分．メモリの余裕が OFFICIAL_MIN_GB 未満の間は見送る"""
    global _OFF_TH
    import threading
    iv = CFG.get("official_query_s"); tnow = tnow or time.time()
    if os.environ.get("CLAUDE_CONFIG_DIR"): return False  # 設定の場所を変えた構成では，問い合わせ先が会話と別のアカウントになりうる（監査 5e6146d-03f83c8 指摘 5）
    if not _num(iv) or iv <= 0 or (_OFF_TH is not None and _OFF_TH.is_alive()): return False
    iv = max(60, iv); cur = acct_now()
    if not cur: return False
    sw = _OFF.get("acct") != cur
    if not sw and tnow < _OFF.get("next", 0): return False
    cf = commit_free_gb()
    if cf is not None and cf < min(MIN_COMMIT_GB, OFFICIAL_MIN_GB):
        if not _OFF.get("lowmem"): _OFF["lowmem"] = True; _OFF_LOG.append(f"公式の使用率の問い合わせを見送る（メモリの余裕 {cf:.1f} GB）．その間は推定を使う")
        return False
    _OFF["lowmem"] = False
    if sw: _OFF["fail"] = 0
    _OFF.update(acct=cur, next=tnow + (60 if sw else iv * (2 if cf is not None and cf < MIN_COMMIT_GB else 1)))  # 逼迫の間（2〜4 GB）は間隔を倍にして claude の起動を減らす（監査 7b17043-中3）

    def go():
        try:
            (run or _official_query)()
            if _OFF.get("fail"): _OFF_LOG.append("公式の使用率の問い合わせが回復した")
            _OFF["fail"] = 0
        except Exception as e:
            n = _OFF["fail"] = _OFF.get("fail", 0) + 1; _OFF["next"] = tnow + min(1800, iv * 2 ** min(n, 10))
            if n == 1: _OFF_LOG.append(f"公式の使用率の問い合わせに失敗（間隔を延ばして続ける．その間は較正済みの推定を使う）：{type(e).__name__}: {e}")
    _OFF_TH = threading.Thread(target=go, daemon=True, name="aros-official"); _OFF_TH.start(); return True


def _official_tick(st, cur, u8, tnow, log):
    """公式の値が新しくなるたびに 1 回，その取得の時刻までの合計と突き合わせて 100% の値を較正する（後の消費で割ってずれるのを防ぐ）．
    取得から 2 時間（WEEK_FREEZE_S）を越えた値は合計を正しく切り出せないので使わない．小さい % は誤差が大きいので較正に使わない"""
    o = _official_usage(cur)
    if not o or o["t"] < tnow - WEEK_FREEZE_S: return
    q = _qload(QUOTA_F, {}, _quota_f_ok); seen = q.get("official_seen"); t = o["t"]
    if isinstance(seen, dict) and seen.get(cur) == t: return
    upd = {}; f0 = _full5(q, cur)
    if "five_hour" in o:
        p5, e5 = o["five_hour"]
        if e5 > tnow: upd["win"] = {"start": e5 - 5 * 3600, "end": e5}
        if p5 >= 10:
            f = _week_sum(st, cur, e5 - 5 * 3600, t) / (p5 / 100)
            if f0 / 3 <= f <= 3 * f0: upd["full"] = f
            else: log.append(f"公式の 5 時間枠 {p5:g}% での較正を見送った（100% の値 {f:,.0f} が今の {f0:,.0f} から外れすぎ）")
    if "seven_day" in o and o["seven_day"][1] > tnow:
        pw, ew = o["seven_day"]; _, wu, we, w = week_usage(copy.deepcopy(st), cur, u8, t, f0)
        if abs(we - ew) <= 600 and pw > 0:
            if w.get("partial"): upd["seed"] = {"end": we, "pct": pw, "t": t}
            elif pw >= 5:
                fw0 = _week_full(q, cur, f0); f = wu / (pw / 100)
                if fw0 / 3 <= f <= 3 * fw0: upd["week"] = f
                else: log.append(f"公式の週 {pw:g}% での較正を見送った（100% の値 {f:,.0f} が今の {fw0:,.0f} から外れすぎ）")

    def fn(x):
        for k in ("official_seen", "week_seed_by"):
            if not isinstance(x.get(k), dict): x[k] = {}
        x["official_seen"][cur] = t
        if "win" in upd: x.setdefault("win", {})[cur] = upd["win"]
        if "full" in upd: x.setdefault("full_by", {})[cur] = upd["full"]; c = x.setdefault("calib_by", {}).setdefault(cur, []); c.append(upd["full"]); del c[:-20]  # 数分ごとに積むので最近の分だけを残す
        if "week" in upd: x.setdefault("full_week_by", {})[cur] = upd["week"]
        if "seed" in upd: x["week_seed_by"][cur] = upd["seed"]
    _qupd(fn)
    log.append("公式の使用率を取り込んだ（取得 " + datetime.datetime.fromtimestamp(t).strftime("%m/%d %H:%M") + "）：" + "，".join(
        f"{n} {o[k][0]:g}%" for k, n in (("five_hour", "5 時間枠"), ("seven_day", "週")) if k in o))


def _week_end(st, cur, u8, tnow):
    """週の枠の解除の時刻：本物の週の上限の記録 > 設定 quota_week_reset（{鍵: 任意の過去の解除の時刻 ISO}．7 日ごとに繰り返す） > 不明（None）"""
    rs = [float(o["reset"]) for o in (st.get("limits") or {}).values()
          if o.get("acct") == cur and str(o.get("kind", "")).startswith("seven_day") and _num(o.get("reset")) and o["reset"] > tnow]
    if rs: return min(rs), "上限の記録"  # 複数あれば最も早い解除（監査 670b375-8）
    of = _official_usage(cur)
    if of and "seven_day" in of and of["seven_day"][1] > tnow: return of["seven_day"][1], "公式"
    a = CFG.get("quota_week_reset")
    if isinstance(a, dict):
        a = {str(k).lower(): v for k, v in a.items()}; v = a.get((u8 or "").lower())
        if v is None and u8 and u8 == acct_uuid8(): v = a.get(_email_md5() or "-")
        try: t = datetime.datetime.fromisoformat(str(v)).timestamp() if v else None
        except ValueError: t = None
        if t: return t + WEEK_S * (int((tnow - t) // WEEK_S) + 1), "設定"
    return None, ""


def _week_sum(st, cur, a, b):
    sp = _acct_spans(st, cur, a, b)
    return sum(w for t, w in _quota_events(a) if a <= t < b and any(x <= t <= y for x, y in sp))


def week_usage(st, cur, u8, tnow, full5):
    """今のアカウントの週の (使用率, 重み付き合計, 枠の終わり, 状態)．st["week"][cur] に {start, end, frozen, F, src, partial} を持つ"""
    W = st.setdefault("week", {}); w = W.get(cur)
    if not (isinstance(w, dict) and all(_num(w.get(k)) for k in ("start", "end", "frozen", "F"))): w = None
    end, src = _week_end(st, cur, u8, tnow); back = tnow - QUOTA_BACK_S
    if w and end and abs(w["end"] - end) > 600 and tnow < w["end"] and end - WEEK_S <= tnow:  # 正確な解除の時刻が分かった：枠を合わせ直す（積んだ量は保つ）
        w.update(start=end - WEEK_S, end=end, src=src)
    if not w or tnow >= w["end"]:
        if end: e = end
        elif w: e = w["end"] + WEEK_S * (int((tnow - w["end"]) // WEEK_S) + 1)
        else: e = tnow + WEEK_S  # 初めて見るアカウントで解除の時刻が不明：今から 7 日（遡れる 24 時間分だけを数える．partial）
        s0 = e - WEEK_S; F = max(s0, back, min(tnow - WEEK_FREEZE_S, tnow))
        F = max(F, s0); w = W[cur] = {"start": s0, "end": e, "frozen": _week_sum(st, cur, max(s0, back), F) if F > max(s0, back) else 0.0, "F": F,
                                      "src": src or ("推定" if not w else w.get("src", "推定")), "partial": s0 < back}
    F2 = max(w["F"], tnow - WEEK_FREEZE_S)
    if F2 > w["F"]:  # 確定した範囲を凍結へ（監視が長く止まり記録の保持の 24 時間を越えた分は数えられない：partial にする）
        if w["F"] < back: w["partial"] = True
        w["frozen"] += _week_sum(st, cur, max(w["F"], back), F2); w["F"] = F2
    used = w["frozen"] + _week_sum(st, cur, w["F"], tnow + 1)
    full = _week_full(_qload(QUOTA_F, {}, _quota_f_ok), cur, full5)
    return used / full, used, w["end"], w


def _week_full(q, cur, full5):
    """週の 100% の値：明示の較正（full_week_by・full_week）があればそれ，無ければ 5 時間枠の 100% の QUOTA_WEEK_R0 倍"""
    return _full_week(q, cur) if (_num((q.get("full_week_by") or {}).get(cur)) or _num(q.get("full_week"))) else QUOTA_WEEK_R0 * full5


def _resume_slots():

    """再開に使える空き：上限（設定 max_active）から直近 600 秒（AROS_ACTIVE_S）に記録が動いた会話の数を引く．
    同じフォルダで同時に動く会話（交代の途中など）も 1 本ずつ数える（監査 wip22b-中）．
    上限は既定で無し（12/18 ユーザー「同時に動くのを抑える必要はない」．票 23：消費は 5 時間枠の配分 _pace_tick が解除の時刻に合わせて抑える）．
    設定 max_active に 1 以上の数を書いたときだけ効く"""
    cap = CFG.get("max_active")
    if not _num(cap) or cap < 1: return 10 ** 6
    try: w = float(os.environ.get("AROS_ACTIVE_S", "600"))
    except ValueError: w = 600.0
    if not (60 <= w <= 86400): w = 600.0  # 数でない・範囲外は既定へ（監査 wip22b-低4）
    return int(cap) - len(_active_all(within_s=w))  # 監査 V-wip22-6：道具の最長の実行（600 秒）の間は記録が書かれないので，それより短い窓は動いている会話を数え落とす


def _active_all(within_s=600):
    """直近に記録が動いた，アーカイブされておらず交代で退いていない全ての会話（同じフォルダの複数も数える．同時のセッション数の上限用）"""
    return _active_scan(within_s, per_folder=False)


def _active_latest(within_s=3600, where="停止の対象"):
    """各フォルダの最新でアーカイブされていない会話のうち，直近に動いていたもの（停止の後に「続き」を送る相手）"""
    return _active_scan(within_s, per_folder=True, where=where)


def _active_scan(within_s, per_folder, where=""):
    best = {}; gone = _rot_retired(); lim = time.time() - within_s
    for p in glob.glob(os.path.join(transcripts_root(), "*", "*.jsonl")):
        sid = os.path.basename(p)[:-6].lower()
        if not UUID_RE.match(sid) or sid in gone: continue
        try: mt = os.path.getmtime(p)
        except OSError: continue
        if mt < lim or _hidden(p, sid): continue  # 隠した会話は最新の選定の前に除く（12/23 灯火と同じ誤り）
        if per_folder: mt = min(mt, last_activity(p))  # 最新は発言の時刻で決める（監査 merge20261223-2）．動いているかの判定は更新時刻のまま（道具の実行中を数え落とさない）
        cwd = _jsonl_cwd(p)
        if not cwd: continue
        k = os.path.normcase(os.path.abspath(cwd)) if per_folder else sid
        if k not in best or mt > best[k][0]: best[k] = (mt, sid, p, cwd)
    return [{"sid": s, "jsonl": p, "cwd": c} for k, (t, s, p, c) in best.items() if os.path.isdir(c) and not (per_folder and _done_after(k, t, gone=gone) and _skip_note(s, where))]


def _stop_sids(stop):
    """停止の解除で「続き」を送る相手：印を置いた時に動いていた会話に，停止中に動いて門に止められた会話を加える．同じフォルダは最新の 1 件だけ
    （12/18：停止の後に始めた会話・交代先が印の一覧に無く，解除の後も止まったままになった）"""
    gone = _rot_retired()  # 停止中に交代で退いた・アーカイブされた会話へは送らない（監査 8f646d6-中2）
    out = {os.path.normcase(os.path.abspath(str(x.get("cwd") or x["sid"]))): x for x in stop.get("sids", []) if isinstance(x, dict) and x.get("sid")
           and str(x["sid"]).lower() not in gone and not (x.get("jsonl") and _hidden(x["jsonl"], str(x["sid"]).lower()))
           and not (x.get("jsonl") and x.get("cwd") and os.path.exists(x["jsonl"]) and _done_after(os.path.normcase(os.path.abspath(x["cwd"])), _act_t(x["jsonl"]), gone=gone) and _skip_note(str(x["sid"]).lower(), "停止の解除"))}
    if _num(stop.get("t")):
        for x in _active_latest(max(0, time.time() - stop["t"]), "停止の解除"): out[os.path.normcase(os.path.abspath(x["cwd"]))] = x
    return list(out.values())


def _stop_lift(st, stop, reset):
    """停止の印を外し，止めた会話を再開の列（_limit_tick）へ入れる．入れた件数を返す"""
    xs = _stop_sids(stop); L = st.setdefault("limits", {})
    for x in xs:
        o = L.get(x["sid"]) or {}
        if o.get("quota") and _num(stop.get("t")) and o.get("found_t", 0) >= stop["t"]: continue  # この停止の分は前の周回で積んだ（印の削除だけが失敗した）：送信済みの印を消して二重に送らない（監査 5e6146d-低1）
        L[x["sid"]] = dict(x, reset=reset, kind="quota80", acct=stop["acct"], n=0, found=now(), found_t=time.time(), quota=True)
    jsave(ACCT_F, st)  # 列を保存してから印を外す：間で落ちても「続き」を失わない（監査 8f646d6-低4）
    try: os.remove(QUOTA_STOP)
    except FileNotFoundError: pass  # 手動の account-watch --once が先に外した
    return len(xs)


def _stop_ends(stop, pct, thr, lv):
    """停止を解いてよいか．公式の値で止めた分（live）は，公式の値が古い間の低い推定では解かない（解除の時刻・アカウントの切り替え・
    閾値を止めた時の値より上へ変えた時は解く．監査 5e6146d-03f83c8 指摘 2）"""
    if not thr: return True
    if stop.get("live") and not lv: return _num(stop.get("pct")) and stop["pct"] / 100 < thr
    return pct < thr


def _quota_tick(st, log):
    """使用率の見張りの 1 周．停止の印を最後まで見直せた周だけ True を返す．周の間は記録の一覧を 1 回だけ作る（12/24：3,872 フォルダの一覧を 1 周に何度も作り直し，毎回 30〜55 秒かかった）"""
    _QSNAP.update({"on": True, "from": None, "paths": []})
    try: return _quota_tick_body(st, log)
    finally: _QSNAP.update({"on": False, "from": None, "paths": []})


def _quota_tick_body(st, log):
    """60 秒ごとに使用率を測り，対象のアカウントで閾値に達したら停止の印を置く（門が全スレッドの道具を拒否し，Stop フックは止まることを許す）．
    別のアカウントへ替わったら即座に印を外す（引き継ぎは _account_tick）．同じアカウントで枠の終わりを過ぎたら印を外し，止めた会話を
    利用制限の再開（_limit_tick）の列へ入れて「続き」を送らせる．本物の 5 時間枠の上限到達を観測したら 100% の値を較正し直す"""
    tnow = time.time(); cur = acct_now(); u8 = acct_uuid8()
    if not cur: return  # アカウントが一時的に読めない（~/.claude.json の書き換えの途中など）周回は停止の印に触れない：「替わった」と誤って外さない（監査 8f646d6-中1）
    bad = os.path.exists(QUOTA_STOP)
    stop = _qload(QUOTA_STOP, None, _quota_stop_ok)
    if bad and stop is None:  # 壊れた停止の印：退けて，この回で使用率を測り直し，閾値以上なら印を置き直す（門は壊れた印を停止として扱う）
        log.append("5 時間枠の停止の印が壊れていた：退けて使用率を測り直す"); st["quota_t"] = 0
    if stop and (stop.get("acct") != cur or tnow >= stop.get("until", 0)):
        if stop.get("acct") == cur: log.append(f"5 時間枠が解放された：停止を解き，{_stop_lift(st, stop, stop['until'])} 件の会話へ「続き」を送る")  # 枠の解放
        else:
            try: os.remove(QUOTA_STOP)
            except FileNotFoundError: pass  # 手動の account-watch --once が先に外した（監査 5e6146d-低2）
            log.append(f"アカウントが替わった：5 時間枠の停止を解いた（引き継ぎは切り替えの見張りが行う）")
        jsave(ACCT_F, st); stop = None
    if tnow - st.get("quota_t", 0) < float(os.environ.get("AROS_QUOTA_S", "60")) or not cur: return
    st["quota_t"] = tnow
    try: _official_tick(st, cur, u8, tnow, log)  # 真値での較正は停止の判定より先（古い換算の誤検知で止めない）
    except Exception as e: log.append(f"公式の使用率の取り込みで例外：{type(e).__name__}: {e}")
    _step("公式の値"); pct, used, ws, we = quota_usage(st, cur, tnow); _step("記録の集計")
    q = _qload(QUOTA_F, {}, _quota_f_ok)
    keys = [f"{cur}:{o.get('reset')}" for o in (st.get("limits") or {}).values() if o.get("acct") == cur and o.get("kind") == "five_hour"]
    if used > 0 and any(k not in (q.get("calib_seen") or []) for k in keys):
        def fcal(q):  # 較正：本物の上限到達（同じアカウント・5 時間枠）の時点の合計を 100% とする．錠の中で読み直して足す（監査 a395a8c-1）
            for key in keys:
                if key in q.setdefault("calib_seen", []): continue
                q["calib_seen"].append(key); obs = q.setdefault("calib_by", {}).setdefault(cur, [])  # アカウント別（手動の quota-obs も同じ列に積む．監査 670b375-4）
                full0 = _full5(q, cur)
                if 0.5 * full0 <= used <= 2 * full0: obs.append(used); q.setdefault("full_by", {})[cur] = sum(obs[-3:]) / len(obs[-3:]); log.append(f"5 時間枠の較正：上限到達の時点の合計 {used:,.0f} → 100% の値 {q['full_by'][cur]:,.0f}")
                else: log.append(f"5 時間枠の較正を見送った：上限到達の時点の合計 {used:,.0f} が既定 {full0:,.0f} から外れすぎ")
        _qupd(fcal)
    lv = _official_live(st, cur, tnow, "five_hour", _full5(q, cur))
    if lv: pct, we = lv  # 公式の値が新しい間は推定でなく真値で判定する（票 26）
    _qw0 = (st.get("quota") or {}).get("warn")
    st["quota"] = {"t": now(), "acct": cur, "acct8": u8, "pct": round(100 * pct, 1), "used": round(used), "end": we, "live": bool(lv)}
    thr, qw = _quota_thr(u8)
    if qw:
        st["quota"]["warn"] = qw
        if qw != _qw0: log.append(qw)  # 変わったときだけ記録する（監査 8a31c5b-低4）
    if stop and stop.get("kind") != "week" and not qw and _stop_ends(stop, pct, thr, lv):  # 測り直し・較正・閾値の変更で閾値を割った：誤った停止を解除の時刻まで残さない（12/18）
        log.append(f"5 時間枠の使用率 {100 * pct:.1f}% が閾値を割った：停止を解き，{_stop_lift(st, stop, tnow)} 件の会話へ「続き」を送る"); stop = None
    if thr and pct >= thr and we and not stop:
        sids = _active_latest()
        jsave(QUOTA_STOP, {"acct": cur, "pct": round(100 * pct, 1), "until": we, "t": tnow, "sids": sids, "live": bool(lv)})
        log.append(f"5 時間枠の使用率 {100 * pct:.1f}%（閾値 {100 * thr:.0f}%）：全スレッドの活動を止めた．解除 {datetime.datetime.fromtimestamp(we).strftime('%m/%d %H:%M')} か別のアカウントで再開（{len(sids)} 件）")
        stop = True
    try:  # 週の使用率（失敗しても 5 時間枠の停止は保つ）
        q5 = _qload(QUOTA_F, {}, _quota_f_ok); full5 = _full5(q5, cur)
        wp, wu, wend, wst = week_usage(st, cur, u8, tnow, full5)
        wsb = q5.get("week_seed_by"); sd = wsb.get(cur) if isinstance(wsb, dict) else None
        if sd is not None and not (isinstance(sd, dict) and all(_num(sd.get(k)) for k in ("end", "pct", "t")) and 0 < sd["pct"] <= 100 and sd["end"] > tnow):
            def _drop0(o, c=cur, s0=copy.deepcopy(sd)):  # 範囲外・期限切れの seed は消す（監査 1fc4955 再-低2）
                b = o.get("week_seed_by")
                if isinstance(b, dict) and b.get(c) == s0: b.pop(c)
            _qupd(_drop0); log.append("週の公式の値の初期値が範囲外か期限切れのため捨てた"); sd = None
        if (isinstance(sd, dict) and abs(sd["end"] - wend) <= 600
                and wst.get("seed_t") != sd["t"] and sd["t"] <= tnow):  # 公式の週の値を初期値に取り込む（記録が 24 時間分しか遡れない週の途中．監査 a395a8c-2）
            # 監査 1fc4955-中2：wp=0 でも取り込む（100% は wu/wp でなく設定から求める）．遅れて適用しても seed の時刻 t 以降の使用量を足して捨てない
            fw = _week_full(q5, cur, full5)
            tgt = sd["pct"] / 100 * fw + _week_sum(st, cur, max(sd["t"], wst["start"]), tnow + 1)
            wst["frozen"] += tgt - wu; wst["partial"] = sd["t"] < tnow - QUOTA_BACK_S; wst["seed_t"] = sd["t"]; wp, wu = tgt / fw, tgt  # seed が記録の遡りより古ければ t 以降を数え切れない：警告を残す（監査 1fc4955 再-低3）
            log.append(f"週の使用率を公式の値 {sd['pct']:.1f}% で初期化した（記録の遡りが週の始めに届かない分を補う）")
            def _drop(o, c=cur, t0=sd["t"]):  # 適用した seed を消す：週の記録が消えても旧い seed を再び適用しない
                b = o.get("week_seed_by")
                if isinstance(b, dict) and isinstance(b.get(c), dict) and b[c].get("t") == t0: b.pop(c)
            _qupd(_drop)
        lw = _official_live(st, cur, tnow, "seven_day", _week_full(q5, cur, full5))
        if lw: wp, wend = lw
        st["quota"].update(week_live=bool(lw), week_pct=round(100 * wp, 1), week_end=wend, week_src="公式" if lw else wst.get("src"), week_partial=bool(wst.get("partial")) and not lw)
        wthr, ww = _quota_thr(u8, "quota_week_stop")
        if ww and ww != (st.get("quota_week_warn") or ""): log.append(ww)
        st["quota_week_warn"] = ww
        if wthr and not lw and (wst.get("src") == "推定" or wst.get("partial")):  # 週の起点が不明・週の始めからの記録が無い：使用率が実際より小さく出る（監査 670b375-2・a395a8c-2）
            ww2 = (f"週の停止（閾値 {100 * wthr:.0f}%）の対象だが週の解除の時刻が不明（推定）．`aros.py quota-obs <5時間%> <週%> <週の解除の時刻 ISO>` で起点を与える" if wst.get("src") == "推定" else
                   f"週の停止（閾値 {100 * wthr:.0f}%）の対象だが週の始めからの記録が揃わず，使用率が実際より小さく出る．`aros.py quota-obs <5時間%> <週%>` で公式の週の値を与える")
            st["quota"]["week_warn"] = ww2
            if ww2 != (st.get("quota_week_warn2") or ""): log.append(ww2)
            st["quota_week_warn2"] = ww2
        else: st.pop("quota_week_warn2", None)  # 警告が解けたら忘れる（再び出たときに記録する）
        cur_stop = _qload(QUOTA_STOP, None, _quota_stop_ok)
        if cur_stop and cur_stop.get("kind") == "week" and cur_stop.get("acct") == cur and _stop_ends(cur_stop, wp, wthr, lw):  # 較正・閾値の変更で閾値を割った：週の停止を解く（監査 670b375-5）
            n_ = _stop_lift(st, cur_stop, tnow); stop = None
            log.append(f"週の使用率 {100 * wp:.1f}% が閾値を割った：週の停止を解き，{n_} 件の会話へ「続き」を送る")
        if wthr and wp >= wthr and not stop:
            sids = _active_latest()
            jsave(QUOTA_STOP, {"acct": cur, "pct": round(100 * wp, 1), "until": wend, "t": tnow, "sids": sids, "kind": "week", "live": bool(lw)})
            log.append(f"週の使用率 {100 * wp:.1f}%（閾値 {100 * wthr:.0f}%．推定の起点 {wst.get('src')}）：全スレッドの活動を止めた．解除 {datetime.datetime.fromtimestamp(wend).strftime('%m/%d %H:%M')} か別のアカウントで再開（{len(sids)} 件）")
    except Exception as e: log.append(f"週の使用率の見張りで例外：{type(e).__name__}: {e}"); jsave(ACCT_F, st); return False
    jsave(ACCT_F, st); return True


def quota_obs(p5, pw=None, wreset=None):
    """公式の画面（Account and usage）の値で 100% の値を今のアカウントについて較正する：100% = 今の推定の合計 ÷ 公式の使用率．
    外れすぎ（今の値の 1/3〜3 倍の外）は拒む．wreset（週の解除の時刻 ISO）を与えると設定 quota_week_reset に今のアカウントの起点を書く．
    監視の状態（account_watch.json）は書かない：写しで上書きすると監視の再開の列・一時停止の印が消える（監査 670b375-1）"""
    import copy
    def num(v, name):
        if v is None or str(v).strip() in ("", "-"): return None
        try: x = float(str(v).strip().rstrip("%％"))
        except ValueError: raise Refuse(f"{name} {v!r} は数でない．使い方：aros.py quota-obs <5時間%> [週%] [週の解除の時刻 ISO]")
        if not 0 < x <= 100: raise Refuse(f"{name} {v!r} は 0 より大きく 100 以下の % で与える")
        return x
    p5, pw = num(p5, "5 時間の使用率"), num(pw, "週の使用率")
    st = copy.deepcopy(jload(ACCT_F)) if os.path.exists(ACCT_F) else {}; cur = acct_now(); u8 = acct_uuid8(); tnow = time.time()
    if not cur: return "アカウントが分からない"
    out = []
    if wreset:
        try: wt = datetime.datetime.fromisoformat(str(wreset))
        except ValueError: raise Refuse(f"週の解除の時刻 {wreset!r} が ISO の形でない（例 2026-12-25T07:00）")
        def fc(o): o.setdefault("quota_week_reset", {})[u8] = wt.isoformat(timespec="minutes")
        jupdate(CONFIG_PATH, fc); _cfg_refresh(); out.append(f"週の起点を {u8} に {wt:%m/%d %H:%M} と設定")
    _, used, _, _ = quota_usage(st, cur, tnow)
    q0 = _qload(QUOTA_F, {}, _quota_f_ok); f0 = _full5(q0, cur); upd = {}
    if p5:
        f = used / (p5 / 100)
        if f0 / 3 <= f <= 3 * f0: upd["full"] = f; out.append(f"5 時間枠の 100% を {f0:,.0f} → {f:,.0f}")
        else: out.append(f"5 時間枠は較正を見送った（{f:,.0f} が今の値 {f0:,.0f} から外れすぎ）")
    if pw:
        _, wu, _, wst = week_usage(st, cur, u8, tnow, upd.get("full", f0))
        if wst.get("src") == "推定": out.append("週は較正を見送った（週の起点が不明．週の解除の時刻を 3 つ目の引数で与える）")
        elif wst.get("partial"): upd["week_seed"] = {"end": wst["end"], "pct": pw, "t": tnow}; out.append(f"週の始めからの記録が揃っていないので，公式の週 {pw:g}% を監視が初期値として取り込む（100% の値は変えない）")
        else:
            fw0 = _full_week(q0, cur); f = wu / (pw / 100)
            if fw0 / 3 <= f <= 3 * fw0: upd["full_week"] = f; out.append(f"週の 100% を {fw0:,.0f} → {f:,.0f}")
            else: out.append(f"週は較正を見送った（{f:,.0f} が {fw0:,.0f} から外れすぎ）")
    if upd:
        def fq(q):  # 監視が書いた win などを保つため，錠の中で読み直して較正の項だけを変える
            if "week_seed" in upd:
                if not isinstance(q.get("week_seed_by"), dict): q["week_seed_by"] = {}  # 壊れた入れ物は作り直す（監査 b62d6a6-低3）
                q["week_seed_by"][cur] = upd["week_seed"]
            if "full" in upd:
                q.setdefault("calib_by", {}).setdefault(cur, []).append(upd["full"])  # 次の本物の上限到達の自動較正が平均に含める（監査 670b375-4）
                q.setdefault("full_by", {})[cur] = upd["full"]
            if "full_week" in upd: q.setdefault("full_week_by", {})[cur] = upd["full_week"]
        _qupd(fq)
    return "．".join(out) or "変更なし"


# 使用状況の書類（12/18 ユーザー「週間上限や，その他の使用状況の全アカウント分を保存する書類を作って．違うアカウントでログインされるたびに更新」「シフトも最適に」）．
# 台帳 usage_book.json（アカウントごとの最後の値と週ごとの記録），追記だけの履歴 usage_history.jsonl，人が読む頁 usage.html（いずれも共有の場所）．
# ログインの切り替えは人が行う．ここは記録と案の表示だけで，認証情報は読まず・書かない．メールは局所部の先頭 8 字だけを表示に使う
USAGE_SPAN_S = 48 * 3600  # シフトの案を組む長さ


def _usage_label(cur, u8):
    """表示の名：設定 acct_names（鍵はアカウントの記号 8 字か accountUuid の先頭 8 字）> 伏せたメール > 記号"""
    nm = CFG.get("acct_names")
    if isinstance(nm, dict):
        for k in (cur, u8):
            if k and nm.get(k): return str(nm[k])
    if cur == acct_now():
        try:
            e = str((jload(os.environ.get("AROS_CLAUDE_JSON") or os.path.expanduser("~/.claude.json")).get("oauthAccount") or {}).get("emailAddress") or "")
            if "@" in e: a, b = e.split("@", 1); return f"{a[:8]}…@{b}"
        except Exception: pass
    return None


def _usage_ok(o): return isinstance(o.get("accts"), dict) and all(isinstance(x, dict) and isinstance(x.get("weeks", {}), dict) for x in o["accts"].values())


def _usage_seed(book, st, cur, tnow):
    """台帳を作る前から監視が知っていた他のアカウントを，監視の記録にある範囲で入れる（週の途中までの値．名は次のログインまで未取得）"""
    q = _qload(QUOTA_F, {}, _quota_f_ok)
    keys = set(st.get("week") or {}) | {a for x in st.get("switches") or [] if isinstance(x, list) for a in x[1:3]}
    for k in keys - set(book["accts"]) - {cur}:
        w = (st.get("week") or {}).get(k); x = book["accts"][k] = {"weeks": {}, "src": "切り替えの前の記録から復元（週は途中まで）"}
        ts = [z[0] for z in st.get("switches") or [] if isinstance(z, list) and len(z) > 2 and z[1] == k]
        if ts: x["t"] = datetime.datetime.fromisoformat(ts[-1]).timestamp()
        e = ((q.get("win") or {}).get(k) or {}).get("end")
        if _num(e): x["end"] = e
        if isinstance(w, dict) and all(_num(w.get(i)) for i in ("frozen", "end")):
            x.update(week_pct=round(100 * w["frozen"] / _week_full(q, k, _full5(q, k)), 1), week_end=w["end"], week_src=w.get("src"), week_partial=True)
            x.setdefault("t", w.get("F"))


def usage_update(st, cur, tnow=None):
    """監視が測った今のアカウントの値を台帳へ入れる．台帳を返す"""
    tnow = tnow or time.time(); f = shared("usage_book.json"); o = st.get("quota") or {}
    with locked(f):
        book = _qload(f, {"accts": {}}, _usage_ok); _usage_seed(book, st, cur, tnow)
        if o.get("acct") == cur and _num(o.get("pct")):
            x = book["accts"].setdefault(cur, {"weeks": {}}); u8 = o.get("acct8")
            t5, tw = _quota_thr(u8)[0], _quota_thr(u8, "quota_week_stop")[0]
            x.update(t=tnow, pct=o["pct"], end=o.get("end"), src="公式の値＋取得の後の消費" if o.get("live") else "実測の記録からの推定（この PC の会話だけ）", thr5=t5, thrw=tw, uuid8=u8,
                     calib=_num((_qload(QUOTA_F, {}, _quota_f_ok).get("full_by") or {}).get(cur)))
            lb = _usage_label(cur, u8)
            if lb: x["label"] = lb
            ws = o["end"] - 5 * 3600 if _num(o.get("end")) else None
            if ws and tnow - ws >= 900: x["rate5"] = round(o["pct"] / ((tnow - ws) / 3600), 2)  # 1 時間あたりの %（枠の平均）
            if _num(o.get("week_pct")):
                q = _qload(QUOTA_F, {}, _quota_f_ok); x["r_week"] = _full5(q, cur) / _week_full(q, cur, _full5(q, cur))  # 5 時間枠の 1% が週の何 % か
                x.update(week_pct=o["week_pct"], week_end=o.get("week_end"), week_src=o.get("week_src"), week_partial=bool(o.get("week_partial")))
                if _num(o.get("week_end")):
                    k = datetime.datetime.fromtimestamp(round(o["week_end"] / 3600) * 3600).isoformat(timespec="minutes")
                    y = x.setdefault("weeks", {}).setdefault(k, {}); sd = q.get("week_seed_by"); sd = sd.get(cur) if isinstance(sd, dict) else None
                    cal = [round(_week_full(q, cur, _full5(q, cur))), sd.get("t") if isinstance(sd, dict) else None]  # 較正が変わったら，古い換算の最大値を残さず今の値で置き換える
                    keep = y.get("partial") == x["week_partial"] and y.get("cal") == cal and not o.get("week_live")  # 公式の値で測れた周は過去の推定の最大値を残さない
                    y.update(pct=max(o["week_pct"], y.get("pct") or 0) if keep else o["week_pct"], t=tnow, partial=x["week_partial"], cal=cal)
            of = _official_usage(cur)
            if of: x["official"] = {"t": of["t"], "pct": of.get("five_hour", (None,))[0], "week_pct": of.get("seven_day", (None,))[0]}
        book["cur"] = cur; book["t"] = tnow; jsave(f, book)
    return book


def _usage_now(x, t):
    """時刻 t の (5 時間枠 %, その解除, 週 %, その解除)．解除を過ぎた枠は 0 に戻ったとみなす．値が未取得なら None"""
    p, e, w, we = x.get("pct"), x.get("end"), x.get("week_pct"), x.get("week_end")
    if _num(e) and t >= e: p, e = 0.0, None
    if _num(we) and t >= we: w = 0.0; we += WEEK_S * (int((t - we) // WEEK_S) + 1)
    return p, e, w, we


def usage_shift(book, tnow=None, span=USAGE_SPAN_S):
    """次の担当の案：今の消費の速さが続くとして，(始まり, 終わり, アカウント, 理由) を順に並べる．アカウント None は空き待ち．
    次の担当は，使える残りのあるもののうち，週の解除までの 1 日あたりの残りが多い順（＝週の解除が近く残りの多い順）に選ぶ"""
    tnow = tnow or time.time(); A = {k: dict(x) for k, x in book["accts"].items()}; cur = book.get("cur"); out = []
    r5 = (A.get(cur) or {}).get("rate5")
    if not _num(r5) or r5 <= 0: return []
    def low(n):  # 止める値をまだ確かめていない（ログインを一度も測っていない）アカウントは，設定の中で最も低い値で安全側に見積もる
        if _quota_override_on(n): return 0.99  # 期限つきの特例の間は線で止めない
        c = CFG.get(n); return min([v for v in c.values() if _num(v) and 0 < v <= 1] if isinstance(c, dict) else [], default=0.99)
    def lim(x): return 100 * ((x["thr5"] or 0.99) if "thr5" in x else low("quota_stop")), 100 * ((x["thrw"] or 0.99) if "thrw" in x else low("quota_week_stop"))
    def score(k, t):
        p, _, w, we = _usage_now(A[k], t); l5, lw = lim(A[k])
        if not _num(w) or (p or 0) >= l5 - 5 or w >= lw - 1: return None  # 週の値が未取得のものは案に入れない
        return (lw - w) / max(((we or t + WEEK_S) - t) / 86400, 0.1)
    t = tnow
    while t < tnow + span and len(out) < 20:
        c = [k for k in A if score(k, t) is not None]
        k = cur if not out and cur in c else max(c, key=lambda z: score(z, t), default=None)
        if k is None:  # 全て上限：最も早い解除まで待つ
            es = [e for x in A.values() for e in (_usage_now(x, t)[1], _usage_now(x, t)[3] if _num(x.get("week_pct")) else None) if _num(e) and e > t]
            e = min(es, default=tnow + span); out.append((t, min(e, tnow + span), None, "どのアカウントにも残りがない")); t = e; continue
        x = A[k]; l5, lw = lim(x); rw = r5 * (x.get("r_week") or 1 / QUOTA_WEEK_R0); s = t; why = "案の範囲の終わり"
        while t < tnow + span:
            p, e, w, we = _usage_now(x, t); p = p or 0.0; e = e or t + 5 * 3600
            h5, hw = t + max(0, l5 - p) / r5 * 3600, t + max(0, lw - w) / rw * 3600
            n = min(h5, hw, e, we or float("inf"), tnow + span); d = (n - t) / 3600
            x.update(pct=p + r5 * d, end=e, week_pct=w + rw * d, week_end=we); t = n
            if n == hw: why = f"週が {lw:.0f}% に着く"; break
            if n == h5: why = f"5 時間枠が {l5:.0f}% に着く"; break
        out.append((s, t, k, why))
        if t <= s: break
    return out


def usage_page(book, tnow=None):
    """人が読む頁 usage.html を作り，パスを返す"""
    tnow = tnow or time.time(); ft = lambda t, z="未取得": datetime.datetime.fromtimestamp(t).strftime("%m/%d %H:%M") if _num(t) else z
    pc = lambda v: f"{v:.1f}%" if _num(v) else "未取得"; cur = book.get("cur"); hp = shared("usage_history.jsonl")
    name = lambda k: "空き待ち" if k is None else f"{(book['accts'].get(k) or {}).get('label') or '名は未取得'}（{k}）"
    H = ["<!DOCTYPE html><html lang='ja'><head><meta charset='utf-8'><meta http-equiv='refresh' content='60'><title>アカウントの使用状況</title>",
         "<style>body{font-family:'Yu Gothic UI',sans-serif;margin:24px;color:#222}table{border-collapse:collapse;margin:8px 0 20px}td,th{border:1px solid #ccc;padding:4px 8px;font-size:13px;vertical-align:top}"
         "th{background:#f3f3f3}.now{background:#eef6ff}.muted{color:#777;font-size:12px}</style></head><body>",
         f"<h1>アカウントの使用状況</h1><p class='muted'>更新 {ft(book.get('t'))}．この頁 {_esc(shared('usage.html'))}．履歴 {_esc(hp)}</p>",
         "<p>値はこの PC の会話の記録からの推定で，Web 版と他の PC での利用は入らない．ログインしていないアカウントは「最後に確かめた時刻」の値で，解除を過ぎた枠は 0% とみなす．</p>",
         "<h2>全アカウント</h2><table><tr><th>アカウント</th><th>5 時間枠</th><th>止める値まで</th><th>解除</th><th>週</th><th>止める値まで</th><th>週の解除</th><th>止める値（5 時間／週）</th><th>最後に確かめた時刻</th><th>公式の値（取得の時刻）</th><th>値の出どころ</th></tr>"]
    for k, x in sorted(book["accts"].items(), key=lambda z: (z[0] != cur, -(z[1].get("t") or 0))):
        p, e, w, we = _usage_now(x, tnow); l5, lw = x.get("thr5"), x.get("thrw")
        left = lambda v, l: f"{max(0, 100 * (l or 1) - v):.1f}%" if _num(v) and "thr5" in x else "未確認"
        of = x.get("official") if isinstance(x.get("official"), dict) else {}
        oft = f"5 時間枠 {pc(of.get('pct'))}／週 {pc(of.get('week_pct'))}（{ft(of.get('t'))}）" if _num(of.get("t")) else "未取得"
        src = x.get("src", "未取得") + ("．5 時間枠は較正済み" if x.get("calib") else "") + ("．週の始めからの記録が揃わず実際より小さい" if x.get("week_partial") else "") + ("．週の解除は推定" if x.get("week_src") == "推定" else "")
        H.append(f"<tr class='{'now' if k == cur else ''}'><td>{_esc(name(k))}{'<br>ログイン中' if k == cur else ''}</td><td>{pc(p)}</td><td>{left(p, l5)}</td><td>{ft(e, '解除済み' if _num(x.get('end')) else '未取得')}</td>"
                 f"<td>{pc(w)}</td><td>{left(w, lw)}</td><td>{ft(we)}</td><td>{'未確認（次のログインで決まる）' if 'thr5' not in x else (f'{100 * l5:.0f}%' if l5 else 'なし') + '／' + (f'{100 * lw:.0f}%' if lw else 'なし')}</td><td>{ft(x.get('t'))}</td><td>{_esc(oft)}</td><td>{_esc(src)}</td></tr>")
    H.append("</table><h2>シフトの案</h2>"); sh = usage_shift(book, tnow)
    if not sh: H.append("<p>今のアカウントの消費の速さがまだ測れない（枠の始まりから 15 分で出る）．</p>")
    else:
        H.append(f"<p>今の速さ（1 時間に 5 時間枠の {book['accts'][cur]['rate5']:.1f}%）が続くとした目安．更新のたびに組み直す．ログインの切り替えは人が行う．</p><table><tr><th>始まり</th><th>終わり</th><th>担当</th><th>終わる理由</th></tr>")
        H += [f"<tr><td>{ft(a)}</td><td>{ft(b)}</td><td>{_esc(name(k))}</td><td>{_esc(y)}</td></tr>" for a, b, k, y in sh]; H.append("</table>")
    H.append("<h2>週ごとの記録</h2><table><tr><th>週の解除</th><th>アカウント</th><th>使用率</th><th>最後に確かめた時刻</th></tr>")
    for wk, k, y in sorted(((wk, k, y) for k, x in book["accts"].items() for wk, y in x.get("weeks", {}).items()), key=lambda z: z[:2], reverse=True):
        H.append(f"<tr><td>{_esc(wk.replace('T', ' '))}</td><td>{_esc(name(k))}</td><td>{pc(y.get('pct'))}{'（途中から）' if y.get('partial') else ''}</td><td>{ft(y.get('t'))}</td></tr>")
    H.append("</table></body></html>"); out = shared("usage.html"); write_atomic(out, "\n".join(H)); return out


def _usage_tick(st, log):
    """監視の周期：測り直しのたびに台帳を更新し，アカウントの切り替えの時と 10 分ごとに履歴へ追記して頁を作り直す"""
    o = st.get("quota") or {}; cur = o.get("acct"); u = st.get("usage") if isinstance(st.get("usage"), dict) else {}
    if not cur or cur != acct_now() or u.get("seen") == o.get("t"): return
    tnow = time.time(); book = usage_update(st, cur, tnow); sw = u.get("acct") not in (None, cur)
    if sw or u.get("acct") is None or tnow - (u.get("t") or 0) >= float(os.environ.get("AROS_USAGE_S", "600")):
        with open(shared("usage_history.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": now(), "acct": cur, "switch_from": u.get("acct") if sw else None, **{k: o.get(k) for k in ("pct", "end", "week_pct", "week_end", "week_src", "week_partial", "used")}}, ensure_ascii=False) + "\n")
        usage_page(book, tnow); u = {"t": tnow}
        if sw: log.append(f"使用状況の書類を更新した（アカウントの切り替え）：{shared('usage.html')}")
    st["usage"] = dict(u, acct=cur, seen=o.get("t"))


# 票 23：5 時間枠の配分（12/18 ユーザー「制限にかかって止まるのが無駄．制限が解除される直前に 99% までいって，その直後に解放，継続し続ける．
# 意図的に抑えるセッションは，きれいに切れるように一旦停止する」）．消費の速さから解除の時刻の使用率を見込み，目標を越える見込みなら
# 消費の多い会話から一時停止の印を置く．門（env/ctx_guard.py）がその会話に区切りの引継ぎを書かせてから止め，枠の終わりに「続き」を送る．
PACE_DIR = os.path.join(STATE_DIR, "pace_pause")
PACE_WIN_S = 1200  # 消費の速さを測る直近の長さ
PACE_LONG_S = 3600  # 長い方の長さ．再開の直後の一時的な多消費で見込みが過大になる（12/18 21:28：枠の開始 27 分で 148%）ので，遅い方の速さを使う
PACE_MIN_S = 900  # 枠の開始からこの長さまでは速さが定まらないので配分しない
PACE_OFF = os.path.join(STATE_DIR, "pace_off.json")  # pace-off で配分の対象から外した会話
PACE_HYST = 0.10  # 早めに外すのは見込みが目標より 10% 下回るとき（置いては外すの繰り返しを防ぐ）


def _pace_target(u8):
    """目標の使用率：設定 quota_stop のアカウントはその閾値の 2% 手前（強制停止の前に区切りで止める），他は設定 pace_target（既定 0.99）"""
    thr, _ = _quota_thr(u8)
    if thr: return max(0.05, thr - 0.02)
    v = CFG.get("pace_target", 0.99)
    return float(v) if _num(v) and 0 < v <= 1 else 0.99


def _pace_week(st, cur, T, pct, full):
    """週の停止の値までの残りを 5 時間枠の使用率に直し，目標 T がそれを越えるなら下げる：この枠の中で週の停止に突き当たる見込みのとき，
    ぶつ切りの前に区切りで減らす．戻り値 (目標, 週で決まったか)"""
    o = st.get("quota") or {}; wthr, _ = _quota_thr(acct_uuid8(), "quota_week_stop"); wp = o.get("week_pct")
    if not wthr or o.get("acct") != cur or not _num(wp) or not full: return T, False
    wf = _week_full(_qload(QUOTA_F, {}, _quota_f_ok), cur, full); tw = pct + (wthr - 0.02 - wp / 100) * wf / full
    return (tw, True) if tw < T else (T, False)


def _quota_by_sid(t_from):
    """_quota_events が読んだ記録から，会話ごとの t_from 以降の重み付き消費（内部エージェントの記録は親の会話に数える）"""
    root = transcripts_root(); out = {}
    for p, c in list(_QCACHE.items()):
        try: parts = os.path.relpath(p, root).replace("\\", "/").split("/")
        except ValueError: continue
        if len(parts) < 2: continue
        sid = parts[1][:-6] if parts[1].endswith(".jsonl") else parts[1]
        sid = sid.lower()
        if not UUID_RE.match(sid): continue
        w = sum(w for t, w in c[1].values() if t >= t_from)
        if w: out[sid] = out.get(sid, 0) + w
    return out


def _prio(cwd):
    """設定 priority_themes（会話の名前の一覧）に入るテーマの会話か（12/18 ユーザー「最優先は研究」）．止めるのは最後，再開・引き継ぎは最初にする"""
    ps = CFG.get("priority_themes")
    if not isinstance(ps, list) or not cwd: return False
    try: return thread_name(root_of(cwd) or cwd) in ps
    except Exception: return False


def _pace_plan(pct, full, rem, rates, paused, T, hyst=PACE_HYST, prio=()):
    """見込み＝今の使用率＋動いている会話の速さの和×残り時間．1 周期に動かすのは 1 本だけ（12/18 ユーザー「最後はちょっとずつジョブを抜いていくが，
    なにかは続けておく」）．目標 T を越える見込みなら速い会話から 1 本止める．優先の会話は最後に選び，消費のある最後の 1 本は止めない．
    越えない見込みなら，優先の会話，遅い会話の順に，戻しても見込みが T−hyst 以下に収まる 1 本を外す．動いている会話が無ければ収まらなくても
    1 本を外す．戻り値 (止める, 外す, 見込み)"""
    run = {s: r for s, r in rates.items() if s not in paused and r > 0}
    R = sum(run.values()); proj = pct + R * rem / full
    if proj > T:
        return ([min(run, key=lambda s: (s in prio, -run[s]))] if len(run) > 1 else []), [], proj
    if paused and pct < T:
        s = min(paused, key=lambda s: (s not in prio, paused[s]))
        if not run or pct + (R + paused[s]) * rem / full <= T - hyst: return [], [s], proj
    return [], [], proj


def _pace_exempt(tnow=None):
    """配分の対象から外した会話（pace-off の記録．期限＝枠の終わり）：{sid: 記録}"""
    tnow = time.time() if tnow is None else tnow
    try: o = jload(PACE_OFF) if os.path.exists(PACE_OFF) else {}
    except (ValueError, OSError): return {}
    return {k: v for k, v in o.items() if isinstance(v, dict) and _num(v.get("until")) and v["until"] > tnow} if isinstance(o, dict) else {}


def _user_terminal():
    """会話の道具でなく，人が開いた端末から呼ばれたか：Claude Code の子の印（CLAUDECODE）が無く，標準入力が端末である"""
    try: return not os.environ.get("CLAUDECODE") and sys.stdin.isatty()
    except Exception: return False


ISSUES = os.path.join(STATE_DIR, "issues.jsonl")


def issue_add(text, sid, cwd):
    """どの会話からも，停止中でも，AROS の不具合を本体の会話へ届け出る（緊急の経路）．記録するだけで停止は解かない"""
    text = (text or "").strip()
    if len(text) < 10: raise Refuse("issue <不具合の内容（10 字以上）>")
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(ISSUES, "a", encoding="utf-8") as f: f.write(json.dumps({"id": os.urandom(4).hex(), "t": now(), "sid": sid, "cwd": cwd, "text": text[:2000]}, ensure_ascii=False) + "\n")
    return "届け出を記録した．AROS の本体の会話の要対処に出る"


def issues_open():
    """処置の記録（done）の無い届け出"""
    xs, dn = [], set()
    try: lines = open(ISSUES, encoding="utf-8").read().splitlines()
    except OSError: return []
    for ln in lines:
        try: o = json.loads(ln)
        except ValueError: continue
        if not isinstance(o, dict): continue
        if o.get("done"): dn.add(o["done"])
        elif o.get("id") and o.get("text"): xs.append(o)
    return [o for o in xs if o["id"] not in dn]


def issue_done(i, how):
    if not any(o["id"] == i for o in issues_open()): raise Refuse(f"未処置の届け出 {i} が無い")
    if len((how or "").strip()) < 5: raise Refuse("issue-done <番号> <処置（5 字以上）>")
    with open(ISSUES, "a", encoding="utf-8") as f: f.write(json.dumps({"done": i, "t": now(), "how": how.strip()}, ensure_ascii=False) + "\n")
    return f"届け出 {i} を処置済みにした"


def pace_off(who, why, caller):
    """配分の一時停止の誤りを，AROS の本体のフォルダの会話だけが理由を記録して解除する（12/18 ユーザー「この開発ジョブだけは明確に管理者．
    誤りがあれば自身でそれを解除するべき」）．解除した会話はこの枠の終わりまで配分の対象から外す．5 時間枠・週の停止（quota_stop）には触れない"""
    why = (why or "").strip()
    if len(why) < 10: raise Refuse("pace-off <会話 ID の先頭 8 字以上|all> <理由（10 字以上）>")
    home = CFG.get("home") or (HERE if IS_BODY else None); d_ = home and theme_transcript_dir(home)
    if not caller and _user_terminal(): caller = "端末"  # 緊急の経路：会話の外の，ユーザーが開いた端末（12/18 ユーザー「緊急の経路というのを常に設けておくべき」）
    elif not (caller and UUID_RE.match(str(caller).lower()) and d_ and os.path.exists(os.path.join(d_, str(caller) + ".jsonl"))):
        raise Refuse("pace-off は AROS の本体のフォルダの会話か，ユーザーが開いた端末（PowerShell など）だけが使える（呼び出し元を確かめられない場合も拒否する）")
    if who != "all" and not re.fullmatch(r"[0-9a-f-]{8,36}", who.lower()): raise Refuse("会話は ID の先頭 8 字以上か all で指定する")
    ms = [o for s, o in _pace_marks().items() if who == "all" or s.startswith(who.lower())]
    if not ms: raise Refuse("該当する一時停止の印が無い")
    ex = _pace_exempt()
    for o in ms: ex[o["sid"]] = {"until": max(o["until"], time.time() + 600), "why": why, "by": caller, "t": now()}
    jsave(PACE_OFF, ex)
    with open(os.path.join(STATE_DIR, "pace_off.log"), "a", encoding="utf-8") as f:
        for o in ms: f.write(json.dumps({"t": now(), "sid": o["sid"], "cwd": o.get("cwd"), "pct": o.get("pct"), "proj": o.get("proj"), "by": caller, "why": why}, ensure_ascii=False) + "\n")
    return f"{len(ms)} 件の解除を記録した（{'・'.join(o['sid'][:8] for o in ms)}）．門は直ちに通し，常駐の監視が次の周回で印を外して「続き」を送る．理由：{why}"


def _pace_marks():
    """一時停止の印の一覧．壊れた印は .bad へ退けるが，sid・jsonl・cwd が読めれば期限切れの印として返し，_pace_tick が外して「続き」の列へ入れる（監査 票23-低6：永久に再開されない会話を作らない）"""
    out = {}
    for p in glob.glob(os.path.join(PACE_DIR, "*.json")):
        try: raw = jload(p)
        except (ValueError, OSError): raw = None
        o = _qload(p, None, lambda o: isinstance(o.get("acct"), str) and _num(o.get("until")) and _num(o.get("t")) and isinstance(o.get("sid"), str) and _num(o.get("r") or 0))  # r の型も検査（監査 票23-低5）
        if o: out[o["sid"]] = o
        elif isinstance(raw, dict) and all(isinstance(raw.get(k), str) for k in ("sid", "jsonl", "cwd")):
            out[raw["sid"]] = {"sid": raw["sid"], "jsonl": raw["jsonl"], "cwd": raw["cwd"], "acct": acct_now() or "", "until": 0, "t": 0, "r": 0}
        else:  # JSON として壊れた印もファイル名の sid から会話の記録を引いて再開する（監査 票23再-低3）
            sid = os.path.basename(p)[:-5].lower()
            x = next((a for a in _active_latest(within_s=6 * 3600, where="一時停止の解除") if a["sid"] == sid), None) if re.fullmatch(r"[0-9a-f-]{36}", sid) else None
            if x: out[sid] = {"sid": sid, "jsonl": x["jsonl"], "cwd": x["cwd"], "acct": acct_now() or "", "until": 0, "t": 0, "r": 0}
    return out


def _pace_release(st, o, cur, log, why):
    """「続き」の列（_limit_tick）へ入れて保存した後に印を外す（監査 票23再-中2：途中の例外で再開を失わない．失敗した印は残り次の周回で再試行）．まだ動いていれば _limit_tick が記録の進みで外す"""
    live = {x["sid"] for x in _active_latest(within_s=6 * 3600, where="一時停止の解除")}  # フォルダの最新・未アーカイブ・交代で退いていない会話だけ再開する（監査 票23-中1：同じフォルダの別の会話との二重を防ぐ）
    if o.get("acct") == cur and o.get("jsonl") and o.get("cwd") and o["sid"] in live:
        st.setdefault("limits", {})[o["sid"]] = {"sid": o["sid"], "jsonl": o["jsonl"], "cwd": o["cwd"], "reset": min(time.time(), o["until"]), "kind": "pace",
                                                 "acct": cur, "n": 0, "found": now(), "found_t": time.time(), "quota": True}
        jsave(ACCT_F, st)
    for q in [os.path.join(PACE_DIR, o["sid"] + ".json")] + glob.glob(os.path.join(glob.escape(PACE_DIR), glob.escape(o["sid"]) + "*.told")):  # 門の知らせの時刻の印も消す（監査 票23-低9．内部エージェントごとの印も）
        try: os.remove(q)
        except OSError: pass
    log.append(f"5 時間枠の配分：{o['sid'][:8]} の一時停止を外した（{why}）")


def _pace_tick(st, log):
    """5 分ごと（AROS_PACE_S）に解除の時刻の使用率を見込み，会話を一時停止・再開する．枠の終わり・アカウントの切り替えで印は必ず外す．
    80% の強制停止（_quota_tick）は安全網として残し，その停止中は配分をしない"""
    tnow = time.time(); cur = acct_now()
    if not cur: return False  # アカウントが一時的に読めない（~/.claude.json の書き換えの途中など）周回は何もしない（監査 票23再-中1：全ての印を「替わった」と誤って外さない）
    marks = _pace_marks()
    ex = _pace_exempt(tnow)
    ovr = _quota_override_on("quota_stop")  # 12/22 ユーザー「全セッションフル稼働でいい。上限とか今週は完全に無視。全アカウントで。」：特例の間は配分でも止めない（目標 99% の一時停止もしない）
    for o in list(marks.values()):
        why = "アカウントが替わった" if o["acct"] != cur else "5 時間枠が解放された" if tnow >= o["until"] else "期限つきの特例（上限を無視して全て稼働）" if ovr else f"管理の会話の解除：{ex[o['sid']].get('why')}" if o["sid"] in ex else None
        if not why: continue
        try: _pace_release(st, o, cur, log, why); marks.pop(o["sid"])
        except Exception as e: log.append(f"5 時間枠の配分：{o['sid'][:8]} の外しに失敗（次の周回で再試行）：{e}")
    try: iv = float(os.environ.get("AROS_PACE_S", "300"))
    except ValueError: iv = 300.0
    if ovr or tnow - st.get("pace_t", 0) < iv or not cur or os.path.exists(QUOTA_STOP):
        if ovr: st["pace"] = {"t": now(), "override": True, "paused": sorted(marks)}
        jsave(ACCT_F, st); return
    st["pace_t"] = tnow
    pct, used, ws, we = quota_usage(st, cur, tnow)
    full = _full5(_qload(QUOTA_F, {}, _quota_f_ok), cur)
    lv = _official_live(st, cur, tnow, "five_hour", full)
    if lv: pct, we = lv; ws = we - 5 * 3600
    t_from = max(tnow - PACE_WIN_S, ws or 0)
    if not we or we <= tnow or tnow - t_from < PACE_MIN_S or we - tnow >= 5 * 3600 - 60: jsave(ACCT_F, st); return  # 枠の始めの 15 分は速さが定まらない．錨の無い推定（終わり＝今＋5 時間）では配分しない（監査 票23-低7）
    act = {x["sid"]: x for x in _active_all(within_s=600)}
    t_long = max(tnow - PACE_LONG_S, ws or 0); by, bl = _quota_by_sid(t_from), _quota_by_sid(t_long)
    rates = {s: min(by.get(s, 0) / (tnow - t_from), bl.get(s, 0) / (tnow - t_long)) for s in act if s not in marks}
    paused = {s: float(o.get("r") or 0) for s, o in marks.items()}
    T = _pace_target(acct_uuid8()); rem = we - tnow
    T, wk = _pace_week(st, cur, T, pct, full)
    prio = {s for s, x in list(act.items()) + list(marks.items()) if _prio(x.get("cwd"))}
    pause, release, proj = _pace_plan(pct, full, rem, rates, paused, T, prio=prio)
    if pause and pause[0] in ex:  # 管理の会話が解除した会話は，この枠の間は止める候補から外す
        cand = {s: r for s, r in rates.items() if s not in ex and r > 0}
        pause = [min(cand, key=lambda s: (s in prio, -cand[s]))] if cand else []
    if rem < 1800: pause = []  # 残り 30 分未満は新たに止めない：区切りの猶予（15 分）の途中で解除になりぶつ切りになる（監査 票23-中2）
    os.makedirs(PACE_DIR, exist_ok=True)
    for s in pause:
        x = act[s]
        jsave(os.path.join(PACE_DIR, s + ".json"), {"sid": s, "acct": cur, "until": we, "t": tnow, "r": rates[s], "jsonl": x["jsonl"], "cwd": x["cwd"],
                                                    "pct": round(100 * pct, 1), "proj": round(100 * proj, 1), "target": round(100 * T, 1)})
        log.append(f"5 時間枠の配分：見込み {100 * proj:.0f}%＞目標 {100 * T:.0f}%．{s[:8]}（{os.path.basename(x['cwd'])}）を区切りで一時停止する（解除 {datetime.datetime.fromtimestamp(we).strftime('%H:%M')}）")
    for s in release:
        try: _pace_release(st, marks[s], cur, log, f"見込み {100 * proj:.0f}% が目標 {100 * T:.0f}% {'を十分に下回る' if proj <= T - PACE_HYST else '以下で，動いている会話が無い'}")
        except Exception as e: log.append(f"5 時間枠の配分：{s[:8]} の外しに失敗（次の周回で再試行）：{e}"); release = [x for x in release if x != s]
    st["pace"] = {"t": now(), "week": wk, "pct": round(100 * pct, 1), "proj": round(100 * proj, 1), "target": round(100 * T, 1), "run": len(rates) - len(pause),
                  "paused": sorted((set(marks) | set(pause)) - set(release))}
    jsave(ACCT_F, st)


_FMEMO = {}
_RD = [0, None]  # 記録の読み取りの失敗の回数と最後の例外．補助の関数は失敗を既定の値で返すので，失敗を知る必要がある呼び出し元は前後の回数を比べる（監査 40-中1）
_CWD_OF = {}  # 記録のパス → 作業フォルダ（読めた時の値）．後で読めなくなった記録が，どのテーマのものかを決める（監査 40-重大2）


def _rd_err(e):
    if not isinstance(e, FileNotFoundError): _RD[0] += 1; _RD[1] = e


def _by_stat(fn):
    """記録を読む関数の結果を，更新時刻と大きさが同じ間は使い回す（12/18：変わっていない記録を毎周読み直し，メモリの逼迫の下で一覧の整理 1 回に 10 分かかり，引き継ぎが止まった）．
    読む前に印を取るので，読む間に書き足された記録は次の回に読み直す"""
    import functools

    @functools.wraps(fn)
    def w(p, *a):
        k = (fn.__name__, p) + a
        try: s_ = os.stat(p); sig = (s_.st_mtime_ns, s_.st_size)
        except OSError: _FMEMO.pop(k, None); return fn(p, *a)
        hit = _FMEMO.get(k)
        if hit and hit[0] == sig: return hit[1]
        n = _RD[0]; v = fn(p, *a)
        if _RD[0] != n: return v  # 読めなかった時の値は使い回さない：止まった会話の記録は変わらないので，読めるようになっても直らない
        if len(_FMEMO) > 20000: _FMEMO.clear()  # 溜め続けない
        _FMEMO[k] = (sig, v); return v
    return w


@_by_stat
def _rot_o(p):
    """交代票の中身（読むだけ．書き換える処理は jload で読む）．変わっていない票を開き直さない"""
    return jload(p)


@_by_stat
def _head_has(p, tag):
    """記録の冒頭 256 KB に票の番号があるか"""
    with open(p, "rb") as f: return tag.encode() in f.read(256 * 1024)


def _raise_self():
    """常駐の監視を通常の優先度にする．タスク スケジューラの既定（優先度 7）は CPU・ディスク・メモリの優先度を全て下げ，
    メモリの逼迫の下で自分のページを読み戻すだけで周回が止まる（12/18）．変えるのは自分のプロセスだけ"""
    if os.name != "nt": return False
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True); n = ctypes.WinDLL("ntdll")
    k.GetCurrentProcess.restype = ctypes.c_void_p; h = ctypes.c_void_p(k.GetCurrentProcess())
    ok_ = bool(k.SetPriorityClass(h, 0x20))  # NORMAL_PRIORITY_CLASS
    mem = ctypes.c_ulong(5); ok_ &= bool(k.SetProcessInformation(h, 0, ctypes.byref(mem), 4))  # ProcessMemoryPriority＝MEMORY_PRIORITY_NORMAL
    io = ctypes.c_ulong(2); ok_ &= n.NtSetInformationProcess(h, 33, ctypes.byref(io), 4) == 0  # ProcessIoPriority＝通常
    return ok_


_CWDS = {"f": None, "m": {}, "t": 0.0, "n": 0}  # 会話の作業フォルダの写し {記録のパス: [作成時刻 ns, 大きさ, 作業フォルダ]}．会話の一覧を作る処理だけが読み書きする（道具の呼び出しごとの門には負担を足さない）


def _cwd_sig(s_): return getattr(s_, "st_birthtime_ns", None) or s_.st_ctime_ns, s_.st_size


def _cwd_hit(p, g):
    """写しにある作業フォルダ．作成時刻が同じで縮んでいなければ，同じ記録に書き足されただけなので使える．無ければ None"""
    h = _CWDS["m"].get(p) if _CWDS["f"] else None
    if h and h[0] == g[0] and h[1] <= g[1]: _CWD_OF[p] = h[2]; return h[2]
    return None


def _cwd_ls(p, s_):
    """フォルダの一覧で得た記録 p の作業フォルダ．s_：一覧の属性．写しにあれば，記録に触れずに返す"""
    return _cwd_hit(p, _cwd_sig(s_)) or _jsonl_cwd(p)


def _cwds_sync():
    """作業フォルダの写しを，初回は読み，増えていれば書く．作業フォルダは記録の先頭で決まり変わらないので，PC の起動の直後に数百件の記録を開かずに済む（票 42）"""
    f = os.path.join(STATE_DIR, "cwd_cache.json")
    if _CWDS["f"] != f:
        try: m = {k: v for k, v in jload(f).items() if isinstance(v, list) and len(v) == 3 and all(type(x) is int for x in v[:2]) and v[2] and isinstance(v[2], str)}
        except Exception: m = {}  # 無い・壊れている：読み直す
        _CWDS.update(f=f, m=m, t=0.0, n=0)
    elif _CWDS["n"] and (_CWDS["n"] >= 20 or time.time() - _CWDS["t"] > 600):
        if len(_CWDS["m"]) > 20000: _CWDS["m"].clear()  # 溜め続けない
        try: write_atomic(f, json.dumps(_CWDS["m"], ensure_ascii=False)); _CWDS["n"] = 0
        except Exception: pass
        _CWDS["t"] = time.time()


@_by_stat
def _jsonl_cwd(p):
    if not _CWDS["f"]: return _jsonl_cwd_read(p)
    try: g = _cwd_sig(os.stat(p))
    except OSError: return _jsonl_cwd_read(p)
    h = _cwd_hit(p, g)
    if h: return h
    c = _jsonl_cwd_read(p)
    if c: _CWDS["m"][p] = [*g, c]; _CWDS["n"] += 1  # 見つからない・読めない結果は残さない
    return c


def _jsonl_cwd_read(p):
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            for i, ln in enumerate(f):
                if i > 200: break
                if '"cwd"' not in ln: continue
                try:
                    o = json.loads(ln)
                    if isinstance(o, dict) and o.get("cwd"): _CWD_OF[p] = o["cwd"]; return o["cwd"]
                except ValueError:
                    m = re.search(r'"cwd"\s*:\s*"((?:[^"\\]|\\.)*)"', ln)
                    if m: _CWD_OF[p] = json.loads('"' + m.group(1) + '"'); return _CWD_OF[p]
    except OSError as e: _rd_err(e)
    except Exception: pass
    return None


def _begun(p):
    """会話を始めた時刻：最初の発言と記録の作成（Windows）の遅い方．複製した会話は，元の会話の古い発言から始まる．読めなければ 0"""
    t = _first_t(p)
    try: return max(t, os.path.getctime(p)) if t and os.name == "nt" else t
    except OSError: return t


def _switch_time(lo, hi):
    """切り替えの時刻：ログインで書かれる ~/.claude.json の profileFetchedAt（12/24 の実測：認証ファイルの更新と 0.1 秒差，検知の 3 秒前）．
    前回の走査 lo から検知 hi の間に無ければ hi．検知の時刻を使うと，切り替えの直後に始めた会話が前のアカウントに固定される（監査 merge20261223-D3）"""
    try: t = float(_jload_safe(os.environ.get("AROS_CLAUDE_JSON") or os.path.expanduser("~/.claude.json"))["oauthAccount"]["profileFetchedAt"]) / 1000
    except (KeyError, TypeError, ValueError): return hi
    return t if lo <= t <= hi else hi


def account_scan(st, cur, since, prev=None, cut=None):
    """since 以後に書き込まれた記録を，今のアカウントで書かれたものとして記録する（会話とアカウントの対応）．
    切り替えを検知した回は，認証の更新時刻 cut より前の書き込みを前のアカウント prev のものとする"""
    m = st.setdefault("sess", {})
    for p in glob.glob(os.path.join(transcripts_root(), "*", "*.jsonl")):
        sid = os.path.basename(p)[:-6].lower()
        if not UUID_RE.match(sid): continue
        try: mt = os.path.getmtime(p)
        except OSError: continue
        if mt < since or not cur: continue
        t = min(mt, last_activity(p)); rec = m.get(sid)  # 更新時刻は発言が無くても進む（窓の終了・会計の行）ので，新しい発言がある時だけ対応を書き換える
        if rec:  # 会話は始めたアカウントでしか続けられない：切り替えの後に届いた前の要求の応答で付け替えない（査読 codex_merge20261223-5）
            if t > rec.get("t", 0): rec["t"] = t
            continue
        b0 = _begun(p)
        if prev and cut and (t < cut or 0 < b0 < cut): m[sid] = {"acct": prev, "t": t}
        elif t >= (st.get("switch_t") or 0) and not 0 < b0 < (st.get("switch_t") or 0): m[sid] = {"acct": cur, "t": t}  # 切り替えの前の発言しか無い会話は記録しない（account_targets が時刻で判定する）
    lim = time.time() - 30 * 86400
    for k in [k for k, v in m.items() if v.get("t", 0) < lim]: del m[k]


def account_targets(st, cur, switch_t, active_h=None):
    """前のアカウントで動いていた会話のうち，各フォルダで最新・アーカイブされていない・active_h 時間以内に動いたもの"""
    active_h = float(os.environ.get("AROS_ACCT_ACTIVE_H", "12")) if active_h is None else active_h
    best = {}; lim = time.time() - active_h * 3600; gone = _rot_retired()  # 担当でない会話を最新の選定の前に除く（12/16 磁気の誤送）
    pend = set(); un = _rot_undone()  # 交代票が出ている会話（pending は門の期限 1800 秒以内）は二重に出さない（監査 V11-H1）．途中の票は先に 1 回だけ集める（票ごとに集めると 1390 枚で 21 秒．監査 0.5.18 v4 の中1）
    for q, o in _rot_all():
        try:
            if o.get("status") == "accepted" and o.get("tag") not in un or _rot_inflight(o, resend_s=1800): pend.add(str(o.get("from")).lower())
        except Exception: pass
    for p in glob.glob(os.path.join(transcripts_root(), "*", "*.jsonl")):
        sid = os.path.basename(p)[:-6].lower()
        if not UUID_RE.match(sid): continue
        try: mt = os.path.getmtime(p)
        except OSError: continue
        if mt < lim or sid in gone: continue  # 古い記録は先頭を読まない（監査 V11-L3）
        if _hidden(p, sid) or _user_hid(p): continue  # 最新の選定の前に除く（12/23 灯火：窓が落ちた時に隠した会話の更新時刻が一斉に進み，担当の代わりに選ばれて捨てられた）
        mt = min(mt, last_activity(p))  # 会計の行などの書き足しで進む更新時刻でなく，最後の発言の時刻で比べる
        if mt < lim: continue
        cwd = _jsonl_cwd(p)
        if not cwd: continue
        k = os.path.normcase(os.path.abspath(cwd))
        if k not in best or mt > best[k][0]: best[k] = (mt, sid, p, cwd)
    out = []
    for k, (mt, sid, p, cwd) in best.items():
        if time.time() - mt > active_h * 3600 or not os.path.isdir(cwd): continue
        rec = st.get("sess", {}).get(sid)
        old = (rec["acct"] != cur) if rec else (mt < switch_t or 0 < _begun(p) < switch_t)  # 記録の無い会話（監視の前）は切り替えの前に書かれたものを前のアカウントとみなす
        own = st.get("own") if isinstance(st.get("own"), dict) else {}
        if old and cur and own.get(sid) == cur and not _ends_in_error(p): continue  # 列から外した後に，今のアカウントで利用者が続けている会話（_promote）．失敗の応答で止まるか，アカウントが再び替われば対象に戻る（票 46）
        if old and sid not in pend and not (_done_after(k, mt, gone=gone) and _skip_note(sid, "アカウントの切り替えの引き継ぎ")): out.append({"sid": sid, "jsonl": p, "cwd": cwd})
    return out


def account_handover(t, wait=None, why="アカウントの切り替え"):
    """1 つの会話を，そのフォルダの窓の新しい会話へ引き継ぐ．交代先の受領を wait 秒まで待つ（画面を順に使うため）"""
    import urllib.parse
    wait = float(os.environ.get("AROS_ACCT_WAIT", "240")) if wait is None else wait
    if _accepted_from(t["sid"]): return f"{t['sid'][:8]}（{t['cwd']}）：別の票で交代済み（送らない）"
    cwd = t["cwd"]; root = cwd if os.path.exists(pj_path(cwd)) else None
    try: pf, pw = _preflight(cwd, t["sid"])
    except Exception as e:  # 窓が止まっているかが分からない：3 回までは送らずに待ち，確かめ続けられなければ送る（確認の不具合で引き継ぎを永久に止めない．Codex 64-重大1）
        k = _hung_key(cwd); _PF_ERR[k] = _PF_ERR.get(k, 0) + 1; pf, pw = ("busy", "確認の例外") if _PF_ERR[k] <= 3 else ("ok", "")
        print(f"{now()} 引き継ぎの前の窓の確認で例外（{_PF_ERR[k]} 回目．{'送らずに待つ' if pf != 'ok' else '確認せずに送る'}）：{type(e).__name__}: {e}", file=sys.stderr)
    else: _PF_ERR.pop(_hung_key(cwd), None)
    if pf != "ok": return f"{t['sid'][:8]}：未成立（窓が使えない：{pw}）"  # 票を作る前に戻る：死んだ窓へ送ると 1 件 7〜8 分を失う
    tag = "A" + hashlib.sha256(f"{t['sid']}{now()}{os.getpid()}".encode()).hexdigest()[:8]
    me = os.path.join(root, ".aros", "aros.py") if root and os.path.isfile(os.path.join(root, ".aros", "aros.py")) else os.path.abspath(__file__)
    rec = {"tag": tag, "from": t["sid"], "root": root, "t": time.time(), "status": "pending", "aros": me.replace("\\", "/"), "why": why}
    ch = [c for c in [_chain_of(t)] if c]  # 監査 codex_t29re3-重大1：受領前に止まった交代先 M を引き継ぐなら，元の票 P→M を記録し，受領の時に P も退かせる
    if ch: rec["chain"] = ch
    os.makedirs(ROT_D, exist_ok=True); rp = os.path.join(ROT_D, tag + ".json")
    hit = _rot_issue(rec, rp)  # 監査 codex_t29re3-重大2：発行は _issue の錠の中で既存の票を検査してから保存する（直接保存すると同じ交代元・同じテーマの票が 2 枚になった）
    if hit: return f"{t['sid'][:8]}（{cwd}）：既存の交代票 {hit.get('tag')} が {hit.get('status')}（二枚目を送らない）"
    if root:  # 新しい会話が開始時に読む NOW から旧い会話向けの交代の節を除く（監査 1fc4955-中1）
        try: write_now(db(root), root, fresh=True)
        except Exception: pass
    def _now_back():  # 未成立：旧い会話は続く（利用制限の場合は同じアカウントで生きている）ので交代の節を NOW に戻す（監査 b62d6a6-低1）
        if root:
            try: write_now(db(root), root, fresh=False)
            except Exception: pass
    src = t["jsonl"].replace("\\", "/")
    head_ = ((f"前の会話（{t['sid'][:8]}）は Claude Code のアカウントの切り替えで続けられなくなった（会話は始めたアカウントでしか続けられない）ため，新しい会話で引き継ぐ．" if why == "アカウントの切り替え" else
              f"前の会話（{t['sid'][:8]}）は作業票が残っているのに止まっていた（交代したと判断して止まった場合も，交代先の記録がこのフォルダに無ければ交代は未成立）ため，新しい会話で引き継ぐ．keep-running の印を置き直す．" if why == "孤立したテーマの再開" else
              f"前の会話（{t['sid'][:8]}）は VS Code の本体が消えて途中で止まったため，新しい会話で引き継ぐ．背景で走らせていた処理（試験・監査・計算）は，結果のファイルと処理の有無を確かめ，途中で止まったものだけをやり直す．" if why == MG_WHY else
              f"前の会話（{t['sid'][:8]}）は利用制限で止まったため，解除の後に新しい会話で引き継ぐ．")
             + f"最初に `python -X utf8 \"{rec['aros']}\" takeover {tag}` を実行して受領する．"
             + (("現在の状況と前回の引継ぎは，このフォルダの CLAUDE.md が開始時に読み込む management/NOW.md にある（読み直さない）．" if _now_imported(root, cwd) else
                 "このフォルダの CLAUDE.md・management/NOW.md・management/HANDOFF.md の最後の項を読み，") if root else "")
             + f"前の会話の記録 {src} の末尾（最後のユーザーの発言と，最後に行っていた作業・未完了の作業）を読んで状況を復元し，確認を挟まず続きに着手する．"
             f"最後のユーザーの発言が届かずに終わっていれば，その発言への対応から始める．"
             + (f"その前に同じフォルダで止まり，まだ引き継がれていない会話の記録も在る：{'，'.join(str(a_).replace(chr(92), '/') for a_ in t['also'])}．この末尾も読み，未完了の作業を合わせて続ける．" if t.get("also") else "")
             + f"（交代票 {tag}）")
    try:
        ok_, fmsg = focus_folder(cwd)
        if not ok_:
            with locked(rp):
                r = jload(rp); r.update(status="expired", expired_t=time.time(), why=fmsg); jsave(rp, r)
            _now_back()
            return f"{t['sid'][:8]}：未成立（{fmsg}）"
        try: res = fmsg + "．" + (sidebar_send(head_, cwd, tag, t['sid']) if CFG.get("rotate_sidebar", True) else open_uri("vscode://anthropic.claude-code/open?prompt=" + urllib.parse.quote(head_)) + "．" + autosend(tag, folder=cwd))
        except Exception as e:  # 送信の失敗で票を pending のまま残さない（次の周回で積み直す）．12/16：クリップボードの時間切れ（Refuse 以外）で票が 30 分 pending に残り，再試行が止まった
            with locked(rp):
                r = jload(rp)
                if r.get("status") == "pending": r.update(status="expired", expired_t=time.time(), why=f"{type(e).__name__}: {e}"); jsave(rp, r)
            _now_back()
            return f"{t['sid'][:8]}：未成立（{e}）" if isinstance(e, Refuse) else f"{t['sid'][:8]}：失敗（{type(e).__name__}: {e}）"
    finally: gui_release()
    end = time.time() + wait
    while time.time() < end:
        r = _jload_safe(rp)
        if r.get("status") == "accepted": return f"{t['sid'][:8]}（{cwd}）：成立．{res}"
        if r.get("status") == "expired" and _accepted_from(t["sid"]): return f"{t['sid'][:8]}（{cwd}）：別の票で交代済み（新しい会話の受領は拒否された）"  # 待ち続けて監視の全段を止めない（12/18）
        time.sleep(3)
    if "記録が一度もできない" in res and not _new_transcript(cwd, rec["t"] - 5, t["sid"], tag)[0]:  # 拡張ホストの停止：打ち直しでは届かない．窓の再読み込みと送り直し（_resend_tick）に任せる（12/18 テレメトリ）
        with locked(rp):
            r = jload(rp)
            if r.get("status") == "pending":
                r.update(status="expired", expired_t=time.time(), why=f"受領なし（{res}）", resend={"prompt": head_, "folder": cwd, "t": time.time()}); jsave(rp, r)
        if r.get("status") == "accepted": return f"{t['sid'][:8]}（{cwd}）：成立．{res}"
        _now_back()
        return f"{t['sid'][:8]}（{cwd}）：{wait:.0f} 秒以内に受領なし（窓を再読み込みして送り直す）．{res}"
    return f"{t['sid'][:8]}（{cwd}）：{wait:.0f} 秒以内に受領なし（票は pending のまま．遅れて受領すれば成立）．{res}"


# ---------- スレッドの名前と一覧の整理（12/15 ユーザー「名前の適切な改名（AROS開発，研究，ライト，EMS開発などと明瞭な名前に）が
# できていない問題を全スレッドで解決して．アーカイブ問題も」「全スレッドの最新のみの表示，それ以外のアーカイブ．常に維持する」） ----------
# 原因 1：交代で新しい会話ができるたびに，拡張の自動の題（ai-title：「続きの作業」など）になり，手で付けた名前が引き継がれなかった．
# 原因 2：拡張は archived.json の時刻より後に記録へ書き込みがあると再び一覧に出す．Claude Code は会話を閉じる・再読込のときに会計の行
#   （cost-state など）を書き足すため，アーカイブした会話が一覧に戻った．また交代の前からある古い会話は一度もアーカイブされていなかった．
# 対策：常駐の監視（account-watch）が毎分，各テーマの記録の置き場所を見て，最新の会話にテーマの名前を付け，それ以外の静止した会話を
#   アーカイブし直す（LLM を使わない）．動いている会話の名前は門（ctx_guard.ensure_title）が PreToolUse の度に保つ．
TITLE_TAIL = 48 * 1024
TIDY_IDLE = _first_num(1800.0, AROS_TIDY_IDLE=os.environ.get("AROS_TIDY_IDLE"))  # 最新でない会話は，最後の発言からこの秒数だけ止まればアーカイブする
DEFAULT_NAMES = {"AROS": "AROS開発"}


def thread_name(root):
    pj = jload(pj_path(root)); nm = pj.get("thread_name")
    if nm: return nm
    t = re.sub(r"[（(].*?[）)]", "", pj.get("title") or os.path.basename(root)).strip()
    return DEFAULT_NAMES.get(os.path.basename(os.path.abspath(root)), t[:16] or os.path.basename(root))


def _slug(root): return re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(root)).lower()


def theme_transcript_dir(root):
    """Claude Code の記録の置き場所（作業フォルダの英数字以外を - に置き換えた名前．大文字小文字は区別しない）"""
    want = _slug(root)
    try:
        for d in os.listdir(transcripts_root()):
            if d.lower() == want: return os.path.join(transcripts_root(), d)
    except OSError as e: _rd_err(e)
    return None


def _tail(p, n=TITLE_TAIL):
    with open(p, "rb") as f:
        f.seek(0, 2); z = f.tell(); f.seek(max(0, z - n)); return f.read()


@_by_stat
def _last_talk(p):
    """最後の利用者・応答の発言の時刻（会計の行などの書き足しは数えない）．見つからなければ None"""
    try:
        for ln in reversed(_tail(p, 512 * 1024).split(b"\n")):
            if b'"user"' not in ln and b'"assistant"' not in ln: continue
            try:  # 本文・道具の入力にも type や timestamp が現れるので，行を解析して最上位の値だけを読む（査読 codex_merge20261223-1）
                o = json.loads(ln)
                if o.get("type") in ("user", "assistant"): return datetime.datetime.fromisoformat(str(o["timestamp"]).replace("Z", "+00:00")).timestamp()
            except (ValueError, KeyError, AttributeError): continue
    except OSError as e: _rd_err(e)
    return None


def last_activity(p):
    """最後の発言の時刻．見つからなければ更新時刻"""
    t = _last_talk(p)
    if t is not None: return t
    try: return os.path.getmtime(p)
    except OSError: return 0.0


def _act_t(p):
    """会話の新しさを比べる時刻：更新時刻と最後の発言の時刻の早い方（更新時刻は窓の終了・会計の行で発言が無くても進む）．記録が無ければ OSError"""
    return min(os.path.getmtime(p), last_activity(p))


def _only_notices(p, at, need=1):
    """at より後の利用者の行が，背景の処理の完了通知（<task-notification>）と道具の結果・仕組みの行だけか．読んだ範囲が at まで届かない・読めない行がある時は False（開き直したとみなす側へ倒す）．need：要る通知の数（0 なら，隠した時に作成中だった応答が後から付いただけでも True）"""
    n = 0
    try: L = _tail(p, 512 * 1024).split(b"\n")
    except OSError as e: _rd_err(e); return False
    for ln in reversed(L):
        if b'"user"' not in ln and b'"assistant"' not in ln and b'"queued_command"' not in ln: continue
        try:
            o = json.loads(ln); a = o.get("attachment") if o.get("type") == "attachment" else None; a = a if isinstance(a, dict) and a.get("type") == "queued_command" else None  # 応答中に送られた発言は user の行にならず，ここに残る
            if o.get("type") not in ("user", "assistant") and not a: continue
            t = datetime.datetime.fromisoformat(str(o["timestamp"]).replace("Z", "+00:00")).timestamp()
            if t <= at + 1: return n >= need
            if o["type"] == "assistant" or o.get("isMeta") is True: continue
            u = o.get("toolUseResult")
            if isinstance(u, dict) and ("answers" in u or "plan" in u): return False  # 質問への回答・計画の承認は利用者の操作（監査 72-6）
            c = a["prompt"] if a else o["message"]["content"]; c = [{"type": "text", "text": c}] if isinstance(c, str) else c
            for b in c:
                if b.get("type") == "tool_result": continue
                if b.get("type") != "text" or not b["text"].lstrip().startswith("<task-notification>"): return False
                n += 1
        except (ValueError, KeyError, AttributeError, TypeError): return False
    return False


def _hidden(p, sid=None, unknown=True, notices=False):
    """一覧から隠した会話か．隠した後に発言があれば，利用者が開き直して使っているので隠れていない（監査 merge20261223-3・7）．
    会計の行だけが進んだ会話は隠れたまま（12/23 EMS・灯火）．発言を読み取れない時は，unknown=True なら隠れている，False なら更新時刻で決める．
    notices=True：隠した後に完了通知へ応答しただけなら隠れたまま（退いた会話の処理の終了の判定だけで使う．最新の選定で使うと，通知への応答を「済ませた」と数えて，止まった別の会話の再開を消す）"""
    at = _archived_at(os.path.dirname(p), sid or os.path.basename(p)[:-6].lower())
    if at is None: return False
    t = _last_talk(p)
    if t is None:
        if unknown: return True
        t = os.path.getmtime(p)
    return t <= at + 1 or notices and _only_notices(p, at)  # （12/28 研究の 2 会話）


def _archived_at(sdir, sid):
    try:
        a = jload(os.path.join(sdir, sid, "archived.json"))
        if not a.get("archived"): return None
        return datetime.datetime.fromisoformat(str(a["at"]).replace("Z", "+00:00")).timestamp()
    except Exception: return None


def _archived_by_tidy(sdir, sid):
    try: return jload(os.path.join(sdir, sid, "archived.json")).get("by") == "aros-tidy"
    except Exception: return False


def orphan_themes(roots=None):
    """直近（AROS_ACCT_ACTIVE_H 時間）に動いたのに担当の会話が一覧に無いテーマ：残るのが交代で退いた会話だけか，担当がアーカイブ済み．{名前: 説明}"""
    if roots is None: roots = [t["path"] for t in sdb().execute("select path from themes")]
    out = {}; tnow = time.time(); gone = _rot_retired(); keep_h = float(os.environ.get("AROS_ACCT_ACTIVE_H", "12")) * 3600
    for root in roots:
        sdir = theme_transcript_dir(root)
        if not sdir or not os.path.exists(pj_path(root)) or jload(pj_path(root)).get("state") == "paused": continue
        ss = []
        for p in glob.glob(os.path.join(sdir, "*.jsonl")):
            sid = os.path.basename(p)[:-6].lower()
            if not UUID_RE.match(sid): continue
            try: mt = os.path.getmtime(p)
            except OSError: continue
            if tnow - mt < keep_h: ss.append((mt, sid))
        if not ss: continue
        own = [(mt, sid) for mt, sid in ss if sid not in gone]
        if not own: out[thread_name(root)] = "直近に動いた会話が全て交代で退いており，担当の会話が無い"
        elif all((_archived_at(sdir, sid) or 0) + 1 >= mt for mt, sid in own): out[thread_name(root)] = f"担当の会話 {max(own)[1][:8]} がアーカイブ済み"
    return out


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
    for q, o in _rot_all():
        try:
            if _rot_inflight(o, tnow): pend.add(str(o.get("from")).lower())
        except Exception: pass
    gone = _rot_retired(); keep_h = float(os.environ.get("AROS_ACCT_ACTIVE_H", "12")) * 3600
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
        ss.sort(key=lambda x: (x[2] not in gone, x), reverse=True)  # 担当を終えた会話は，後から通知が届いても最新とみなさない（12/18 ライト：受領済みの交代先をアーカイブし，再開から漏れた）
        la0, mt0, sid0, p0 = ss[0]
        a0 = _archived_at(sdir, sid0)
        if a0 is not None and mt0 <= a0 + 1 and sid0 not in gone and sid0 not in pend and tnow - la0 < keep_h and _archived_by_tidy(sdir, sid0):  # 担当の会話をこの整理が誤ってアーカイブした：印を退けて一覧へ戻す（12/18 研究）．利用者のアーカイブには触れない
            if not dry: ap = os.path.join(sdir, sid0, "archived.json"); os.replace(ap, ap + ".undone")
            out.append(f"{nm}：担当の会話 {sid0[:8]} の誤ったアーカイブを戻した"); a0 = None
        if tnow - mt0 >= 60 and not (a0 is not None and mt0 <= a0 + 1):  # アーカイブ済みの会話に書けば一覧に戻るので書かない  # 動いている会話は門が名前を保つ．外からは書き込みの止まった記録にだけ書く（行の混線を防ぐ）
            key = ('"customTitle":' + json.dumps(nm, ensure_ascii=False)).encode("utf-8")
            if (key not in _tail(p0)) if dry else name_session(p0, nm, sid0): out.append(f"{nm}：最新 {sid0[:8]} に名前を付けた")
        for la, mt, sid, p in ss[1:]:
            at = _archived_at(sdir, sid)
            if at is not None and mt <= at + 1: continue  # アーカイブ済み
            if sid in pend or tnow - la < idle or tnow - mt < 180: continue
            if sid not in gone and (limit_state(p) or (0,))[0] > tnow - keep_h: continue  # 利用制限で止まり再開を待つ会話（受領の前の交代先を含む）
            if not dry:
                os.makedirs(os.path.join(sdir, sid), exist_ok=True)
                ap = os.path.join(sdir, sid, "archived.json"); a_ = {k_: v_ for k_, v_ in jload(ap).items() if k_ != "by"} if _user_hid(p) else {"by": "aros-tidy"}  # 利用者が隠した会話は，会計の行で時刻が進んでも利用者の印のままにする（監査 7-中1）
                jsave(ap, dict(a_, archived=True, at=datetime.datetime.now().astimezone().isoformat(timespec="milliseconds")))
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
            if st_ != 0 and _rdp_incoming(): return False  # 利用者の接続の途中：付け替えると接続を奪う．次の周回で見直す
            if st_ != 0: return _secure_screen(sid.value, f"切断（状態 {st_}）") if _tscon_ok() else False  # 0＝WTSActive 以外（切断 4 など）．票 21：管理者の監視はコンソールへ付け替えて画面を確保する
        h = u.OpenInputDesktop(0, False, 0x0100)
        if not h: return False
        nm = ctypes.create_unicode_buffer(256); ok = u.GetUserObjectInformationW(h, 2, nm, 512, ctypes.byref(n)); u.CloseDesktop(h)
        if not (bool(ok) and nm.value.lower() == "default"): return False
        if not screen_rendering():  # 票 21：RDP のクライアントの最小化は WTSActive のまま描画が止まり，自動の入力が届かない（12/17 ユーザーの検証で判明）
            return _secure_screen(sid.value, "描画の停止（クライアントの最小化）") if _tscon_ok() else False
        return True
    except Exception: return True  # 判定できなければ従来どおり試す


_RDP_SEEN = {}  # 3389 番の接続（相手の番地と番号）→ 最初に見た時刻
_RDP_LOG_T = [0.0]


def _rdp_incoming():
    """RDP の接続を受けている最中か（3389 番に確立した TCP がある）．切断から再接続の成立までも状態は「切断」のままで，負荷が高いと約 30 秒続く（12/30 23:57）．
    この間に tscon でコンソールへ付け替えると，利用者の接続を奪う．調べられなければ従来どおり付け替える．
    同じ接続が 5 分を超えて残るのは途中ではない（別の利用者の画面・接続だけを保つ端末）ので数えない：交代が永久に止まる（監査 12/31-中1）．見送りは 10 分に 1 回まで記録する"""
    v = os.environ.get("AROS_RDP_INCOMING")
    if v: return v == "1"
    try:
        import psutil
        t = time.time(); cur = {tuple(c.raddr or ()) for c in psutil.net_connections(kind="tcp") if c.status == "ESTABLISHED" and c.laddr and c.laddr.port == 3389}
        for k in set(_RDP_SEEN) - cur: del _RDP_SEEN[k]
        new = [k for k in cur if t - _RDP_SEEN.setdefault(k, t) < 300]
        if new and t - _RDP_LOG_T[0] >= 600: _RDP_LOG_T[0] = t; _tscon_log("付け替えを見送った：RDP の接続の途中（3389 番に確立した TCP がある）")
        return bool(new)
    except Exception: return False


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
MEM_F = os.path.join(STATE_DIR, "mem.json")
MEM_S = 20  # 余裕の記録の間隔（秒．設計値：読む側の期限 180 秒の 1/9）
_MEM_TH = None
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
    w0 = time.time(); now_t = w0 if now_t is None else now_t
    # interval=None は前回の値をスレッドごとに持つ．見張りは毎回新しい糸で走るので差がほぼ 0 秒になり，CPU 100 % でも半分が「0 %」になった（12/31 実測 20 回中 11 回）．背景の糸なので 3 秒待って測る
    cpu = psutil.cpu_percent(interval=float(os.environ.get("AROS_CPU_SAMPLE_S", "3"))); vm = psutil.virtual_memory(); cf = commit_free_gb()
    r = _RES  # 状態はプロセス内に持つ（st は周回ごとにファイルから読み直され，連続回数が残らない）
    was = r.get("cpu_p", False)
    r["hot"] = r.get("hot", 0) + 1 if cpu >= float(os.environ.get("AROS_CPU_HOT", "90")) else 0
    r["cool"] = r.get("cool", 0) + 1 if cpu < float(os.environ.get("AROS_CPU_COOL", "75")) else 0
    cpu_p = (r["hot"] >= 2) if not was else not (r["cool"] >= 2)  # ヒステリシス：入るのは 90 % 以上 2 回，出るのは 75 % 未満 2 回（監査 V19-M1）
    mem_p = (cf is not None and cf < MIN_COMMIT_GB) or vm.percent >= float(os.environ.get("AROS_MEM_HOT", "92"))
    since = now_t - r.get("scan_t", -1e9)
    # 利用者が離れている間（既定 10 分入力なし）は，逼迫していても下げる前の優先度へ戻す：通常の優先度の常駐（Defender・OneDrive）が CPU を埋め続けると，それより低い処理は何十分も全く進まない（12/27：試験が 20 分で CPU 0.9 秒）．
    # 「通常より下」に留めても通常の処理には常に負けるので効かない．入力が戻れば最短間隔を待たずに下げる．入力の時刻を読めなければ操作中とみなす
    away = os.name == "nt" and cpu_p and _idle_sec() >= float(os.environ.get("AROS_RES_AWAY_S", "600")); back = r.get("away", False) and not away
    flip = cpu_p != was or mem_p != r.get("mem_p", False) or away != r.get("away", False)
    if since < float(os.environ.get("AROS_RES_SCAN_S", "60")) and not (flip and (back or since >= float(os.environ.get("AROS_RES_MIN_S", "20")))): return  # 反転でも最短間隔は空ける（利用者が戻った時を除く）
    r["scan_t"] = now_t
    W = os.name == "nt"
    want = (0 if away else 2 if cpu_p else 1) if W else (19 if cpu_p else 10)
    me = os.getpid(); n = 0; seen = set()
    info = {}  # 全プロセスを 1 回だけ走査して親子の対応を作る（会話ごとに children(recursive) を呼ぶと 1 回 22 秒かかった．12/16）
    pm = _ppid_map()
    for p in psutil.process_iter(["pid", "name"]):
        if p.info["pid"] in pm: info[p.info["pid"]] = (pm[p.info["pid"]], (p.info["name"] or "").lower(), p)  # 表の後に生まれた処理は次の走査で扱う
    ctc = {}
    def ctime(pid):  # 作成時刻は辿った鎖の上だけで取る（全件で取ると重い）
        if pid not in ctc:
            try: ctc[pid] = info[pid][2].create_time()
            except Exception: ctc[pid] = None
        return ctc[pid]
    def cpu_s(c):
        """累計の CPU 時間（秒）．読めなければ None"""
        try: ct_ = c.cpu_times(); return ct_.user + ct_.system
        except Exception: return None
    def parent(pid):
        """親の (pid, 作成時刻)．親が終わっていれば，扱っていた記録（前の走査までに見た親）から探す．分からなければ None"""
        pp, tc = info[pid][0], ctime(pid)
        if tc is None: return None
        if pp in info:
            tp = ctime(pp)
            if tp is None or tp <= tc + 1: return tp and (pp, tp)  # 親が子より後にできていれば PID の再利用（例：Outlook の親の PID を後の claude が再利用）
        return max((k for k in mine if k[0] == pp and k[1] is not None and k[1] <= tc + 1), key=lambda k: k[1], default=None)
    def under_claude(pid):
        """会話の子孫なら，命令 1 つの木の根（会話の直下の子）の (pid, 作成時刻)．そうでなければ None．根が終わっても，残った処理の木は元の根のまま変えない（Codex 58-重大1・中1）．
        途中の親が終わっていても，扱ったことのある処理とその子は扱い続ける：起動元のシェルだけが先に終わると，下げたまま二度と戻らなかった（Codex 57-重大1）"""
        k, hop, got = pid, 0, False
        while k in info and hop < 64:  # 作成時刻を取る前に，名前と PID だけで無関係なものを除く
            if k in mpid or info[k][1] in ("claude.exe", "claude"): got = True; break
            k, hop = info[k][0], hop + 1
        if not got and k not in mpid: return None
        x, top = pid, None
        for _ in range(64):
            kx = (x, ctime(x)); top = home.get(kx) or (kx if kx in mine else top); p = parent(x)
            if p is None: return top
            if p[0] not in info or ctime(p[0]) != p[1]: return home.get(p) or top or kx  # 親は終わったが，扱っていた
            if info[p[0]][1] in ("claude.exe", "claude"): return (x, ctime(x))
            if info[p[0]][1] in RES_KEEP: return None  # 利用者のアプリ（VS Code・ブラウザ等）の子孫は触らない（監査 V22-M5）
            x = p[0]
        return top
    if "mine" not in r:  # 再起動しても下げる前の値を失わない（監査 V22-H1：失うと下げたものを「意図したアイドル」と誤認する）
        try: r["mine"] = {tuple(json.loads(k)): v for k, v in (jload(RES_F + ".mine") or {}).items()}
        except Exception: r["mine"] = {}
        r["fresh"] = set(r["mine"]); r["saved"] = set(r["mine"])  # 読み直した記録は，前の監視が保存の前に終わっていることがある．実際の段と 1 回ずつ照らす（Codex 53-重大1）
    mine = r["mine"]  # (pid, 作成時刻) → [下げる前の段（触らない印は None）, 今の段]
    base = 1 if W else 10
    # 重さは 1 本ごとでなく命令の木ごとに合算する：短い子が次々に替わる並列の試験・ビルドも重い計算と数える（監査 merge20261223-6）．終わった子の分は最後に見た値を足し込む．
    # 12/23：全ての子をアイドルへ下げたので，常駐（OneDrive・Defender 等）が CPU を埋めている間，受領（takeover）などの短い命令まで何分も動けなかった．短い命令は自分だけの木なので軽いまま
    if "trees" not in r:  # 監視の再起動で合計を失うと，短い子が入れ替わる重い木を通常へ戻す（査読 codex_merge20261223-7）
        try:
            L_ = jload(RES_F + ".trees"); r["trees"] = {tuple(k): [a, {tuple(x): y for x, y in m}, n] for k, a, m, n, *_ in L_}; r["ghost"] = {tuple(x) for o in L_ for x in (o[4] if len(o) > 4 else [])}  # 数え済みの印も戻す：失うと，終わった子を二重に数える（監査 59-軽1）
        except Exception: r["trees"] = {}
    kids_ = {}; T = r["trees"]; cur_ = {}; mpid = {k[0] for k in mine}; home = {k: tk for tk, v in T.items() for k in v[1]}  # home：前の走査までに見た処理 → 木の根
    for pid, (pp, nm, c) in info.items():
        top_ = under_claude(pid) if pid != me and nm not in RES_KEEP else None
        if top_: kids_[pid] = top_; cur_.setdefault(kids_[pid], {})[(pid, ctime(pid))] = cpu_s(c)
    gh_ = r.get("ghost", set()); r["ghost"] = set()  # 前の走査で終わったと数えた処理．もう 1 回の走査まで 0 秒の構成員として残す：直前に生まれて親子の表に載らなかった子が，次の走査で木を辿れる（Codex 58-重大2）
    for tk in set(T) | set(cur_):
        m_ = cur_.get(tk, {}); old_ = T.get(tk) or [0.0, {}, 0]
        gone_ = {k: v or 0 for k, v in old_[1].items() if k not in m_ and k not in gh_}
        if not m_ and not gone_: del T[tk]; continue
        r["ghost"] |= set(gone_)
        T[tk] = [old_[0] + sum(gone_.values()), {**m_, **dict.fromkeys(gone_, 0.0)}, (old_[2] if len(old_) > 2 else 0) + len(gone_)]  # 3 つ目：走査で見えた後に終わった子の数
    hs_ = float(os.environ.get("AROS_RES_HEAVY_S", "60")); clock = lambda: now_t + time.time() - w0
    def depth(pid):
        k = 0
        while pid in kids_ and k < 64:
            p, k = parent(pid), k + 1
            if p is None or p[0] not in info or ctime(p[0]) != p[1]: break  # 終わった親の PID を子孫が再利用していても回り続けない
            pid = p[0]
        return k
    def born_at(pe, t):
        """時刻 t に親が居た段の集合．pe[3] は変更の履歴［変える前の段，変える直前の時刻，変えた直後の時刻］．変更の最中は前後の両方"""
        s, lo = set(), float("-inf")
        for b, t1, t2 in pe[3] if len(pe) > 3 else []:
            if lo - 0.02 <= t <= (t1 + 1 if t2 is None else t2): s.add(b)  # t2 が無いのは，変えた直後に監視が終わった記録（予定の保存から変更までは 1 秒以内）
            lo = t1  # 作成時刻は時計の刻み（最大 16 ミリ秒）だけ実際より早く記録され，遅くはならない：許すのは早い側だけ
        return s | ({pe[1]} if t >= lo - 0.02 else set())
    def plan(e, lv):
        """段を lv へ変える予定を記録する（先に保存し，変えた後に終わりの時刻を入れる）．履歴は 8 件まで．それより前は，居た段が不明（None）とする（Codex 53-重大2）"""
        if len(e) > 2:
            h = (e[3] if len(e) > 3 else []) + [[e[1], clock(), None]]
            if len(h) > 8: h = h[-8:]; h[0] = [None, h[0][1], h[0][2]]
            e[3:] = [h]
        e[1] = lv
    todo = []
    for pid in sorted(kids_, key=depth):  # 親を先に見る：子が先だと，親の元の値が分からない．作成時刻は同じことがあるので深さで並べる（Codex 51-重大3・52-重大5）
        pp, nm, c = info[pid]
        key = (pid, ctime(pid)); seen.add(key); t_ = T[kids_[pid]]
        try:
            e = mine.get(key)
            if e is None:
                lv = _res_level(c.nice(), W)
                if lv is None or (not W and lv < 0): mine[key] = [None, None]; continue  # 高い優先度を意図して付けたものは触らない
                pe = mine.get(parent(pid))
                known = bool(pe) and pe[1] is not None; plv = None
                if not known and pp in info and info[pp][1] not in ("claude.exe", "claude"):
                    try: plv = _res_level(info[pp][2].nice(), W)
                    except Exception: plv = None
                e0 = lv if (lv <= base or plv is None or lv > plv) else base  # 親から継いだ低さ（逼迫中に生まれた子）は意図でない：戻す上限は通常より下（監査 V22-H1）
                if known: e0 = pe[0] if lv in born_at(pe, key[1]) else lv  # 生まれた時の親の段と同じなら継いだもの：元の値は親の元の値．違えば自分で選んだもの（自己監査 51・Codex 52-重大2〜4）
                e = mine[key] = [e0, lv, 0]
            elif key in r.get("fresh", ()):
                lv = _res_level(c.nice(), W); r["fresh"].discard(key)
                if e[0] is not None and lv is not None and lv != e[1]:
                    if len(e) > 3 and e[3] and e[3][-1][2] is None and e[3][-1][0] == lv: e[3].pop()  # 予定だけで終わり，変わっていない
                    elif len(e) > 2: e[3:] = [[[None, clock(), clock()]]]  # いつ変わったか分からない：これより前に居た段は全て不明とする（Codex 54-重大1）
                    e[1] = lv
            if e[0] is None: continue
            hv = t_[1][key] is None or t_[2] >= RES_CHURN or t_[0] + sum(v or 0 for v in t_[1].values()) >= hs_  # 読めないものは従来どおり下げる
            if len(e) < 3:  # 0.5.9 までの記録：最初に見た時に I/O を低にしていた．軽いものは通常へ戻す（監査 merge20261223-6）
                try:
                    if not hv and W and hasattr(psutil, "IOPRIO_LOW") and c.ionice() == psutil.IOPRIO_LOW: c.ionice(psutil.IOPRIO_NORMAL)
                    e.append(0)
                except Exception: pass  # 失敗は次の走査で再び試す（査読 codex_merge20261223-8）
            if hv and not (len(e) > 2 and e[2]):  # I/O は重いと分かった時に 1 回だけ下げる
                if W and hasattr(psutil, "IOPRIO_LOW"):
                    try:
                        if c.ionice() == psutil.IOPRIO_NORMAL: c.ionice(psutil.IOPRIO_LOW)
                        e[2:3] = [1]
                    except Exception: pass  # I/O の失敗で優先度の調整を諦めない（監査 V22-H2）
            d = max(e[0], want) if hv else e[0]  # 下げる前より高くはしない（意図したアイドルを上げない）
            if d != e[1]: todo.append((key, c, e, d))
        except Exception: continue  # 一時的な失敗は次の走査で再び試す（永久に対象外にしない．監査 V22-H2）
    dead_ = {k for k in mine if k not in seen and not (k[0] in info and ctime(k[0]) in (None, k[1]))}  # 終わったプロセス（生きているものは，一時的に確かめられなくても元の値を残す）
    for k in dead_ & r.get("dead", set()): del mine[k]  # 2 回続けて居なければ忘れる：1 回目は，直前に生まれた子が次の走査で親の元の値を知るために残す（Codex 58-重大2）
    r["dead"] = dead_
    def keep():
        try: jsave(RES_F + ".mine", {json.dumps(list(k)): v for k, v in mine.items()}); r["saved"] = set(mine); return True
        except Exception: return False
    undo = {k: (e[1], e[3:]) for k, c, e, d in todo}
    for k, c, e, d in todo: plan(e, d)
    kept = not todo or keep()  # 下げる前の値と変更の予定を，変える前に保存する：途中で監視が終わっても失わない（Codex 51-重大5・53-重大1・55-重大2）
    if not kept and not r.get("keep_ng"): log.append("優先度の元の値を保存できないので，保存できるまで，新しく見た会話の子のプロセスの優先度を変えない")
    r["keep_ng"] = not kept
    for k, c, e, d in todo:
        try:
            if k not in r["saved"]: raise OSError("元の値が未保存")  # 元の値を失うと，再起動の後に戻せない．保存済みのものは保存に失敗した回も変える（Codex 54-重大2・55-重大1）
            t1 = clock(); c.nice(_res_value(d, W)); n += 1
            if len(e) > 3: e[3][-1][1:] = [t1, clock()]  # 予定の時刻でなく，実際に変えた前後の時刻（Codex 56-重大1）
        except Exception: e[1], e[3:] = undo[k]  # 次の走査で再び試す
    try: jsave(RES_F + ".trees", [[list(k), v[0], [[list(x), y] for x, y in v[1].items()], v[2], [list(x) for x in v[1] if x in r["ghost"]]] for k, v in T.items()])
    except Exception: pass
    keep()
    if mem_p and not r.get("mem_p"):
        top = []
        for p in psutil.process_iter(["name", "memory_info"]):
            try: top.append(((p.info["name"] or "?"), p.info["memory_info"].private if W and hasattr(p.info["memory_info"], "private") else p.info["memory_info"].rss))
            except Exception: pass
        agg = {}
        for k, v in top: agg[k] = agg.get(k, 0) + v
        tops = "，".join(f"{k} {v / 2 ** 30:.1f} GB" for k, v in sorted(agg.items(), key=lambda x: -x[1])[:4])
        log.append(f"メモリの逼迫（コミットの余裕 {cf if cf is None else round(cf, 1)} GB，物理 {vm.percent:.0f} %）：{tops}"); r["mem_top"] = tops
    if cpu_p != was: log.append(f"CPU の逼迫{'が解けた：会話の子のプロセスを通常より下の優先度にした（元がそれより低いものは元の値）' if not cpu_p else '：利用者の入力が無いので，会話の子のプロセスは元の優先度にした' if away else '：会話の子のプロセスをアイドルの優先度へ下げた'}（{cpu:.0f} %）")
    if cpu_p and was and away != r.get("away", False): log.append("CPU の逼迫の間：" + ("利用者の入力が無いので，会話の子のプロセスを下げる前の優先度へ戻した" if away else "利用者の入力が戻ったので，会話の子のプロセスをアイドルの優先度へ下げた"))
    r.update(cpu_p=cpu_p, mem_p=mem_p, away=away)
    try: jsave(RES_F, {"t": now(), "cpu_pct": cpu, "mem_pct": vm.percent, "commit_free_gb": None if cf is None else round(cf, 2), "min_commit_gb": MIN_COMMIT_GB,
                       "cpu_pressure": cpu_p, "user_away": away, "mem_pressure": mem_p, "lowered_now": n, "children": len(seen), "mem_top": r.get("mem_top") if mem_p else None,
                       "scan_s": round(time.time() - (now_t if now_t > 1e9 else time.time()), 1), "error": r.get("error")})
    except Exception: pass


SEARCH_EXE = {"grep.exe", "egrep.exe", "fgrep.exe", "rg.exe", "find.exe", "findstr.exe", "sed.exe", "awk.exe", "gawk.exe", "sort.exe", "grep", "rg", "find", "sed", "awk", "gawk", "sort"}
_SEARCH = {"t": -1e9, "v": ""}


def big_searches(procs=None, tnow=None, min_mb=500.0, age_s=120.0):
    """長く動き大きなメモリを持つ検索の一覧の文（無ければ空）．2027-01-01：時間切れで止めた検索の grep 2 本が残り，巨大な 1 行の JSON で 3.8 GB を持って余裕を 6.1 GB へ落とした（票 60）．
    親が居ないことは条件にしない：Git Bash の子は正常でも親の番号が消えた処理を指す（実測 5 本中 4 本）．見つけるだけで終わらせない"""
    import psutil
    tnow = time.time() if tnow is None else tnow; o = []
    for p in psutil.process_iter(["name"]) if procs is None else procs:
        n = (p.info["name"] or "").lower()
        if n not in SEARCH_EXE: continue
        try: m = p.memory_info(); mb = getattr(m, "private", m.rss) / 2 ** 20; ct = p.create_time()
        except (psutil.Error, OSError): continue
        if mb >= min_mb and tnow - ct >= age_s: o.append((mb, f"{n.removesuffix('.exe')} PID {p.pid}（{mb / 1024:.1f} GB，{datetime.datetime.fromtimestamp(ct):%H:%M} 開始）"))
    return "，".join(x[1] for x in sorted(o, reverse=True)[:5])


def _mem_save():
    """コミットの余裕だけを測って書く．測れなければ null（古い値を今の値に見せない）．逼迫中は，大きなメモリを持つ検索を 1 分に 1 回数えて添える"""
    try: g = commit_free_gb()
    except Exception: g = None
    s = ""
    if g is not None and g < 2 * MIN_COMMIT_GB:
        if time.time() - _SEARCH["t"] >= 60:
            _SEARCH["t"] = time.time()
            try: _SEARCH["v"] = big_searches()
            except Exception: _SEARCH["v"] = ""  # 余裕の記録を止めない
        s = _SEARCH["v"]
    ths = []  # 停止フックが「wait: mem」を通してよいテーマ：監視が後で起こせるものだけ（監査 3-中1）
    try: L = [r["path"] for r in sdb().execute("select path from themes")]
    except Exception: L = []
    for r in L:
        try:
            if os.path.exists(pj_path(r)) and jload(pj_path(r)).get("state", "active") == "active": ths.append(r)
        except Exception: continue  # 1 テーマの破損で，他のテーマの待ちを拒否させない（監査 4-低1）
    jsave(MEM_F, {"themes": ths, "t": now(), "commit_free_gb": None if g is None else round(g, 2), "min_commit_gb": MIN_COMMIT_GB, "search": s})


def _mem_bg():
    """余裕の記録を専用の糸で書き続ける．門の知らせと停止フックが読む．
    周回の中の見張り（resource.json）は，高負荷で 1 周が 353〜553 秒になる・走査が失敗すると途切れ，最も要る時に知らせが止まる（票 58 の独立監査 2-中1・中2）"""
    global _MEM_TH
    import threading
    if _MEM_TH is not None and _MEM_TH.is_alive(): return
    def run():
        while True:
            try: _mem_save()
            except Exception: pass  # 書けない時は次で試す．読む側は 180 秒で古いとみなす
            time.sleep(MEM_S)
    _MEM_TH = threading.Thread(target=run, daemon=True, name="aros-mem"); _MEM_TH.start()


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
            # 余裕は測れていないので null にする：古い値のまま更新時刻だけ新しくすると，門と停止フックが今の値と読む（票 58 の独立監査 1-中4）
            try: cur = jload(RES_F) if os.path.exists(RES_F) else {}  # jload は引数 1 つ（2 つ渡して必ず失敗し，error が残らなかった．監査 V23-M1）
            except Exception: cur = {}
            try: jsave(RES_F, dict(cur if isinstance(cur, dict) else {}, commit_free_gb=None, error=_RES["error"]))
            except Exception as e2: print(f"{now()} 資源の見張りの失敗を記録できない：{type(e2).__name__}: {e2}", file=sys.stderr)
    _RES_TH = threading.Thread(target=run, daemon=True, name="aros-resource"); _RES_TH.start()


def _shell_rows():
    """全処理の (pid → 親, 名前, 作成時刻)．命令・CPU・メモリは要るものだけ後から読む"""
    import psutil
    pp = _ppid_map(); o = {}
    for p in psutil.process_iter(["name", "create_time"]):
        if p.info["create_time"] and p.pid in pp: o[p.pid] = (pp[p.pid], (p.info["name"] or "").lower(), p.info["create_time"])
    return o


def _shell_info(pid):
    """(Claude Code が起動した形か, CPU の累計の秒, コミットの MB)．読めなければ None．形は 2 つ：道具の命令を包むものと，構文解析の補助（指紋で見分ける．12/28 の残り 33 本のうち 28 本）"""
    import psutil
    try:
        p = psutil.Process(pid); c = p.cpu_times(); m = p.memory_info()
        t = " ".join(p.cmdline()).lower(); return ("-noninteractive" in t and "claude_code_shell" in t) or _is_ps_parser(p), c.user + c.system, getattr(m, "private", m.rss) / 2**20
    except (psutil.Error, OSError): return None


def orphan_shells(rows=None, info=None, tnow=None, age_s=1800.0):
    """親の会話が終わった後も残る，Claude Code の道具の pwsh の一覧 [(pid, 作成時刻, 経過の秒, CPU の秒, MB)]（12/28：34 本・約 1.35 GB．1 本は 1 コアの約 4 割を使い続けた）．
    見つけるだけで終わらせない．端末の部品（conhost）でない子を持つものは作業中とみなして除く．親の番号が使い回された場合は，親の作成時刻が子より後なので親は居ないと数える"""
    rows = _shell_rows() if rows is None else rows; info = info or _shell_info; tnow = tnow or time.time(); out = []
    busy = {q for q, n, _ in rows.values() if n != "conhost.exe"}
    for pid, (pp, n, ct) in rows.items():
        if n not in ("pwsh.exe", "powershell.exe") or tnow - ct < age_s or pid in busy or (pp in rows and rows[pp][2] <= ct): continue
        i = info(pid)
        if i and i[0]: out.append((pid, ct, tnow - ct, i[1], i[2]))
    return sorted(out, key=lambda x: -x[3])


def _shell_msg(L):
    """一覧を 1 行にする．1 コアの 1 割以上を平均で使い続けるものは番号を挙げる"""
    if not L: return ""
    hot = [f"{x[0]}（開始 {datetime.datetime.fromtimestamp(x[1]):%m/%d %H:%M}，CPU {x[3]:,.0f} 秒）" for x in L if x[3] >= 0.1 * x[2]]
    return f"親の会話が終わった pwsh が {len(L)} 本残る（計 {sum(x[4] for x in L) / 1024:.1f} GB）" + ("．CPU を使い続けている：" + "，".join(hot[:5]) if hot else "") + "．終了はユーザーの承認の後（一覧は aros.py orphan-shells）"


_SHELLS = {"next": 0.0, "th": None, "last": set()}


def _shells_bg(tnow=None):
    """残った pwsh を 30 分ごとに背景の糸で数え，新しいものが増えた時だけ記録に出す"""
    import threading
    tnow = time.time() if tnow is None else tnow
    if tnow < _SHELLS["next"] or (_SHELLS["th"] is not None and _SHELLS["th"].is_alive()): return False
    def run():
        try: L = orphan_shells()
        except Exception as e: _RES_LOG.append(f"残った pwsh を数えられない：{type(e).__name__}: {e}"); return
        k = {x[:2] for x in L}
        if k - _SHELLS["last"]: _RES_LOG.append(_shell_msg(L))
        _SHELLS["last"] = k
    th = threading.Thread(target=run, daemon=True, name="aros-shells")
    try: th.start()
    except RuntimeError: return False  # 仮想メモリの不足で糸を作れない：次の周回でやり直す
    _SHELLS["th"] = th; _SHELLS["next"] = tnow + 1800.0; return True


_RETIRE = {"next": 0.0, "th": None, "last": None}


RETIRE_TIGHT_GB = 8.0  # 開始時の逼迫の知らせと同じ線


def _retire_plan(cf):
    """(見回りの間隔の秒, 静止の条件の秒)．余裕が 8 GB 未満の間は 5 分ごとに見回る（12/26 ユーザー：メモリの逼迫に合わせて適切に配分）．
    静止の条件は承認済みの 1 時間．短縮は設定 retire_idle_tight_min（5〜60 分．利用者の承認の記録）がある時だけ"""
    tight = cf is not None and cf < RETIRE_TIGHT_GB; m = CFG.get("retire_idle_tight_min")
    return (300.0 if tight else 1800.0), (m * 60.0 if tight and type(m) in (int, float) and 5 <= m <= 60 else 3600.0)


def _retire_bg(tnow=None, every=None):
    """退いた会話の処理の終了を背景の糸で 30 分ごとに回す（12/19 18:29 ユーザー承認．12/23：手動の命令しか無く，処理が 46 本まで溜まった）．
    設定 retire_procs が true の時だけ動く．照合は retire_procs と同じ．全処理の走査が過負荷で数分かかるので周回の中では行わない．同じ結果は繰り返し記録しない"""
    import threading
    tnow = time.time() if tnow is None else tnow
    if CFG.get("retire_procs") is not True: return False
    ev, idle = _retire_plan(commit_free_gb()); every = ev if every is None else every
    if tnow < min(_RETIRE["next"], _RETIRE.get("t", 0.0) + every) or (_RETIRE["th"] is not None and _RETIRE["th"].is_alive()): return False
    _RETIRE["next"] = tnow + every; _RETIRE["t"] = tnow
    def run():
        try: r = retire_procs(kill=True, idle_s=idle)
        except Exception as e: r = [f"例外 {type(e).__name__}: {e}"]
        if r and r != _RETIRE["last"]: _RES_LOG.extend("退いた会話の処理：" + x for x in r)
        _RETIRE["last"] = r
    _RETIRE["th"] = threading.Thread(target=run, daemon=True, name="aros-retire"); _RETIRE["th"].start()
    return True



RELIEF_AWAY_S = 600.0   # 利用者の入力がこの秒数ない時だけ止める（資源の見張りの「離れている」と同じ線）
RELIEF_HOLD_S = 60.0    # 逼迫がこの秒数続いた時だけ止める（一時的な山で止めない）
RELIEF_EVERY_S = 1800.0  # 止めた後，次に止めるまでの間隔
RELIEF_SHELL_CPU = 0.5  # エクスプローラーを起動し直す線：RELIEF_AWAY_S の平均で 1 コアの 50 %（設計値．平常時は 1 % 前後）
RELIEF_DENY = RES_KEEP | {"python.exe", "pythonw.exe", "node.exe", "bash.exe", "pwsh.exe", "powershell.exe", "cmd.exe", "codex.exe", "ssh.exe", "winword.exe", "excel.exe", "powerpnt.exe",
                          "fusion360.exe", "msmpeng.exe", "tailscaled.exe", "tailscale-ipn.exe", "anydesk.exe", "nxserver.bin", "nxnode.bin", "nxserver.exe", "nxnode.exe", "nxd.exe",
                          "svchost.exe", "services.exe", "lsass.exe", "csrss.exe", "winlogon.exe", "wininit.exe", "smss.exe", "dwm.exe", "rdpclip.exe", "system", "registry", "googledrivefs.exe", "onedrive.exe", "aros_ramguard.exe"}
_RELIEF = {"since": None, "next": 0.0, "th": None, "sh": None}


def _relief_names():
    """止めてよい常駐の名前（設定 relief_apps．利用者の承認の記録）．広すぎる型（* だけなど）は捨てる"""
    v = CFG.get("relief_apps"); return [x.lower() for x in v if isinstance(x, str) and re.match(r"[^*?\[\]]{4,}", x)] if isinstance(v, list) else []


def _mic_busy():
    """マイクを使用中の処理の実行ファイル名（通話中のアプリを止めない）．読めなければ None"""
    try:
        import winreg
        out = set(); b = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
        for sub in ("", "\\NonPackaged"):
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, b + sub) as k:
                for i in range(winreg.QueryInfoKey(k)[0]):
                    n = winreg.EnumKey(k, i)
                    try:
                        with winreg.OpenKey(k, n) as q:
                            if winreg.QueryValueEx(q, "LastUsedTimeStop")[0] == 0 and winreg.QueryValueEx(q, "LastUsedTimeStart")[0]: out.add(n.replace("#", "\\").rsplit("\\", 1)[-1].lower())
                    except FileNotFoundError: continue
        return out
    except (ImportError, OSError): return None


def _relief_targets(names, procs, mic):
    """procs＝[(pid, 名前, 実体)] のうち止めるもの．守る一覧に在る名前は，設定に書かれていても止めない．通話中のアプリを止めないため，守る一覧の外のものがマイクを使用中なら（Store 版は実行ファイル名で載らず，照らせない）何も止めない"""
    import fnmatch
    if mic is None: return []
    if any(m not in RELIEF_DENY for m in mic): return []
    return [p for p in procs if p[1] not in RELIEF_DENY and any(fnmatch.fnmatchcase(p[1], n) for n in names)]


def _relief_tick(tnow=None, cf=None, idle=None):
    """逼迫時に，使われていない常駐を自分で止める（2027-01-01 ユーザー「待ち続けても戻るものではないから、アクティブに制御していく」「我々以外のものを止めてもいい」．票 67）．
    止めるのは設定 relief_apps の名前だけで，メモリ（余裕 8 GB 未満）か CPU の逼迫が 1 分続き，利用者の入力が 10 分ない時だけ．エクスプローラーは設定 relief_explorer が true で，入力の無い 10 分の平均で 1 コアの半分以上を使う時だけ起動し直す．
    止めたものは account_watch.log に残る．始めた糸を返す"""
    import threading
    tnow = time.time() if tnow is None else tnow; names = _relief_names(); sh = CFG.get("relief_explorer") is True
    if os.name != "nt" or not (names or sh) or (_RELIEF["th"] is not None and _RELIEF["th"].is_alive()): return None
    idle = _idle_sec() if idle is None else idle; cf = commit_free_gb() if cf is None else cf
    tight = (cf is not None and cf < RETIRE_TIGHT_GB) or _RES.get("cpu_p") is True
    if not tight: _RELIEF["since"] = None
    elif _RELIEF["since"] is None: _RELIEF["since"] = tnow
    if idle < RELIEF_AWAY_S: _RELIEF["sh"] = None; return None
    do = bool(names) and tight and tnow - _RELIEF["since"] >= RELIEF_HOLD_S and tnow >= _RELIEF["next"]
    shell = sh and (_RELIEF["sh"] is None or tnow - _RELIEF["sh"][0] >= RELIEF_AWAY_S)
    if not (do or shell): return None
    if do: _RELIEF["next"] = tnow + RELIEF_EVERY_S
    def run():
        try:
            if do: _relief_run(names, cf)
            if shell: _relief_shell(tnow)
        except Exception as e: _RES_LOG.append(f"常駐の解放で例外：{type(e).__name__}: {e}")
    _RELIEF["th"] = threading.Thread(target=run, daemon=True, name="aros-relief"); _RELIEF["th"].start(); return _RELIEF["th"]


def _relief_run(names, cf):
    import psutil
    P = {p.pid: p for p in psutil.process_iter(["name"]) if p.info["name"]}; n = {}; bad = {}
    for pid, nm, p in _relief_targets(names, [(k, p.info["name"].lower(), p) for k, p in P.items() if k != os.getpid()], _mic_busy()):
        if _idle_sec() < RELIEF_AWAY_S: break  # 途中で利用者が戻った
        try: p.kill(); n[nm] = n.get(nm, 0) + 1  # psutil は pid の再利用を作成時刻で確かめてから終了する
        except psutil.NoSuchProcess: pass
        except Exception as e: bad[nm] = type(e).__name__
    if n or bad:
        time.sleep(3); a = commit_free_gb(); f = lambda v: "不明" if v is None else f"{v:.1f} GB"
        _RES_LOG.append("使われていない常駐を止めた（逼迫．利用者の入力なし）：" + ("，".join(f"{k} {v} 本" for k, v in sorted(n.items())) or "なし") + ("．止められない：" + "，".join(f"{k}（{v}）" for k, v in sorted(bad.items())) if bad else "") + f"．余裕 {f(cf)} → {f(a)}")


def _file_op_busy():
    """ファイルの移動・複写の窓（OperationStatusWindow）が開いているか．確かめられなければ True（止めない側）"""
    try:
        import ctypes
        return bool(ctypes.windll.user32.FindWindowW("OperationStatusWindow", None))
    except Exception: return True


def _relief_shell(tnow):
    """エクスプローラーの CPU の使い過ぎ（入力の無い間の平均）を見て起動し直す．1 回目は測り始めるだけ．
    全体が逼迫していなくても行う（1/1 ユーザー「エクスプローラーも CPU を食う時は再起動する」）．ファイルの移動・複写の途中は止めない（監査 3-中3）"""
    import psutil
    me = psutil.Process().username(); L = []
    for p in psutil.process_iter(["name"]):
        try:
            if (p.info["name"] or "").lower() == "explorer.exe" and p.username() == me: t = p.cpu_times(); L.append((p, p.create_time(), t.user + t.system))
        except psutil.Error: continue
    was, _RELIEF["sh"] = _RELIEF["sh"], (tnow, {(p.pid, c): s for p, c, s in L})
    if was is None: return
    hot = [(p, (s - was[1][(p.pid, c)]) / max(1.0, tnow - was[0])) for p, c, s in L if (p.pid, c) in was[1]]; hot = [x for x in hot if x[1] >= RELIEF_SHELL_CPU]
    if not hot or _idle_sec() < RELIEF_AWAY_S: return
    if _file_op_busy(): _RES_LOG.append("エクスプローラーの CPU が高いが，ファイルの移動・複写の途中なので起動し直さない"); return
    for p, _ in hot: p.kill()
    _RELIEF["sh"] = None
    for _ in range(6):  # 画面のシェルは Windows が利用者の権限で起動し直す
        time.sleep(5); up = any((p.info["name"] or "").lower() == "explorer.exe" for p in psutil.process_iter(["name"]))
        if up: break
    how = ""
    if not up:
        how = "．自動で戻らないので起動した"
        try: subprocess.Popen(["runas", "/trustlevel:0x20000", os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "explorer.exe")], close_fds=True, env={k: v for k, v in os.environ.items() if k != "AROS_SESSION"}, creationflags=0x08000000)  # 監視は最上位の権限なので，そのまま起動すると利用者のアプリまで管理者の権限になる（監査 3-低8）
        except OSError as e: how = f"．自動で戻らず，起動にも失敗した（{type(e).__name__}）"
        else:
            for _ in range(4):  # 起動の命令の終了は成功を意味しないので，処理の有無で確かめる（監査 4-低5）
                time.sleep(5); up = any((p.info["name"] or "").lower() == "explorer.exe" for p in psutil.process_iter(["name"]))
                if up: break
            if not up: how = "．自動で戻らず，起動の命令の後も現れない：タスクマネージャーから explorer.exe を実行する"
    _RES_LOG.append("エクスプローラーを起動し直した（CPU " + "，".join(f"{100 * u:.0f} %" for _, u in hot) + "．1 コアを 100 % とする）" + how)


_STEP = {"d": None, "t": 0.0}  # 時間を測っている段の中の区切り {名: 秒の合計}


def _step(name):
    """段の中の，前の区切りからここまでの時間を name に足す．測っていない時は何もしない"""
    if _STEP["d"] is not None: t = time.monotonic(); _STEP["d"][name] = _STEP["d"].get(name, 0) + t - _STEP["t"]; _STEP["t"] = t


def _timed(label, f, log, lim=20):
    """段 f を動かし，lim 秒を超えたら内訳を 1 行で記録する（12/28：使用率の段 810 秒・本体の段 502 秒の内訳が分からなかった．票 42）"""
    t0 = time.monotonic(); _STEP.update(d={}, t=t0)
    try: return f()
    finally:
        _step("その他"); d = _STEP["d"]; _STEP["d"] = None; tot = time.monotonic() - t0
        if tot > lim: log.append(f"{label}の段に {tot:.0f} 秒かかった：" + "，".join(f"{n} {v:.0f} 秒" for n, v in sorted(d.items(), key=lambda x: -x[1]) if v >= 1))


def _lap_msg(lap, lim=60):
    """1 周が lim 秒を超えたら，長い順に段の所要時間を 1 行で返す（12/19：1 周 5 分半の原因を記録から特定できなかった）"""
    d = sorted(((b[1] - a[1], b[0]) for a, b in zip(lap, lap[1:])), reverse=True); tot = lap[-1][1] - lap[0][1]
    return f"1 周に {tot:.0f} 秒かかった：" + "，".join(f"{n} {v:.0f} 秒" for v, n in d[:3] if v >= 1) if tot > lim else ""


def _watch_log(lim=1_000_000):
    """監視の記録を開く．lim を超えていれば .old へ移す（肥大させない．監査 V12-L2）．動いている監視が開いている間は Windows が改名を拒否するので，そのまま続きに書く：
    12/26 08:52〜12/27：記録が 1 MB を超えた後，拒否の例外で新しい監視が全て起動の最初に落ち，新しい版へ替われず，旧い監視が落ちれば 0 本になる状態だった"""
    lp = os.path.join(STATE_DIR, "account_watch.log")
    try:
        if os.path.getsize(lp) > lim: os.replace(lp, lp + ".old")
    except OSError: pass
    return open(lp, "a", encoding="utf-8", buffering=1)


def _watch_mutex():
    """常駐の監視の mutex を取る．("got"＝自分が作った，"other"＝他の処理が持つ，"fail"＝作れない) とエラーの番号を返す．管理者権限の監視が持つ mutex は，通常の権限からはアクセス拒否（5）になる（監査 43-重大2）"""
    global _ACCT_MUTEX
    import ctypes
    k = ctypes.windll.kernel32; h = k.CreateMutexW(None, False, "Local\\AROS_account_watch"); e = k.GetLastError(); _ACCT_MUTEX = h or None
    return ("other" if e == (183 if h else 5) else "got" if h else "fail"), e


def _watch_holder():
    """pid ファイルが指す，生きている監視の pid（自分を含む）．居なければ 0，読めなければ None．pid ファイルは監視の権利証で，最後に書いた 1 本だけが周回する：旧い監視は周回の前に読んで，別の監視の名なら終わり，新しい監視は書いた後に前の持ち主の終わりを待つ（監査 43-重大1・44-重大1〜3）"""
    p = os.path.join(STATE_DIR, "account_watch.pid")
    try: h = int(rtext(p)); mt = os.path.getmtime(p)
    except (FileNotFoundError, ValueError): return 0
    except OSError: return None  # 在るのに読めない：持ち主なしとみなすと監視が 2 本になる（票 56）
    if h == os.getpid(): return h
    if h <= 0 or not _pid_alive(h): return 0
    c = _proc_created(h); return 0 if c and (not c[0].startswith("py") or c[1] > mt + 2) else h  # 終わった監視の pid を別の処理が使っている


def _watch_claim(free=False):
    """監視の権利証（pid ファイル）を自分の名にし，直前の持ち主の pid を返す（居なければ 0，錠を取れなければ None）．読み取りと書き込みはファイルの錠で直列にする：mutex は Windows のセッションごとなので，別のセッションとの同時の起動を防げない（監査 45-重大1）．free＝生きている他の持ち主が居れば書かない"""
    p = os.path.join(STATE_DIR, "account_watch.pid"); end = time.time() + 30
    try: import msvcrt
    except ImportError: msvcrt = None
    with open(p + ".lock", "a+b") as f:
        while msvcrt:
            try: f.seek(0); msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1); break
            except OSError:
                if time.time() > end: return None
                time.sleep(0.1)
        try:
            prev = _watch_holder()
            if prev is None: return None
            if not (free and prev and prev != os.getpid()): write_atomic(p, str(os.getpid()))
            return prev
        finally:
            if msvcrt: f.seek(0); msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


_WATCH_RUN = []


def _watch_run():
    """周回の実行権を取る．取れたら（既に持っていても）True．ファイルの錠を監視が終わるまで持ち続け，処理が死ねば OS が外す：引き継ぎの途中の監視が死んで pid ファイルから前の持ち主の名が消えても，周回中の監視と重ならない（監査 46-重大1）"""
    if _WATCH_RUN or os.name != "nt": return True
    import msvcrt
    try: f = open(os.path.join(STATE_DIR, "account_watch.run"), "a+b")
    except OSError: return False
    try: f.seek(0); msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError: f.close(); return False
    _WATCH_RUN.append(f); return True


def account_watch(once=False, interval=None):
    """常駐の監視（LLM を使わない．~/.claude.json と記録の更新時刻を読むだけ）．多重起動しない"""
    interval = float(os.environ.get("AROS_ACCT_INTERVAL", "15")) if interval is None else interval
    os.makedirs(STATE_DIR, exist_ok=True)
    if not once:
        if sys.stderr is None or sys.stdout is None:  # pythonw（タスクの起動）では出力先が無く，落ちた理由が残らなかった（12/15）
            lf = _watch_log()
            sys.stdout = sys.stdout or lf; sys.stderr = sys.stderr or lf; print(f"{now()} 起動 pid {os.getpid()}", file=sys.stderr)
        os.environ["AROS_SESSION"] = f"acct-watch-{os.getpid()}"  # 継承した他の名乗りを使わない（1be5ee3c）  # 画面の錠の所有者を区別する（監査 V11-L1）
        take = False  # 旧い監視からの引き継ぎの時だけ，生きている持ち主の権利証を書き換える
        if os.name == "nt":  # 多重起動の防止は名前つきの mutex（pid の再利用・同時起動に強い．監査 V11-M5）
            import ctypes
            global _ACCT_MUTEX
            par = os.environ.pop("AROS_WATCH_READY", None); take = bool(par); end = time.time() + 1800
            if par:  # 旧い監視からの引き継ぎ：起動を終えたことを知らせ，旧い監視が mutex を放すのを待つ（監査 39-重大3）
                _watch_reload_if_changed()  # 待つ間にファイルが変わっても気付けるよう，指紋の基準を先に取る
                write_atomic(os.path.join(STATE_DIR, "account_watch.ready"), str(os.getpid()))
            bad = 0
            while True:
                got, e = _watch_mutex()
                if got == "got": break
                if got == "fail":  # 資源の不足など．持ち主が分からないまま周回を始めない．周期の起動が 5 分ごとに試し直す
                    bad += 1
                    if bad >= 10: print(f"{now()} 監視の mutex を作れない（エラー {e}）：始めない", file=sys.stderr); return "mutex を作れない"
                    time.sleep(0.5); continue
                if not par or time.time() > end: return "既に動いている"
                if _ACCT_MUTEX: ctypes.windll.kernel32.CloseHandle(_ACCT_MUTEX); _ACCT_MUTEX = None
                if not _pid_alive(int(par)): par = None  # 旧い監視が居ないのに mutex が在る：もう 1 回だけ確かめ，他の監視なら譲る
                time.sleep(0.5)
        prev = _watch_claim(free=not take); end = time.time() + 1800
        if prev is None: print(f"{now()} 監視の権利証の錠を取れないか，権利証を読めない：始めない", file=sys.stderr); return "権利証の錠を取れないか，権利証を読めない"
        if not take and prev and prev != os.getpid(): return "既に動いている"  # 別の Windows セッションの監視（監査 46-中3）
        while (prev and prev != os.getpid() and _pid_alive(prev) or not _watch_run()) and time.time() < end:  # 前の持ち主は，次の周回の前に pid ファイルを読んで終わる．それまで周回を始めない．固まっていれば 30 分で始める（動き出しても周回の前に終わる）
            time.sleep(0.5)
            if _watch_holder() not in (0, None, os.getpid()): return "別の監視が見張りを続けている"  # 旧い監視が続けると決めて書き戻したか，3 本目に替わった
        try:
            if not _raise_self(): print(f"{now()} 監視の優先度を通常に上げられない", file=sys.stderr)
        except Exception as e: print(f"{now()} 監視の優先度を通常に上げられない：{type(e).__name__}: {e}", file=sys.stderr)
    st = {}; blind = 0
    log = []
    def usage_():
        """使用率・書類・配分の段．停止と一時停止の印を見直し終えた時だけ，復旧の段がその印を信じてよい（監査 38・39・42 の重大1）"""
        good = False
        try: good = _timed("使用率", lambda: _quota_tick(st, log), log) is True  # 票 18：切り替えの引き継ぎより先に停止の印を外す（受領が門に拒まれない）
        except Exception as e: log.append(f"5 時間枠の見張りで例外：{type(e).__name__}: {e}")
        tk("使用率")
        try: _usage_tick(st, log)  # 使用状況の書類（全アカウント）
        except Exception as e: log.append(f"使用状況の書類で例外：{type(e).__name__}: {e}")
        tk("書類")
        try: good = _pace_tick(st, log) is not False and good  # 票 23：解除の時刻にちょうど目標へ着くよう会話を区切りで一時停止・再開する
        except Exception as e: good = False; log.append(f"5 時間枠の配分で例外：{type(e).__name__}: {e}")
        tk("配分")
        if good: _BOOT["quota"] = True
    if not once: _boot_since(); _watch_reload_if_changed(); _mem_bg(); _cwds_sync()  # 起動時の指紋を基準にする（監査 V15-B4）．作業フォルダの写しは，どの段が先に記録を開いても残るよう周回の前に用意する（票 42 の監査 低1）
    while True:
        if not once:
            hd = _watch_holder()
            if hd and hd != os.getpid(): print(f"{now()} 別の監視（pid {hd}）が始まった：終わる", file=sys.stderr); return "別の監視へ替わった"
            if not hd:  # 書いた監視が終わっている・ファイルが無い：権利証を戻す
                try: hd = _watch_claim(free=True)
                except OSError: hd = 0
                if hd and hd != os.getpid(): print(f"{now()} 別の監視（pid {hd}）が始まった：終わる", file=sys.stderr); return "別の監視へ替わった"
                if hd is None and not _watch_run(): time.sleep(interval); continue  # 権利証も実行権も確かめられない間は周回しない（監査 46-中1）
        lap = [("", time.monotonic())]; tk = lambda n: lap.append((n, time.monotonic()))
        try:
            try: st = jload(ACCT_F) if os.path.exists(ACCT_F) else {}  # 毎回読み直す（手動の実行と状態を共有する．監査 V11-H1）
            except FileNotFoundError: st = {}
            except ValueError:  # 破損していれば退避して続ける（監査 V11-H3）
                try: os.replace(ACCT_F, ACCT_F + ".broken")
                except OSError: pass
                st = {}
            except Exception as e:  # 読めないだけ（置き換えの最中・メモリ不足）で中身は在る：退避すると復旧の列と停止の状態を失う（票 56）
                if once: raise
                blind += 1
                if blind == 1 or blind % 20 == 0: print(f"{now()} 監視の状態を読めない（{type(e).__name__}．続けて {blind} 回）：読めるまで周回を飛ばす", file=sys.stderr)
                time.sleep(interval)
                try: _watch_reload_if_changed()  # 飛ばす間も，直した版への起動し直しと引き継ぎは進める
                except Exception as e2: print(f"{now()} 監視の起動し直しの失敗：{type(e2).__name__}: {e2}", file=sys.stderr)  # 外側の受け側へ出すと，空の状態を書いて中身を失う（独立監査 3-低1）
                continue
            else: blind = 0
            _cfg_refresh(log)  # 設定の変更（閾値など）を監視の起動し直し無しで効かせる
            late = once or not _BOOT["quota"] and time.monotonic() - _BOOT["t"] > BOOT_S  # 復旧を先にする期限を過ぎた：長い復旧の段に入る前に使用率を見る（監査 38・39・42 の中7）
            if late: usage_()
            if not once:
                try: _stale_tick(st, log)  # 保管庫を握る古い本体（届け出 a92b5048）．送信する全ての段より前に見る
                except Exception as e: log.append(f"保管庫を握る古い本体の見張りで例外：{type(e).__name__}: {e}")
                try: _timed("本体", lambda: _main_gone_tick(st, log), log)  # 本体が消えて閉じた全テーマの窓と会話を戻す（届け出 d4994b32）．切り替えの段は 435 秒，起動の直後の使用率の段は 810 秒かかった実績があるので，その前に見る（票 42）
                except Exception as e: log.append(f"VS Code の本体の見張りで例外：{type(e).__name__}: {e}")
                tk("本体")
            if not once:
                try: _crash_tick(st, log)  # 落ちた窓を，その窓へ送る全ての段（切り替えを含む）より先に開き直す
                except Exception as e: log.append(f"{now()} 落ちた窓の見張りで例外：{type(e).__name__}: {e}")
                try: _hung_tick(st, log)
                except Exception as e: log.append(f"固まった窓の見張りで例外：{type(e).__name__}: {e}")
                tk("落ちた窓")
            if not late and _boot_wait(st):  # PC の起動の直後：残りの会話を戻し終えるまで，時間のかかる段を後にする
                _resource_bg(); m = _lap_msg(lap)  # メモリの見張りは止めない：仮想メモリの不足で復旧が進まない時にこそ要る（票 42 の監査 低2）
                if m: log.append(m)
                while _RES_LOG: log.append(_RES_LOG.pop(0))
                while log: print(f"{now()} {log.pop(0)}", file=sys.stderr)
                time.sleep(min(interval, 5)); _watch_reload_if_changed(); continue
            if not late: usage_()
            _account_tick(st, log)
            tk("切り替え")
            try: _rc_tick(st, log)  # 票 19：アカウントに応じて Remote Control を切り替える
            except Exception as e: log.append(f"Remote Control の切り替えの見張りで例外：{type(e).__name__}: {e}")
            _limit_tick(st, log); _pf_flush(st, log)
            tk("再開")
            if not once:
                try: _orphan_tick(st, log)  # 票 29：作業票があるのに会話が止まったテーマを再開する
                except Exception as e: log.append(f"{now()} 孤立したテーマの見張りで例外：{type(e).__name__}: {e}")
                _pf_flush(st, log)
                tk("孤立")
            if not once:
                try: _reserve_tick(st, log)  # 票 16：切断中の交代の予約を画面の復帰で実行
                except Exception as e: st["reserve_error"] = [now(), f"{type(e).__name__}: {e}"]
                tk("予約")
                try: _resend_tick(st, log)
                except Exception as e: st["resend_error"] = [now(), f"{type(e).__name__}: {e}"]
                tk("送り直し")
            if not once:  # 手動の 1 回の実行と試験では本物のプロセスに触れない
                _official_bg()  # 公式の使用率の問い合わせ（票 26．設定 official_query_s）
                while _OFF_LOG: print(f"{now()} {_OFF_LOG.pop(0)}", file=sys.stderr)
                _resource_bg()  # 背景の糸で回す（周回を止めない）
                _retire_bg()  # 退いた会話の処理の終了（設定 retire_procs）
                _relief_tick()  # 逼迫時に使われていない常駐を止める（設定 relief_apps・relief_explorer）
                _shells_bg()  # 親の会話が終わった pwsh を数えて知らせる
                while _RES_LOG: print(f"{now()} {_RES_LOG.pop(0)}", file=sys.stderr)  # 常駐の記録（account_watch.log）へ出す．log へ積むと出力されずに溜まった（監査 V22-M2）
            tk("公式と資源")
            if time.time() - st.get("tidy_t", 0) >= float(os.environ.get("AROS_TIDY_INTERVAL", "60")):  # 一覧の整理（名前・アーカイブ）を常に保つ
                st["tidy_t"] = time.time(); m = tidy_threads()
                if m: log += m; st.setdefault("tidy", []).extend([now(), x] for x in m); st["tidy"] = st["tidy"][-200:]
                op = orphan_themes()
                for k_, v_ in op.items():
                    if st.get("orphans", {}).get(k_) != v_: log.append(f"{k_}：{v_}（自動の再開が届かない）")
                st["orphans"] = op
                jsave(ACCT_F, st)
            tk("整理")
        except Exception as e:  # 監視を例外で止めない（理由は状態ファイルに残す）
            st["error"] = [now(), f"{type(e).__name__}: {e}"]
            try: jsave(ACCT_F, st)
            except Exception: pass
        if once: return "\n".join(log) or f"切り替えなし（アカウント {acct_now()}）"
        m = _lap_msg(lap)
        if m: log.append(m)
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


def _crash_dialogs():
    """画面の描画の処理が落ちた VS Code の窓のダイアログ（Reopen／Close）の一覧 [(ダイアログ, Reopen のボタン, 持ち主の窓の題名)]．
    12/19 EMS：この窓は入力を受けず，拡張ホストの停止と区別できずに打鍵しても 9 時間半届かなかった．
    応答待ちのダイアログ（ボタンが 3 つ．Keep Waiting あり）は待てば戻ることがあるので，見つけただけでは押さない（_hang_reopen が条件を確かめて押す）"""
    return [(h, b, t) for h, b, t, own, n in _vs_dialogs() if n == 2]


def _hang_dialogs():
    """固まった VS Code の窓の応答待ちのダイアログ（Reopen・Close・Keep Waiting）の一覧 [(ダイアログ, Reopen のボタン, 持ち主の窓の題名, 持ち主の窓)]"""
    return [(h, b, t, own) for h, b, t, own, n in _vs_dialogs() if n == 3]


def _dead_dialogs():
    """窓を止めているダイアログの全て（応答待ちと，画面の処理が落ちたもの）．形は _hang_dialogs と同じ"""
    return _hang_dialogs() + [(h, b, t, _owner_hwnd(h)) for h, b, t in _crash_dialogs()]


def _reopen_btn(bt):
    """ボタンの一覧 [(ボタン, 名前)] から開き直しのボタン．ちょうど 1 つの時だけ返す"""
    ro = [c for c, n in bt if re.match(r"(Reopen|再度開く|もう一度開く)(\([A-Z]\))?$", n)]
    return ro[0] if len(ro) == 1 else None


def _vs_dialogs():
    """VS Code の窓を止めている Reopen つきのダイアログの一覧 [(ダイアログ, Reopen のボタン, 持ち主の窓の題名, 持ち主の窓, ボタンの数)]"""
    if os.name != "nt": return []
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32"); out = []  # 型の指定を他の関数の windll.user32 と共有しない
    P = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    u.EnumWindows.argtypes = [P, wintypes.LPARAM]; u.EnumChildWindows.argtypes = [wintypes.HWND, P, wintypes.LPARAM]
    u.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]; u.GetWindow.restype = wintypes.HWND
    for f in (u.IsWindowVisible, u.IsWindowEnabled): f.argtypes = [wintypes.HWND]
    for f in (u.GetWindowTextW, u.GetClassNameW): f.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    def rd(f, h): b = ctypes.create_unicode_buffer(512); f(h, b, 512); return b.value
    def cb(h, _):
        if not u.IsWindowVisible(h) or rd(u.GetClassNameW, h) != "#32770" or rd(u.GetWindowTextW, h) != "Visual Studio Code": return True
        own = u.GetWindow(h, 4); t = rd(u.GetWindowTextW, own) if own else ""
        if not re.search(r"Visual Studio Code( \[[^\[\]]+\])?$", t) or u.IsWindowEnabled(own): return True  # 管理者権限の VS Code は末尾に「 [Administrator]」が付く．12/27 テレメトリ2027 は，これを見ずに落ちた窓を 3 時間見つけられなかった
        bt = []
        def cc(c, _):
            if rd(u.GetClassNameW, c) == "Button" and u.IsWindowVisible(c): bt.append((c, rd(u.GetWindowTextW, c).replace("&", "")))
            return True
        u.EnumChildWindows(h, P(cc), 0)
        ro = _reopen_btn(bt)
        if ro: out.append((h, ro, t, own, len(bt)))
        return True
    u.EnumWindows(P(cb), 0)
    return out


def _owner_hwnd(h):
    """ダイアログの持ち主の窓（GW_OWNER）．取れなければ 0"""
    if os.name != "nt": return 0
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32"); u.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]; u.GetWindow.restype = wintypes.HWND
    return u.GetWindow(h, 4) or 0


def _hwnd_alive(h):
    """窓がまだ在り見えているか（開き直しでは VS Code は同じ窓を再読み込みする．Close では窓が消える）"""
    if not h or os.name != "nt": return False
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32")
    for f in (u.IsWindow, u.IsWindowVisible): f.argtypes = [wintypes.HWND]
    return bool(u.IsWindow(h) and u.IsWindowVisible(h))


def _press_button(h):
    """ボタンへ押下の通知を送る（前面化・打鍵・マウスを使わない）"""
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32"); u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    return bool(u.PostMessageW(h, 0x00F5, 0, 0))  # BM_CLICK


def _click_real(h, b):
    """ダイアログ h のボタン b の中央を実際のマウスで押し，カーソルを元へ戻す．押す点に b が見えていなければ押さない（他の窓を押さない）"""
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32"); r = wintypes.RECT(); c = wintypes.POINT()
    u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]; u.WindowFromPoint.argtypes = [wintypes.POINT]; u.WindowFromPoint.restype = wintypes.HWND
    if not u.GetWindowRect(b, ctypes.byref(r)) or r.right <= r.left or not u.GetCursorPos(ctypes.byref(c)): return False
    x, y = (r.left + r.right) // 2, (r.top + r.bottom) // 2
    if _fg_hwnd() != h or u.WindowFromPoint(wintypes.POINT(x, y)) != b: return False
    try:
        if not u.SetCursorPos(x, y) or u.WindowFromPoint(wintypes.POINT(x, y)) != b: return False
        u.mouse_event(2, 0, 0, 0, 0); u.mouse_event(4, 0, 0, 0, 0); _mark_own(); time.sleep(0.2); return True
    finally:  # 押した後に利用者がマウスを動かしていれば戻さない（Codex 67-中2）．拡大率の丸めで 1〜2 画素ずれて読める分は許す
        p = wintypes.POINT()
        if u.GetCursorPos(ctypes.byref(p)) and abs(p.x - x) <= 2 and abs(p.y - y) <= 2: u.SetCursorPos(c.x, c.y)


def _press_until_gone(h, b, dlgs, still=None):
    """ダイアログ h が一覧 dlgs() から消えるまでボタン b を押す．消えたかを返す．still：前面化と実際のクリックをしてよいか（無ければ通知だけ）"""
    _press_button(b); end = time.time() + 15; n = 1
    nxt = time.time() + 5  # 12/19 実物：1 回目の押下では 15 秒たっても消えず，2 回目で開き直った．同じダイアログが残る間だけ 5 秒ごとに押し直す（最大 3 回）
    while time.time() < end and any(x[0] == h and x[1] == b for x in dlgs()):
        if time.time() >= nxt:  # BM_CLICK はダイアログがアクティブでなければ失敗し得る（Microsoft の BM_CLICK の仕様．12/28 灯火の窓は 7 回とも効かず，実際のクリックで開いた）：2 回目は前面にしてから，3 回目は実際のマウスで押す
            n += 1; hard = still and _hwnd_alive(h) and still() and (_fg_hwnd() == h or _force_fg(h))
            if not (hard and n >= 3 and still() and _click_real(h, b)): _press_button(b)
            nxt = time.time() + 5
        time.sleep(0.5)
    return not any(x[0] == h for x in dlgs())


# ---------- 固まった窓（12/25：メモリ不足で窓の描画と拡張ホストが固まり，再読み込みの打鍵が効かないまま 5 時間半，同じ送信を繰り返した．knowledge/DECISIONS/20261225_window_hang.md） ----------
_EXIT_RE = re.compile(rb"[Ee]xtension host with pid (\d+) exited")
RESEND_S, RESEND_WAIT_MAX = 6 * 3600.0, 1800.0  # 送り直しの期限と，判定できない間の間隔の上限（監査 31-3：倍のままでは 160 分まで開き，離席に気づかず期限を過ぎた）
HUNG_KEEP_S = 6 * 3600.0  # 固まりの回数を覚える時間：送り直しの期限（6 時間）と同じ
HUNG_SEND_S, HUNG_SEND_MAX, HUNG_PROBE_S = 1800.0, 7200.0, 600.0  # 設計値：送信を控える間隔は 30 分から倍にして 2 時間まで（失敗する送信は 1 回 11 分かかる），開き直しは 1 回約 1 分なので 10 分ごと


def _main_logs(): return glob.glob(os.path.join(glob.escape(os.path.join(os.environ.get("APPDATA", ""), "Code", "logs")), "*", "main.log"))


def _exthost_mark():
    """VS Code の main.log の今の大きさ {パス: バイト}．拡張ホストの終了を書いた行がどれにも無ければ（置き場所か文言が違う）None＝再読み込みの判定に使えない"""
    m = {}; seen = False
    for p in _main_logs():
        try:
            with open(p, "rb") as f: s = f.read()
        except OSError: continue
        m[p] = len(s); seen = seen or bool(_EXIT_RE.search(s))
    return m if seen else None


def _win_folder(w, memo):
    """VS Code の記録のフォルダ windowN が開いているフォルダ（_norm_folder の形）．分からなければ None．
    拡張ホストは始まった直後に作業領域の番号を exthost.log へ書き，番号からフォルダが決まる（12/28 の実記録 22 窓の全てにあった．会話の拡張の cwd: の行は会話が始まるまで無く，最大で数分遅れる．監査 72-重大1）"""
    import urllib.parse
    with open(os.path.join(w, "exthost", "exthost.log"), "rb") as f: m = re.findall(rb"acquiring lock for [^\r\n]*workspaceStorage[\\/]+([0-9a-f]{32})", f.read())  # 起動の行だけ：別の作業領域に触れた行を取り違えない（監査 b74-低1．実記録 28 窓の全てがこの形）
    if not m: return None
    k = m[-1].decode()
    if k not in memo:
        try: u = jload(os.path.join(os.environ.get("APPDATA", ""), "Code", "User", "workspaceStorage", k, "workspace.json")).get("folder") or ""
        except (OSError, ValueError): u = ""
        memo[k] = _norm_folder(urllib.parse.unquote(u[8:])) if u.startswith("file:///") else None
    return memo[k]


def _exthost_hist(folder, runs=2):
    """フォルダ folder を開いた窓ごとの，最後に始まった拡張ホスト [(main.log, 開始の時刻の文字列, PID)]．閉じた窓の記録も含む．
    窓のフォルダは作業領域の番号で決め，番号が無い窓だけ会話の拡張の記録（cwd: フォルダ,）で決める（監査 hang-M4：別の窓の終了を再読み込みの証拠と取り違えない）"""
    want = ("cwd: " + os.path.normcase(os.path.abspath(str(folder))) + ",").lower(); me = _norm_folder(str(folder)); out = []; memo = {}
    for p in sorted(_main_logs(), key=lambda x: os.path.getmtime(x) if os.path.exists(x) else 0)[-runs:]:  # 今と直前の起動だけ
        for w in glob.glob(os.path.join(glob.escape(os.path.dirname(p)), "window*")):
            try: at = _win_folder(w, memo)
            except OSError: at = None
            if at and at != me: continue
            try:
                if not at:
                    with open(os.path.join(w, "exthost", "Anthropic.claude-code", "Claude VSCode.log"), "rb") as f: t = f.read().decode("utf-8", "replace")
                    if want not in t.replace("\\\\", "\\").replace("/", "\\").lower(): continue
                with open(os.path.join(w, "renderer.log"), "rb") as f: m = re.findall(rb"^(?:(\d{4}-\d\d-\d\d [\d:.]+) )?.*?Started local extension host with pid (\d+)", f.read(), re.M)
            except OSError: continue
            if m: out.append((p, m[-1][0], m[-1][1]))
    return out


def _exthost_pids(folder, runs=2):
    """フォルダ folder の窓の拡張ホストの PID の集合（分からなければ空）"""
    return {x[2] for x in _exthost_hist(folder, runs)}


_EXIT_CODE_RE = re.compile(rb"^(?:(\d{4}-\d\d-\d\d [\d:.]+) )?.*?[Ee]xtension host with pid (\d+) exited with code: (\d+)", re.M)


def _host_crashed(folder):
    """フォルダの窓の拡張ホストが落ちたままか．最後に始まった窓だけを見て（閉じた窓の古い記録を今の窓と取り違えない），0 以外の終了が記録されている時だけ落ちたとみなす．
    普通に閉じた窓の終了は 0．終了の行が無い時は断定しない（12/28 の実記録．監査 72-重大1：開き直した窓を再読み込みし続け，引き継ぎが送られなかった）"""
    H = _exthost_hist(folder, 1)
    if not H: return False
    t = max(x[1] for x in H); H = [x for x in H if x[1] == t]
    ex = {}
    with open(H[0][0], "rb") as f:
        for at, p, c in _EXIT_CODE_RE.findall(f.read()):
            if at >= t: ex.setdefault(p, c)  # 開始より前の終了は同じ番号を使った前の処理のもの（12/28 に 2 件），2 つ目以後の終了は後の処理のもの．番号の処理が今あるかは見ない：終わった後に別の処理が同じ番号を使う（監査 b74-中2）
    return all(ex.get(x[2], b"0") != b"0" for x in H)


def _exthost_exited(mark, pids=()):
    """mark の後に拡張ホスト（その窓の PID のものだけ）の終了が記録されたか＝窓の再読み込みが実際に起きたか（12/23〜12/25 の送り直し 17 件：出た 8 件は全て届き，出ない 9 件は全て届かなかった）"""
    if not pids: return False  # 窓の PID が分からない：確かめられない．他の窓の終了を証拠にしない（監査 26-重大3）
    for p in _main_logs():
        try:
            with open(p, "rb") as f:
                f.seek(mark.get(p, 0))
                if any(m.group(1) in pids for m in _EXIT_RE.finditer(f.read())): return True
        except OSError: pass
    return False


def _fg_hwnd():
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32"); u.GetForegroundWindow.restype = wintypes.HWND
    return u.GetForegroundWindow() or 0


def _poke(h, i):
    """窓 h の本体へマウスの動きの通知を 1 つ送る（クリック・打鍵なし．利用者のカーソルは動かない）．固まっていれば VS Code 自身が応答待ちのダイアログを出す．
    中央は拡張の画面（別の処理で，生きていれば応答する）が受けることがあるので，窓の本体が描く上端と左端を混ぜる"""
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32"); u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]; r = wintypes.RECT(); u.GetClientRect(h, ctypes.byref(r))
    x, y = ((r.right // 2, 8), (8, r.bottom // 2), (r.right // 2, r.bottom // 2))[i % 3]
    u.PostMessageW(h, 0x0200, 0, ((y + i % 5) << 16) | (x + i % 7))  # WM_MOUSEMOVE


def _win_hung(h):
    """窓の主の処理が応答していないか（IsHungAppWindow）"""
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32"); u.IsHungAppWindow.argtypes = [wintypes.HWND]
    return bool(u.IsHungAppWindow(h))


def _new_host(folder, old):
    """フォルダの窓で，old に無い拡張ホストが動いているか．落ちた窓は拡張ホストが先に終わっていて，同じ窓のまま開き直ると終了の行が出ない．old が空（元の番号が分からない）なら確かめられないので False"""
    try:
        import psutil
        return bool(old) and any(psutil.pid_exists(int(p)) for p in _exthost_pids(folder, 1) - set(old))
    except Exception: return False  # 読めない回は確かめられていないだけ：呼び出し元が待って読み直す


def _reloaded(folder, mark, pids):
    """窓の再読み込みが起きたか：元の拡張ホストの終了の記録か，元に無い拡張ホストの開始．既に落ちていた窓では終了の行が出ない（12/28 灯火：再読み込みは効いたのに「確かめられない」と判定した）"""
    return bool(mark and _exthost_exited(mark, pids)) or bool(folder and _new_host(folder, pids))


def _press_reload(folder, mark, pids, nm):
    """前面の VS Code の窓を再読み込みし，起きたことを確かめられれば True．打つ直前に，前面が nm の窓であることと利用者の入力が無いことを確かめ，違えば打たずに None（監査 b74-中1：呼び出し元の確認の後に記録を読む間に，入力や窓の切り替えが始まる）"""
    t = _fg_title()
    if "Visual Studio Code" not in t or not _title_has(t, nm) or _idle_s() < 5: return None
    import ctypes
    u = ctypes.windll.user32
    for k in (0x11, 0x12, 0x10): u.keybd_event(k, 0, 0, 0)
    u.keybd_event(0x7B, 0, 0, 0); u.keybd_event(0x7B, 0, 2, 0)   # Ctrl+Alt+Shift+F12：workbench.action.reloadWindow（拡張ホストに依らず効く．窓の描画が固まっていると効かない）
    for k in (0x10, 0x12, 0x11): u.keybd_event(k, 0, 2, 0)
    _mark_own()
    end = time.time() + float(os.environ.get("AROS_RELOAD_PROOF_S", "45"))  # 設計値：越えても _hang_reopen が 60 秒まで見続ける
    while mark is not None and time.time() < end:
        if _reloaded(folder, mark, pids): return True
        time.sleep(1.0)
    return False


def _hang_reopen(h, nm, still, mark=None, pids=(), folder=None):
    """固まった窓 h を，VS Code 自身の応答待ちのダイアログの Reopen で開き直す（未保存の編集は VS Code が復元する）．返り値 (状態, 説明)．
    ok 使える／busy 利用者か会話の動きがあり判定していない／alive ダイアログが出ず窓は応答している（固まったと断定しない）／hung 開き直せない／gone Reopen は押したが新しい窓がまだ出ない．
    still：前面化と押下の直前に，利用者の入力と窓の会話の動きが無いことを確かめる関数．mark・pids：待つ間に遅れて再読み込みが起きたかも見る．
    12/25 の実験（描画の処理を凍結した使い捨ての窓）：通知から 17.9 秒でダイアログが出て，押して約 5 秒で新しい窓になった．メモリ不足の下では遅れるので 60 秒ずつ待つ"""
    if folder and not pids:  # 開き直す前の拡張ホスト：開き直した後の新しいものと見分ける（全ての経路で共通．Codex 69-中1）
        try: pids = _exthost_pids(folder, 1)
        except Exception: pids = ()  # 番号が分からなくても開き直しは試す
    if _fg_hwnd() != h:  # 隠れた窓には応答待ちの検知が働かない
        if not still(): return "busy", "利用者か会話の動きがあるので前面にしない"  # 入力中の文字が VS Code へ入る（監査 hang-M2）
        _force_fg(h)
    end = time.time() + 60; i = 0; d = None
    while time.time() < end:
        d = next((x for x in _dead_dialogs() if x[3] == h), None)
        if d: break
        if mark and _reloaded(folder, mark, pids): return "ok", "遅れて再読み込みが起きた"
        _poke(h, i); i += 1; time.sleep(1.0)
    if not d: return ("hung", "応答待ちのダイアログが出ない") if _win_hung(h) else ("alive", "窓は応答しているが，再読み込みを確かめられない")
    if not still(): return "busy", "利用者か会話の動きがあるので開き直さない"
    mk = _exthost_mark()
    if not _press_until_gone(d[0], d[1], _dead_dialogs, still): return "hung", "Reopen を押してもダイアログが残る"
    end = time.time() + 60
    while time.time() < end:
        n = _find_window(nm)
        if n and (n != h or mk and _exthost_exited(mk, pids) or folder and _new_host(folder, pids)): return "ok", "固まった窓を開き直した"  # 実験では別の窓になった．同じ窓のままなら拡張ホストの終了か，新しい拡張ホストの開始で確かめる
        time.sleep(1.0)
    return "gone", "Reopen の後に新しい窓が出ない"


# ---------- 引き継ぎの前の窓の確認（届け出 8bb50c45：12/28 04:47 に仮想メモリの不足で窓の描画が落ち，切り替えの引き継ぎが死んだ 4 窓へ 1866 秒送り続けた．knowledge/DECISIONS/20261228_handover_preflight.md） ----------
_TROUBLE_RE = re.compile(rb"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\.\d+ \[error\] CodeWindow: (?:detected unresponsive|renderer process gone)", re.M)
TROUBLE_S = 3600.0  # 設計値：12/28 は落ちてから 31 分後もダイアログが残っていた．その約 2 倍
_PF_ERR = {}  # 確認が続けて例外になった回数 {テーマ: 回数}
_PF_OK, _PF_HUNG = {}, []  # 使えると確かめた時に見えていた最後の異常の時刻 {テーマ: epoch}（確かめる間に起きた新しい異常は，次に確かめる．Codex 64-中1）／固まっていると分かった窓（監視が _pf_flush で記録する）


def _win_trouble():
    """今の VS Code の記録で，窓の描画が落ちた・応答しなくなった最後の時刻（無ければ 0）．どの窓かは記録に無い"""
    try:
        p = max(_main_logs(), key=os.path.getmtime)
        with open(p, "rb") as f: m = _TROUBLE_RE.findall(f.read())
        return datetime.datetime.strptime(m[-1].decode(), "%Y-%m-%d %H:%M:%S").timestamp() + 1 if m else 0
    except (OSError, ValueError): return 0


PANE_MIN_GB = 1.0  # コミットの余裕がこれ未満なら窓を触らない．12/28 の実測：0.3〜0.8 GB では再読み込みの 8 回とも欄が白いままで，1.0 GB（12:28 テレメトリ）と 3.9 GB では動いた


def _commit_free_gb():
    """コミットの余裕（GB）．測れなければ None"""
    if os.name != "nt": return None
    try:
        import ctypes
        class M(ctypes.Structure): _fields_ = [("n", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(x, ctypes.c_ulonglong) for x in ("tp", "ap", "tpf", "apf", "tv", "av", "ae")]
        m = M(); m.n = ctypes.sizeof(m)
        return m.apf / 2 ** 30 if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)) else None
    except Exception: return None


def _mem_short():
    g = _commit_free_gb(); return g is not None and g < float(os.environ.get("AROS_PANE_MIN_GB", PANE_MIN_GB))


def _preflight(folder, frm):
    """引き継ぎの指示文を送る前に，フォルダの窓が使えるかを確かめ，止まっていれば開き直す．返り値 (状態, 説明)．ok 以外は送らない．
    止まっている証拠：ダイアログが出ている／その窓の拡張ホストが落ちたまま（_host_crashed）．どちらも無く，直近に描画の異常が記録されていれば，前面にして応答を確かめる（前面にするまでダイアログが出ない窓があった）"""
    if os.environ.get("AROS_NO_OPEN") or os.name != "nt": return "ok", ""
    nm = os.path.basename(str(folder).rstrip("/\\")); k = _hung_key(folder); t = time.time(); errs = []
    def ev(f, d=False):  # 材料は 1 つずつ調べる：どれかを読めなくても，残りの材料が示す停止を見落とさない（Codex 69-重大1）
        try: return f()
        except Exception as e: errs.append(e); return d
    if _mem_short(): return "busy", f"仮想メモリの余裕が {PANE_MIN_GB:.0f} GB 未満で，開いても欄が動かない"
    h = ev(lambda: _find_window(nm, hung=True) if _vscode_folder_unique(folder) else None, None)
    if not h and not errs: return "ok", ""  # 窓が無い・決められない：これまでどおり focus_folder に任せる
    def host_dead(): return _host_crashed(folder)
    def proof(): return any([ev(lambda: bool(h) and _win_hung(h)), ev(lambda: bool(h) and any(x[3] == h for x in _dead_dialogs())), ev(host_dead)])  # 全て調べる（途中で打ち切らない）
    dead = proof()
    try:  # 復旧までの全てを同じ保護に入れる（Codex 67-重大1）
        tr = ev(_win_trouble, 0)
        if errs and not dead: raise errs[0]  # 止まっているかを確かめきれない：呼び出し元の回数の扱いに任せる
        if not h: return "busy", "拡張ホストが終わっていて，窓を調べられない"
        if not dead and not (t - tr < TROUBLE_S and tr > _PF_OK.get(k, 0)): return "ok", ""
        last = _folder_last(folder, frm); still = lambda: _idle_s() >= 5 and _folder_last(folder, frm) <= last
        if t - last < 60 or not still(): return ("busy", "窓が止まっているが，利用者か会話の動きがある") if dead else ("ok", "")
        return _preflight_check(folder, frm, h, nm, k, tr, dead, still, lambda: ev(host_dead, None))
    except Exception as e:  # 止まっていると分かっている窓へは，復旧の例外が何回続いても送らない（Codex 66-重大1）
        if not (dead or proof()): raise
        print(f"{now()} 止まった窓の復旧で例外（送らずに待つ）：{type(e).__name__}: {e}", file=sys.stderr); return "busy", f"止まった窓の復旧で例外：{type(e).__name__}"


def _preflight_check(folder, frm, h, nm, k, tr, dead, still, host_dead=lambda: False):
    if gui_acquire(f"AROS 引き継ぎの前に窓を確かめる（{nm}）", minutes=5) is False: return ("busy", "窓が止まっているが，画面が使用中") if dead else ("ok", "")  # 止まっていると分かっている窓へは送らない（Codex 64-重大1）
    try:
        with _keep_input():
            state, why = _hang_reopen(h, nm, still, None, (), folder)
            hd = host_dead() if state == "alive" else False  # None＝読めない
            if hd is None and dead: state, why = "busy", "止まっていた窓の拡張ホストを確かめ直せない"  # 送らずに待つ（監査 72-中1）
            elif hd:  # 窓は応答するが拡張ホストが落ちたまま：送っても会話にならない（12/28 灯火 12:44）．再読み込みで始め直す
                pids = _exthost_pids(folder, 1)
                if not still() or not focus_folder(folder)[0] or "Visual Studio Code" not in _fg_title() or not _title_has(_fg_title(), nm): state, why = "busy", "拡張ホストが落ちているが，前面にできない"
                elif not still(): state, why = "busy", "拡張ホストが落ちているが，利用者か会話の動きがある"  # 前面化は最長 90 秒かかり，その間に入力が始まる（監査 72-中2）
                else:
                    done = _press_reload(folder, _exthost_mark() or {}, pids, nm)
                    state, why = ("ok", "落ちた拡張ホストを再読み込みで始め直した") if done else ("busy", "拡張ホストが落ちているが，利用者の操作が始まった" if done is None else "再読み込みしても拡張ホストが始まらない")
            if state == "ok" and not (still() and focus_folder(folder)[0] and _window_ready(nm, float(os.environ.get("AROS_RELOAD_WAIT", "90")))): state, why = "gone", why + "が，まだ使えない"
    finally: gui_release()
    if state == "hung": _PF_HUNG.append((folder, frm, h, why))
    elif state in ("ok", "alive"): _PF_OK[k] = tr; return "ok", why
    return state, why  # 確かめる途中の busy も送らない：待つ間に止まったと分かっていることがある（Codex 65-重大2）．利用者の操作が続くだけなら，次の回は確かめる前に ok で戻る


def _gui_lost(m): return "：未成立（画面は " in m and "が使用中" in m  # 画面の錠を他の会話に取られて送らなかった


def _pf_held(m, o):
    """結果 m が「窓が使えないので送らなかった」なら True．送っていないので，呼び出し元は試行の回数に数えない（数えると，窓が直る前に上限を使い切り，直った後も再開しない．Codex 65-重大1）．
    次に試す時刻を o["pf_next"] に置く：60 秒おき，4 回目から倍にして 30 分まで延ばす（確かめるたびに最長 2 分ほど監視を占めるため）"""
    if "：未成立（窓が使えない" not in m: o.pop("pfn", None); o.pop("pf_next", None); return False
    if "仮想メモリの余裕" in m: o["pf_next"] = time.time() + 300; return True  # 画面を使わない確認なので間隔を延ばさない：余裕が戻った時を逃さない
    o["pfn"] = o.get("pfn", 0) + 1; o["pf_next"] = time.time() + min(60 * 2 ** min(max(o["pfn"] - 3, 0), 5), 1800); return True


def _pf_flush(st, log):
    """引き継ぎの前の確認で固まっていた窓を記録し，そのテーマへの送信を控える"""
    for x in list(_PF_HUNG):
        try: _hung_note(st, *x, log); _PF_HUNG.remove(x)
        except Exception as e: log.append(f"{now()} 固まった窓の記録で例外（次の周回でやり直す）：{type(e).__name__}: {e}")  # 記録できるまで残す（Codex 64-中2）
    del _PF_HUNG[:-20]


def _hung_key(folder): return os.path.normcase(os.path.abspath(str(folder)))


def _hung_hold(st, folder):
    """固まった窓のテーマへ送るのを控えるか．窓が替わるか，次に試す時刻になれば送る（固まったと誤っても送信は止まり続けない）．保管庫を握る古い本体がある間は，どのテーマへも送らない"""
    if st.get("vsstale"): return True
    o = (st.get("hung") or {}).get(_hung_key(folder)) if folder else None
    return bool(o) and time.time() < o.get("next", 0) and _hwnd_alive(o.get("hwnd"))


def _hung_note(st, folder, frm, h, why, log, resp=False):
    """窓を固まっていると記録し，次に送る時刻を倍に延ばす．周回は状態を読み直すので，ここで保存する．resp：窓は応答するが会話が始まらない（応答を使える証拠にしない）"""
    H = st.setdefault("hung", {}); k = _hung_key(folder); t = time.time(); past = (st.get("hung_n") or {}).get(k) or {}
    n = (H.get(k) or {}).get("n") or (past.get("n", 0) if t - past.get("t", 0) < HUNG_KEEP_S else 0)  # 応答したと見て記録を消した後にまた届かなければ，控えを 30 分へ戻さない（監査 30-5）
    st.setdefault("hung_n", {})[k] = {"n": n + 1, "t": t}
    H[k] = {"n": n + 1, "t": t, "since": (H.get(k) or {}).get("since") or now(), "next": t + min(HUNG_SEND_S * 2 ** min(n, 10), HUNG_SEND_MAX), "probe": t + HUNG_PROBE_S, "hwnd": h, "frm": frm, "folder": folder, "why": why, "resp": bool(resp)}
    jsave(ACCT_F, st)
    log.append(f"{os.path.basename(k)} の窓は{'使えない' if resp else '固まっている'}（{why}）：このテーマへの送信を {datetime.datetime.fromtimestamp(H[k]['next']).strftime('%H:%M')} まで控え，開き直しを {HUNG_PROBE_S / 60:.0f} 分ごとに試す")


# ---------- VS Code の本体が消えたときの復旧（届け出 d4994b32：12/26 03:43 に本体が消え，5 テーマの窓が閉じたまま戻らなかった） ----------
# 設計：knowledge/DECISIONS/20261226_vscode_main_gone.md．秒数・回数は設計値（根拠は各行）
MG_WHY = "VS Code の終了"
MG_ACTIVE_S = 600.0    # 消える直前のこの秒数に発言があれば，動いていたテーマとみなす
MG_KEEP_S = 86400.0    # 続行の印のある会話は，この秒数以内の発言で動いていたとみなす（背景の処理の完了を待つ会話は 10 分以上黙る）．消失の前の観測がこれより古ければ戻さない
MG_GRACE_S = 120.0     # 検知・新しい本体の起動からこの秒数は待つ（利用者の開き直し・更新による開き直りに重ねない）
MG_RETRY_S, MG_TRIES, MG_TTL_S = 600.0, 3, 6 * 3600.0  # 画面の錠・負荷で未成立ならやり直す（票の無いテーマは孤立の見張りの対象外で，1 回で諦めると止まったままになる）．期限は送り直しと同じ
MG_LOOP_N = 3          # 1 時間にこの回数を超えて消えたら自動の復旧を止める（起動と落下の繰り返しの防止）
MG_CLOSE_S = 1800.0    # 本体が生きているのに窓が 1 つも無い時，この秒数は本体の終了を待つ（12/26 は窓が消えてから本体が消えるまで 29 秒）．過ぎれば人が全て閉じたとみなして忘れる
_MG_HOLD = False       # 起動と落下の繰り返しで自動の復旧を止めている間は真（_main_gone_tick が毎周決める）．窓を開き得る他の自動の再開も止める（監査 33-重大2）


def _code_windows():
    """見えている VS Code の窓 [(題名, 本体の PID)]．窓の持ち主の処理が本体である（Electron の窓は本体の処理が作る）"""
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32"); out = []; P = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    u.EnumWindows.argtypes = [P, wintypes.LPARAM]; u.IsWindowVisible.argtypes = [wintypes.HWND]; u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]; u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    def cb(h, _):
        if u.IsWindowVisible(h):
            b = ctypes.create_unicode_buffer(512); u.GetWindowTextW(h, b, 512)
            if "Visual Studio Code" in b.value:
                c = ctypes.create_unicode_buffer(64); u.GetClassNameW(h, c, 64); d = wintypes.DWORD(); u.GetWindowThreadProcessId(h, ctypes.byref(d))
                if c.value.startswith("Chrome_WidgetWin") and d.value: out.append((b.value, d.value))  # ブラウザの頁の題名に同じ語があっても，下の処理名の照合で除く
        return True
    if not u.EnumWindows(P(cb), 0): raise OSError("窓の一覧を読めない（EnumWindows）")  # 失敗を「窓が無い」と誤らない
    return out


def _code_mains():
    """窓を見ずに，VS Code の本体の [PID, 作成時刻] の一覧を処理の一覧から決める．親も Code.exe のもの・役割つきの子・拡張のサーバを除く．最も古いものと，画面・描画の子を持つもの（別の --user-data-dir の本体．監査 45-中1）を返す：窓を開く依頼を渡して終わるだけの 2 つ目の実行は，その子を持たない（監査 46-重大3）"""
    def body(pid):
        for c in C:
            if par.get(c) != pid: continue
            try:
                if any(re.match(r"--type=(gpu-process|renderer|utility)$", x) for x in C[c].cmdline()[1:]): return True
            except psutil.Error: pass
        return False
    import psutil
    C, par, out = _code_roots()
    return [[pid, t] for i, (t, pid, _) in enumerate(sorted(out)) if i == 0 or body(pid)]


def _code_roots():
    """(Code.exe の処理 {PID: 処理}, 親の表, 本体の候補 [(作成時刻, PID, 引数)])．候補は親が Code.exe でなく，役割つきの子でも拡張のサーバでもないもの"""
    import psutil
    C = {p.info["pid"]: p for p in psutil.process_iter(["pid", "name"]) if (p.info["name"] or "").lower() == "code.exe"}; par = _ppid_map(); out = []
    for pid, p in C.items():
        if par.get(pid) in C: continue
        try: a = p.cmdline(); t = p.create_time()
        except psutil.Error: continue
        try: node = p.environ().get("ELECTRON_RUN_AS_NODE")  # 拡張のサーバの印．利用者が .js を開いた本体と，引数の形では区別できない（監査 44-中1）
        except (psutil.Error, OSError): node = any(re.search(r"[\\/]extensions[\\/]", x) for x in a[1:2])
        if a and not node and not any(x.startswith("--type=") for x in a[1:]): out.append((t, pid, a))
    return C, par, out


# ---------- 窓の無い古い本体が保管庫を握り，Claude の欄が全窓で白くなる障害（届け出 a92b5048：12/28 01:39〜02:15．効果の無い再読み込みと送信を繰り返した） ----------
# 設計：knowledge/DECISIONS/20261228_stale_main.md
STALE_AGE_S = 120.0    # 起動からこの秒数は数えない（窓を開く依頼を渡して終わる実行・起動の途中の本体）
STALE_LOOK_S = 60.0    # 処理の一覧を見る間隔
STALE_ASK_S = 300.0    # 持ち主を問い合わせ直す間隔（CPU 100% の実測で 1 回 3〜120 秒．周回を止めないよう背景の糸で行う）
STALE_FREE_S = 1800.0  # 古い本体が消えても，見えている本体が替わらなければ欄は戻らなかった（12/28）．替わらないまま過ぎたら，通常の送信へ戻して確かめる
_STALE = {"look": 0.0, "ask": 0.0, "busy": False, "got": None}


def _lock_holders(files):
    """files を開いている処理 {PID: 作成時刻}（Restart Manager．読み取りだけ）．調べられなければ OSError"""
    import ctypes
    from ctypes import wintypes as w
    class UP(ctypes.Structure): _fields_ = [("pid", w.DWORD), ("t", w.FILETIME)]
    class PI(ctypes.Structure): _fields_ = [("p", UP), ("app", w.WCHAR * 256), ("svc", w.WCHAR * 64), ("typ", ctypes.c_int), ("st", w.ULONG), ("ts", w.DWORD), ("rs", w.BOOL)]
    r = ctypes.WinDLL("rstrtmgr"); s = w.DWORD(); e = r.RmStartSession(ctypes.byref(s), 0, ctypes.create_unicode_buffer(33))
    if e: raise OSError(f"RmStartSession {e}")
    try:
        e = r.RmRegisterResources(s, len(files), (w.LPCWSTR * len(files))(*files), 0, None, 0, None)
        if e: raise OSError(f"RmRegisterResources {e}")
        n = w.UINT(32); need = w.UINT(); b = (PI * 32)(); e = r.RmGetList(s, ctypes.byref(need), ctypes.byref(n), b, ctypes.byref(w.DWORD()))
        if e: raise OSError(f"RmGetList {e}")
        return {b[i].p.pid: ((b[i].p.t.dwHighDateTime << 32) + b[i].p.t.dwLowDateTime) / 1e7 - 11644473600 for i in range(n.value)}
    finally: r.RmEndSession(s)


def _default_profile(a):
    """引数 a の本体が既定の保管庫（%APPDATA%/Code）を使うか．--user-data-dir で既定の場所を明示した起動も含む（Codex 60-中2）"""
    v = next((x.split("=", 1)[1] if "=" in x else a[i + 1] if i + 1 < len(a) else "" for i, x in enumerate(a) if x.split("=", 1)[0] == "--user-data-dir"), None)
    f = lambda q: os.path.normcase(os.path.realpath(q))
    return not v or f(v.strip('"')) == f(os.path.join(os.environ.get("APPDATA", ""), "Code"))


def _stale_cands():
    """(窓の無い本体 [[PID, 作成時刻]], 見えている本体 [[PID, 作成時刻]])．別のプロファイルの本体は保管庫が違うので除く"""
    vis = {pid for _, pid in _code_windows()}; R = [(pid, t) for t, pid, a in _code_roots()[2] if _default_profile(a)]
    return [[p, t] for p, t in R if p not in vis and time.time() - t > STALE_AGE_S], [[p, t] for p, t in R if p in vis]


def _stale_ask(cands):
    """cands のうち，本人かその子孫が保管庫の LOCK を開いているものの一覧．持ち主の本体を決められなければ OSError（空の答えは「解放された」と読まれる）"""
    D = os.path.join(os.environ.get("APPDATA", ""), "Code"); fs = [f for f in (os.path.join(D, "Local Storage", "leveldb", "LOCK"), os.path.join(D, "Service Worker", "Database", "LOCK")) if os.path.exists(f)]
    if not fs: return []
    H = _lock_holders(fs); C, par, out = _code_roots(); ids = {c[0] for c in cands}; roots = ids | {p for _, p, _ in out}; hit, lost = set(), []  # 親子の表は問い合わせの後に取る：問い合わせは数分かかり，その間に生まれた持ち主を前の表では辿れない（Codex 61-重大1）
    for h, ct in H.items():
        q, seen = h, set()
        while q and q not in roots and q not in seen: seen.add(q); q = par.get(q)
        if _proc_gone(h, ct, 0.01) or q not in roots and (h in C or h not in par): lost.append(h)  # 終わった・親が先に消えた持ち主．VS Code でない処理（ウイルス対策など）は数えない
        elif q in ids: hit.add(q)
    if lost and not hit: raise OSError(f"持ち主 {lost} の本体を決められない")
    return [c for c in cands if c[0] in hit]


def _stale_say(msg):
    """欄が全窓で白い間はどの会話も知らせられないので，画面に 1 回だけ出す（前面を奪わない）"""
    import ctypes
    threading.Thread(target=lambda: ctypes.windll.user32.MessageBoxW(None, msg, "AROS：VS Code の障害", 0x30 | 0x40000), daemon=True).start()


def _stale_tick(st, log):
    """窓の無い古い本体が保管庫を握っていると確かめたら，全テーマへの送信と再読み込みを止めて知らせる（_hung_hold が見る）．処理は終わらせない：未保存の編集を持ち得る"""
    if os.environ.get("AROS_NO_OPEN") or os.name != "nt": return
    t = time.time(); o = st.get("vsstale"); got, _STALE["got"] = _STALE["got"], None
    def end(why): del st["vsstale"]; jsave(ACCT_F, st); log.append(f"保管庫を握っていた古い VS Code の本体（PID {o['old'][0]}）：{why}ので送信を再開する")
    if o:
        gone = _proc_gone(*o["old"]); b0 = o.get("live")
        if got and o["old"] in got[0] and got[1]: o["live"] = got[1]  # 握られていると確かめた時に開いていた本体は白い．確かめる前に替えると，解放の後の開き直しまで白いと数える（Codex 61-中1）
        if gone and not (got and o["old"] not in got[0]) and "freed" not in o and o.get("seen"): o["live"] = o["seen"]  # 解放を確かめないまま古い本体が終わった：生きている間に開いた本体も白い
        if o.get("live") != b0: jsave(ACCT_F, st)
        if gone or got and o["old"] not in got[0]: free = True  # 本体が残っても，握っていた子だけが終われば解ける（Codex 60-重大1）
        else: free = "freed" in o and got is None  # 問い合わせの答えが無い周回は，前の判断のまま
        if free != ("freed" in o):
            if free: o["freed"] = t
            else: del o["freed"]
            jsave(ACCT_F, st)
        if free:
            if not o.get("live") or all(_proc_gone(*b) for b in o["live"]): return end("解けた後に VS Code が開き直された")
            if t - o["freed"] > STALE_FREE_S: return end(f"解けてから {STALE_FREE_S / 60:.0f} 分たった")
            if gone: return
    if t - _STALE["look"] >= STALE_LOOK_S:
        _STALE["look"] = t; cands, live = _stale_cands()
        if o:
            if any(b[0] == o["old"][0] for b in live): return end("窓が現れた")
            if "freed" not in o and live and live != o.get("seen"): o["seen"] = live; _STALE["ask"] = 0.0; jsave(ACCT_F, st)  # 開き直された：間隔を待たずに問い合わせ直す
            cands = [o["old"]]
        if cands and (live or o) and not _STALE["busy"] and t - _STALE["ask"] >= STALE_ASK_S:
            _STALE.update(ask=t, busy=True)
            def ask():
                try:
                    r = _stale_ask(cands)
                    if r or not o or not _proc_gone(*o["old"]): _STALE["got"] = (r, live)  # live：問い合わせを始めた時に見えていた本体．古い本体が途中で終わった時の「持ち主なし」は，生きている間に解放された証拠にならない
                except Exception as e: print(f"{now()} 保管庫の持ち主を調べられない：{type(e).__name__}: {e}", file=sys.stderr)
                finally: _STALE["busy"] = False
            try: threading.Thread(target=ask, daemon=True).start()
            except Exception as e:  # 仮想メモリの不足では糸を作れない（RuntimeError）．busy を残すと二度と問い合わせず，控えが解けない（Codex 63-中1）
                _STALE["busy"] = False; print(f"{now()} 保管庫の持ち主の問い合わせを始められない（次の間隔でやり直す）：{type(e).__name__}: {e}", file=sys.stderr)
    if o or not got or not got[0]: return
    cands, live = _stale_cands(); old = next((c for c in got[0] if c in cands), None)  # 問い合わせの間に変わり得るので，今の一覧と照らす
    if old and live:
        o = st["vsstale"] = {"old": old, "live": got[1], "seen": live, "since": now()}; jsave(ACCT_F, st)
        if live != got[1]: _STALE["ask"] = 0.0  # 問い合わせの間に開き直された（Codex 62-重大1）
        log.append(f"窓の無い古い VS Code の本体（PID {old[0]}）が保管庫を握っている：Claude の欄が白くなるので，全テーマへの送信を控える"); _stale_say(_stale_msg(o))


def _stale_msg(o):
    return f"窓の無い古い VS Code の本体（PID {o['old'][0]}）が保管庫を握り，Claude の欄が全ての窓で白くなる．直し方：作業を保存して VS Code の窓を全て閉じ，タスク マネージャーで残った Code.exe を終わらせ，VS Code を開き直す．それまで AROS は自動の送信を控える（{o['since']} から）"


def _proc_gone(pid, ct, tol=2.0):
    """作成時刻が ct の処理 pid がもう無いか（tol：同じ処理とみなす時刻の差の秒）．調べられない時は「在る」とみなす（誤って復旧を始めない）"""
    try: import psutil
    except ImportError: return False
    try: return abs(psutil.Process(int(pid)).create_time() - ct) > tol
    except psutil.NoSuchProcess: return True
    except Exception: return False


def _keep_marked(sid):
    d = os.environ.get("AROS_KEEP_DIR") or (None if os.environ.get("AROS_STATE_DIR") else CFG.get("keep_dir"))
    return bool(d) and os.path.isfile(os.path.join(d, str(sid)))


def _theme_conv(r, idx, gone):
    """稼働中のテーマ r の担当の会話と，テーマの最後の発言（退いた会話は除く．内部エージェントを含む）・最後の応答の時刻．対象外は None．読めない時は例外を上げ，呼び出し元が次の周回で調べ直す（監査 39-中3）"""
    if not os.path.exists(pj_path(r)) or jload(pj_path(r)).get("state", "active") != "active": return None
    E = [e for e in _theme_entries(r, *idx, gone) if e[1] not in gone]
    if not E: return None
    n = _RD[0]
    mt, sid, p, cwd = _pick_conv(E, gone); sub = _subs_mtime(E)
    x = {"sid": sid, "jsonl": p, "cwd": r, "root": r, "last": max(sub, _max_t(E, lambda e: min(e[0], last_activity(e[2])))), "reply": max(sub, _max_t(_fresh(E), lambda e: _last_reply_t(e[2]), 60.0))}  # 応答の時刻は書き込みより前．60 秒は時計の合わせ直しの余裕
    if _RD[0] != n: raise _RD[1]  # 時刻を読めなかった：既定の値で決めない（監査 40-中1）
    return x


_MG_PATHS = []  # 見張りが知っているテーマの一覧．記録のフォルダの名が衝突するテーマの有無を調べる
_MG_DB = []  # テーマの一覧を読めないことを知らせた印（読めれば消す）


BOOT_S = 600.0  # 設計値：監視の開始からこの秒数だけ復旧を先にする．5 テーマを戻すのに 12/28 は 4 分かかった．その約 2 倍
_BOOT = {"t": time.monotonic(), "quota": False}  # 監視の開始の時刻・使用率の段を 1 回でも終えたか


def _boot_since():
    """復旧を先にする期限の起点を，この PC の起動の後で監視が最初に始まった時刻にそろえる：監視が起動し直すたびに期限が延びない（監査 38・39・42 の中7）"""
    f = os.path.join(STATE_DIR, "boot0.json")
    try:
        import psutil; b = psutil.boot_time(); t = time.time()
        try: o = jload(f); same = abs(o["boot"] - b) < 60 and 0 <= t - o["t"]
        except Exception: same = False  # 無い・壊れている
        if same: _BOOT["t"] = time.monotonic() - (t - o["t"])
        else: jsave(f, {"boot": b, "t": t})
    except Exception: pass  # 分からなければ，この監視の開始から数える


def _boot_wait(st):
    """監視の開始の直後で，使用率を待たずに戻せる会話が残っているか（票 42）．停止の印で待つものは，使用率の段が古い印を外すまで戻せないので数えない．
    消えたテーマをまだ調べられていない間（vslost）も待つ．窓が使えず先の時刻まで試さないものは数えない（票 42 の監査 中1・低2）"""
    if _BOOT["quota"] or time.monotonic() - _BOOT["t"] > BOOT_S or _MG_HOLD or st.get("vsstale") or CFG.get("main_gone_recover") is False: return False
    if st.get("vslost"): return True
    Q = st.get("vsgone"); lim = time.time() + MG_GRACE_S + 30  # 検知の直後の待ち（120 秒）は含め，画面を使わない保留（300 秒先）は含めない
    return isinstance(Q, dict) and any(isinstance(o, dict) and not o.get("wait_quota") and not o.get("n") and (o.get("next") or 0) <= lim for o in Q.values())


def _pc_restarted(seen):
    """最後の観測の後に PC が起動し直されたか．分からなければ False"""
    try: import psutil; return psutil.boot_time() > seen
    except Exception: return False


def _main_gone_tick(st, log, tnow=None):
    """窓のあるテーマごとに本体の PID・作成時刻を覚え，本体が消えたら，直前まで動いていたテーマの窓と会話を 1 周に 1 件ずつ戻す．
    人が窓を 1 つ閉じた時は本体が残るので何もしない．本体ごと閉じた時は落ちた時と記録で区別できないため，動いていた会話が無ければ何もしない．config の main_gone_recover=false で止められる"""
    global _MG_HOLD
    tnow = time.time() if tnow is None else tnow; off = bool(os.environ.get("AROS_NO_OPEN")) or os.name != "nt"; h0 = st.get("vsmain_hist")
    _MG_HOLD = not off and len([t for t in h0 if isinstance(t, (int, float)) and tnow - t < 3600] if isinstance(h0, list) else []) > MG_LOOP_N  # 復旧の設定・この後の例外と独立に，記録から先に決める（監査 35-中2）
    if off: return
    rec_on = CFG.get("main_gone_recover") is not False  # 切っても，消失の検知と回数の記録は続ける（他の再開の抑止に使う．監査 36-重大3）
    M = st.get("vsmain"); Q = st.get("vsgone"); dirty = False
    if not isinstance(M, dict): M = st["vsmain"] = {}
    if not isinstance(Q, dict): Q = st["vsgone"] = {}
    L = st["vslost"] if isinstance(st.get("vslost"), dict) else {}  # 消失を数えたが，戻す対象をまだ調べていないテーマ
    # 既知の本体の消失は，窓・テーマの一覧・会話の索引より先に数えて残す：どれを読めなくても落下の回数を落とさない（監査 37・38-重大2）
    seen_ = []  # [PID, 作成時刻, 消えたか]．同じ本体の生死は 1 周に 1 回だけ調べ，2 つの記録にあっても 1 回と数える（監査 46-中2）
    def gone_(pid, ct):
        for p_, c_, g_ in seen_:
            if p_ == pid and abs(c_ - ct) < 2: return g_
        seen_.append([pid, ct, bool(_proc_gone(pid, ct))]); return seen_[-1][2]
    H = [t for t in st.get("vsmain_hist", []) if tnow - t < 3600]
    if len(H) != len(st.get("vsmain_hist", [])): st["vsmain_hist"] = H; dirty = True
    lost = {k: M.pop(k) for k, o in list(M.items()) if gone_(o["pid"], o["ct"])}
    lw = st.get("vsloose") or []; lw = [lw] if lw and not isinstance(lw[0], list) else lw  # テーマの分からない本体の一覧（監査 43-重大3・45）．0.5.12 は 1 つだけを持つ
    loose = [b for b in lw if not gone_(*b)]; fell = len(loose) < len(lw); st["vsloose"] = loose
    if not loose: del st["vsloose"]
    def keep_(bs):
        new = [b for b in bs if b[0] not in {x[0] for x in loose}]; loose.extend(new)
        if new: st["vsloose"] = loose
        return bool(new)
    if lost or fell:
        H.extend([tnow] * sum(g_ for *_, g_ in seen_)); _MG_HOLD = len(H) > MG_LOOP_N; st["vsmain_hist"] = H; L.update({k: dict(o, t=tnow) for k, o in lost.items()}); st["vslost"] = L; jsave(ACCT_F, st)
    try: wins = _code_windows()
    except Exception:  # 窓を読めない間も，新しい本体を処理の一覧から覚え，次の消失を数える．テーマとの対応と復旧は，窓を読めるまで待つ
        if keep_(_code_mains()): jsave(ACCT_F, st)
        raise
    _step("本体と窓"); pids = {pid for _, pid in wins}; made = {}
    for pid in pids:
        c = _proc_created(pid)
        if c and c[0].startswith("code"): made[pid] = c[1]
    here = {}
    try:
        paths = [t["path"] for t in sdb().execute("select path from themes")]; _MG_DB.clear()
        if paths != st.get("vspaths"): st["vspaths"] = paths; dirty = True
    except (sqlite3.Error, OSError) as e:  # 一覧を読めない間は前の一覧で続ける：新しい本体を覚えないと次の消失を数えられない
        paths = list({os.path.normcase(os.path.abspath(q)): q for q in [*(st.get("vspaths") or []), *(o["root"] for D_ in (M, lost, L, Q) for o in D_.values())]}.values())  # 更新の直後で前の一覧が無くても，覚えている本体を忘れない（監査 39-重大2）．消えた本体・復旧待ちのテーマも含める（監査 40-重大1）
        if paths != st.get("vspaths"): st["vspaths"] = paths; dirty = True  # 本体の生死と独立に，次の周回へ残す
        if not _MG_DB: _MG_DB.append(1); log.append(f"テーマの一覧を読めない（{type(e).__name__}: {e}）：前の一覧 {len(paths)} 件で本体の見張りを続ける")
    _MG_PATHS[:] = paths
    for title, pid in wins:
        fs = [q for q in paths if _title_has(title, os.path.basename(q.rstrip("/\\")))]
        if len(fs) == 1 and pid in made: here[os.path.normcase(os.path.abspath(fs[0]))] = (fs[0], pid)  # 決められなければ触れない
    for k, o in list(M.items()):  # 残っているのは本体が生きているテーマだけ．生きている間は消えたとみなさない（監査 33-重大1：窓の不在 5 分で復旧を始めていた）
        w = here.get(k)
        if w and w[1] == o["pid"]:
            if o.pop("closed_t", None) is not None: dirty = True
            if tnow - o["seen"] >= 60: o["seen"] = tnow; dirty = True
            continue
        if "closed_t" not in o: o["closed_t"] = tnow; dirty = True  # 本体が落ちる途中は窓が数十秒かけて順に消える（12/26 は 29 秒）：すぐには人が閉じたとみなさない
        if tnow - o["closed_t"] > (120 if o["pid"] in pids else MG_CLOSE_S): del M[k]; dirty = True
    for k, (r, pid) in here.items():
        if k not in M: M[k] = {"root": r, "pid": pid, "ct": made[pid], "seen": tnow}; dirty = True
    bound = {o["pid"] for o in M.values()}
    if _MG_DB and keep_([pid, ct] for pid, ct in made.items() if pid not in bound): dirty = True  # テーマの一覧を一度も読めていなくても，本体の消失を数える（監査 45-重大2）
    if any(b[0] in bound for b in loose):  # テーマに結び付けて覚えるまでは消さない（監査 44-中2）
        loose[:] = [b for b in loose if b[0] not in bound]; dirty = True
        if not loose: del st["vsloose"]
    idx = gone = None
    if L:
        if dirty: jsave(ACCT_F, st)  # 消失の回数・対象と，新しい本体の観測は，復旧の対象を調べる前に残す．調べる処理が落ち続けても回数は正しく増え，次の周回で続きから調べる（監査 37-重大2）
        act, rest, err = [], [], {}; _step("本体と窓"); idx, gone = (_conv_index(tnow), _rot_retired()) if rec_on else (None, None); _step("会話の一覧")
        for k, o in L.items() if rec_on else ():
            nm = os.path.basename(o["root"].rstrip("/\\"))
            try: x = _theme_conv(o["root"], idx, gone)
            except Exception as e:  # 1 テーマの失敗で他のテーマの復旧を止めない．失敗したものだけ残し，期限まで次の周回で調べ直す（監査 38-中1）
                if tnow - o["t"] <= MG_TTL_S: err[k] = o
                if not o.get("err") or k not in err: log.append(f"{nm} の会話を調べられない（{type(e).__name__}: {e}）：" + ("次の周回で調べ直す" if k in err else "期限（6 時間）を過ぎたので戻さない"))
                o["err"] = 1; continue
            old = o["t"] - o["seen"] > MG_KEEP_S
            run = x and not old and x["last"] >= o["seen"] - (MG_KEEP_S if _keep_marked(x["sid"]) else MG_ACTIVE_S)
            if run: q = Q.get(k) or {"root": o["root"], "n": 0}; q.update(t=o["t"], seen=o["seen"], next=o["t"] + (0 if _pc_restarted(o["seen"]) else MG_GRACE_S)); Q[k] = q; act.append(nm)
            else: rest.append(nm)
        if act or rest or not err: log.append("VS Code の本体が消えた：" + ("戻す＝" + "，".join(act) if act else "動いていた会話が無いので何もしない" if rec_on else "復旧の設定が切ってあるので戻さない") + ("．戻さない（会話は動いていなかった）＝" + "，".join(rest) if act and rest else ""))
        st.pop("vslost", None); dirty = True
        if err: st["vslost"] = err
    if dirty: jsave(ACCT_F, st)
    _MG_HOLD = len(H) > MG_LOOP_N
    if _MG_HOLD:
        if Q and not st.get("vsgone_stop"): st["vsgone_stop"] = now(); jsave(ACCT_F, st); log.append(f"VS Code の本体が 1 時間に {len(H)} 回消えた：自動の復旧を止める（1 時間の回数が {MG_LOOP_N} 回以下に戻れば続ける）")
        return
    if st.pop("vsgone_stop", None): jsave(ACCT_F, st)
    if not rec_on or st.get("vsstale"): return  # 保管庫が握られている間は，窓を開いても欄が白い（届け出 a92b5048）
    due = sorted((k for k, o in Q.items() if tnow >= o["next"]), key=lambda k: (not _prio(Q[k]["root"]), Q[k]["t"], k))
    if not due: return
    _step("会話を調べる")
    if idx is None: idx, gone = _conv_index(tnow), _rot_retired()
    pend = _pending_all(); _step("会話の一覧"); marks = _pace_marks(); paced = {str(s).lower() for s in marks} | {idx[1](o["cwd"]) for o in marks.values() if o.get("cwd")}
    def drop(k, why): del Q[k]; jsave(ACCT_F, st); log.append(f"{os.path.basename(k)} の復旧：{why}")
    for k in due:
        o = Q[k]; w = here.get(k)
        try: x = _theme_conv(o["root"], idx, gone)
        except Exception as e:
            if tnow - max(o["t"], o.get("held", 0)) > MG_TTL_S: drop(k, f"会話を調べられないまま期限（6 時間）を過ぎた（{type(e).__name__}）")
            else: o["next"] = tnow + MG_RETRY_S; o["why"] = f"{type(e).__name__}: {e}"[:300]; jsave(ACCT_F, st)
            continue
        if tnow - max(o["t"], o.get("held", 0)) > MG_TTL_S: drop(k, "期限（6 時間）を過ぎたので列から外す"); continue
        if o["n"] >= MG_TRIES: drop(k, f"{MG_TRIES} 回試して成立しなかった（最後：{o.get('why', '')}）．作業票があれば孤立の見張りが続ける"); continue
        if not x: drop(k, "稼働中の会話が無い"); continue
        if w and tnow - made[w[1]] < MG_GRACE_S: continue  # 新しい本体が立ち上がる途中
        ref = made[w[1]] if w and made[w[1]] > o["seen"] else o["t"]
        if x["reply"] > ref: drop(k, "会話は既に動いている"); continue
        if x["sid"] in pend or (x["last"] > ref and tnow - x["last"] < 300): continue  # 受領待ちの交代・利用者の送信の直後：次の周回で見直す
        hold = os.path.exists(QUOTA_STOP) or k in paced or x["sid"] in paced or x["sid"] in (st.get("limits") or {})
        if hold and not _BOOT["quota"]:  # 停止の印は PC が落ちる前の古いものかもしれない：使用率の段が見直すまで列に残す（外すと誰も戻さない）
            if not o.get("wait_quota"): o["wait_quota"] = True; jsave(ACCT_F, st)
            continue
        if o.pop("wait_quota", None): jsave(ACCT_F, st)
        only = "配分・利用制限で停止中．再開はその見張りが行う" if hold else "利用者の返答を待っている会話" if _awaits_user(x["jsonl"]) else ""
        if only and w: drop(k, f"窓は戻っている（{only}）"); continue
        if _idle_s() < 5 or gui_busy() or not screen_usable(): return  # 画面が使えるまで待つ（回数に数えない）
        _step("会話を調べる"); o["n"] += 1; o["next"] = tnow + MG_RETRY_S; jsave(ACCT_F, st)  # 外部の操作の前に保存する（周回は状態を読み直す）
        if only:
            try: ok_, why = focus_folder(x["root"])
            finally: gui_release()
            why = f"窓だけを開いた（{only}）" if ok_ else "窓を開く：未成立（" + why + "）"
        else:
            why = orphan_resume(x, MG_WHY); ok_ = any(m in why for m in ("：成立．", "交代済み", "受領済み", "続けている", "送り直す）"))
        _step("窓と会話の再開")
        if ok_: drop(k, why)
        else:
            o["why"] = why[:300]; o["next"] = time.time() + MG_RETRY_S; n_ = o["n"]
            if _pf_held(why, o): o["n"] -= 1; o["next"] = o["pf_next"]; o["held"] = tnow  # 窓が使えずに送れない間は，期限を最後の保留から数える（作業票の無いテーマは孤立の見張りが拾わない．Codex 67-中1）
            elif _gui_lost(why): o["n"] -= 1; o["next"] = time.time() + 60; o["held"] = tnow  # 画面の錠の取り合いに負けただけ：送っていないので数えない（12/29．届け出 31261b62）
            jsave(ACCT_F, st); log.append(f"{os.path.basename(k)} の復旧（{n_} 回目）は未成立：{why}")
        return


def _hung_tick(st, log):
    """固まっていると記録した窓の開き直しを試す．開き直せたか窓が替わっていれば記録を消し，届かなかった票を 1 回だけ送り直しの対象へ戻す"""
    if os.environ.get("AROS_NO_OPEN") or os.name != "nt" or st.get("vsstale"): return  # 保管庫が握られている間は，開き直しても欄が白い（届け出 a92b5048）
    _rearm_due(st, log)
    for k, o in list((st.get("hung") or {}).items()):
        nm = os.path.basename(str(o["folder"]).rstrip("/\\")); back = None; t = time.time()
        if any(_new_transcript(o["folder"], o["t"], o.get("frm"), "")): back = False  # 窓で新しい会話が始まった：届かなかった票は送り直さない（二つ目の会話を作らない）
        elif not _hwnd_alive(o.get("hwnd")):  # 利用者が開き直したか，開き直しの途中．読み込みが遅いことがあるので 30 分は記録を残して窓を待つ（監査 hang-H2）
            if _has_window(nm): back = True
            elif t - o.get("gone_t", t) < 1800:
                if "gone_t" not in o: o["gone_t"] = t; jsave(ACCT_F, st)
                continue
            else: back = False  # 閉じただけ：送り直さない
        if back is None:
            if t < o.get("probe", 0): continue  # 記録の走査（約 0.4 秒）より先に時刻を見る（監査 hang-L1）
            last = _folder_last(o["folder"], o.get("frm"))
            if t - last < 600 or _idle_s() < 30 or not screen_usable() or gui_busy(): continue
            if gui_acquire(f"AROS 固まった窓を開き直す（{nm}）", minutes=5) is False: continue
            try:
                o["probe"] = t + HUNG_PROBE_S; jsave(ACCT_F, st)  # 保存の失敗でも錠を放す（監査 26-中9）
                with _keep_input(): state, why = _hang_reopen(o["hwnd"], nm, lambda: _idle_s() >= 5 and _folder_last(o["folder"], o.get("frm")) <= last, None, (), o["folder"])
            finally: gui_release()
            log.append(f"{nm} の固まった窓：{why}")
            if state == "hung": o["pn"] = o.get("pn", 0) + 1; o["probe"] = time.time() + min(HUNG_PROBE_S * 2 ** o["pn"], HUNG_SEND_MAX); jsave(ACCT_F, st)
            if state not in ("ok", "alive"): continue  # gone は次の周回から窓が現れるのを待つ
            if state == "alive" and o.get("resp") and time.time() < o.get("next", 0): o["probe"] = o["next"]; jsave(ACCT_F, st); continue  # 応答は記録した時から変わらない：控えの時刻まで消さず，票も戻さない（監査 32-2：40 分に 4 回再読み込みして送った）
            back = True
        if back: st.setdefault("rearm_due", {})[k] = {"t": t, "lim": 3}  # 記録を消すのと同じ 1 回の保存で，票を戻す予約を残す（監査 26-重大4：間で失敗すると票が止まり続けた）
        del st["hung"][k]; jsave(ACCT_F, st); log.append(f"{nm} の窓は使える：送信を再開する" if back else f"{nm} の固まった窓の記録を消した（窓が閉じられたか，新しい会話が始まった）")
    _rearm_due(st, log)


def _rearm_due(st, log):
    """予約した票の戻しを行い，済んだら予約を消す．失敗（票の錠・置換）は次の周回でやり直し，6 時間で諦める（送り直しの期限と同じ）"""
    for k, o in list((st.get("rearm_due") or {}).items()):
        try: _crash_rearm(k, log, o.get("lim", 1))
        except Exception as e:
            if time.time() - o.get("t", 0) < 6 * 3600: log.append(f"{os.path.basename(k)} の票を送り直しへ戻せない（{type(e).__name__}）：次の周回でやり直す"); continue
        del st["rearm_due"][k]; jsave(ACCT_F, st)


def _crash_tick(st, log):
    """落ちたままのテーマの窓を開き直す（内容は VS Code が復元する）．同じ窓は 1 時間に 1 回まで（落ち続ける窓を開き直し続けない）．
    ダイアログが消えたのを確かめてから，その窓に届かなかった票を 1 回だけ送り直しの対象へ戻す"""
    if os.environ.get("AROS_NO_OPEN") or os.name != "nt": return
    _rearm_due(st, log)
    ds = _crash_dialogs()
    if not ds: return
    paths = [t["path"] for t in sdb().execute("select path from themes")]; seen = st.setdefault("crash_reopen", {})
    for h, b, title in ds:
        fs = [p for p in paths if _title_has(title, os.path.basename(p.rstrip("/\\")))]
        if len(fs) != 1: continue  # テーマの窓だけ．決められなければ触れない
        root = fs[0]; k = os.path.normcase(os.path.abspath(root))
        if time.time() - seen.get(k, 0) < 3600: continue
        if _idle_s() < 5 or gui_busy() or gui_acquire("AROS 落ちた窓を開き直す", minutes=2) is False: continue
        try:
            if not any(x[0] == h and x[1] == b for x in _crash_dialogs()): continue
            own = _owner_hwnd(h)  # 押す前に持ち主の窓を控える：利用者が Close を押して窓ごと閉じた場合を「開き直した」と誤らない（監査 8b6cec3-中2）
            seen[k] = time.time(); jsave(ACCT_F, st)  # 周回は状態を読み直す：保存しないと 1 時間に 1 回の制限が次の周回で消える
            gone = _press_until_gone(h, b, lambda: _crash_dialogs(), lambda: _idle_s() >= 5) and (_hwnd_alive(own) or _has_window(os.path.basename(root.rstrip("/\\"))))  # 窓を作り直した場合は同じフォルダの窓で判定する
        finally: gui_release()
        log.append(f"{now()} {os.path.basename(root)} の窓は画面の処理が落ちて止まっていた：" + ("開き直した" if gone else "開き直せない（ダイアログが残るか窓が閉じられた．1 時間後に再試行）"))
        if gone: st.setdefault("rearm_due", {})[k] = {"t": time.time(), "lim": 1}; jsave(ACCT_F, st); _rearm_due(st, log)


def _crash_rearm(k, log, lim=1):
    """落ちた窓へ送って届かなかった票を，送り直しの対象へ戻す（1 票 lim 回まで．固まった窓は 3 回．監査 hang-M3）．交代元ごとに最新の票だけ"""
    ts = []
    for q in glob.glob(os.path.join(ROT_D, "*.json")):
        try: r = jload(q)
        except Exception: continue
        ts.append((r.get("t", 0), q, r))
    for t, q, r in ts:
        rs = r.get("resend") or {}; frm = r.get("from")
        if r.get("status") != "expired" or not rs or r.get("rearm_n", 1 if r.get("crash_rearm") else 0) >= lim or os.path.normcase(os.path.abspath(str(rs.get("folder")))) != k: continue
        if any(o.get("from") == frm and t2 > t for t2, _, o in ts) or _accepted_from(frm): continue
        if not r.get("resend_attempts") and time.time() - rs.get("t", 0) <= 6 * 3600: continue  # まだ送り直しの前：普通の送り直しに任せる
        if r.get("resend_done") and not any(x in str(r["resend_done"]) for x in ("記録が一度もできない", "窓も開き直せない")): continue  # 送り直しは届いている
        if time.time() - t > 6 * 3600 and (time.time() - t > 86400 or any(_new_transcript(rs["folder"], t, frm, ""))): continue  # 期限を過ぎた票は，作成から 1 日以内で，その後にこのフォルダで新しい会話が始まっていない時だけ戻す（監査 32-4：利用者が手で始めた会話の翌日に，古い指示文を送り得た）．期限は作成の時刻で見る：resend.t は戻すたびに今の時刻になる（監査 33-中）
        with locked(q):
            r = jload(q)
            n = r.get("rearm_n", 1 if r.get("crash_rearm") else 0)
            if r.get("status") != "expired" or n >= lim: continue  # 錠の中で読み直してから判定する（監査 8b6cec3-低7：二重に戻さない）
            r["crash_rearm"] = now(); r["rearm_n"] = n + 1; r.pop("resend_next", None); r.pop("resend_soft", None); r.pop("resend_busy", None); r.pop("resend_over", None); r["resend"]["t"] = time.time(); r["resend_attempts"] = 0; r.pop("resend_done", None); jsave(q, r)
        log.append(f"{now()} 交代票 {r.get('tag')} は落ちた窓へ送っていた：送り直す")


def _resend_back(q, why, count):
    """送り直しを後でやり直せるよう票を戻し，待つ分を返す．count：回数に数える（5 分後）．利用者の入力・画面の錠で判定していない時は数えず，5 分から倍に 30 分まで延ばす：
    期限の 6 時間で再読み込みは約 14 回まで（監査 30-4：5 分おきでは 72 回まで窓を再読み込みし得た）"""
    with locked(q):
        r = jload(q); b = r.get("resend_busy", 0); w = 300 if count else min(300 * 2 ** min(b, 6), RESEND_WAIT_MAX)
        r.update(resend_attempts=0, resend_next=time.time() + w, resend_soft=r.get("resend_soft", 0) + bool(count), resend_busy=b + (not count), resend_last=[now(), why]); jsave(q, r)
    return round(w / 60)


def _resend_pause(q, full):
    """枠が満杯だった時間だけ送り直しの期限の起点を後ろへずらし，今の票を返す（監査 48-重大1・中1）．resend_full：満杯を最後に数えた時刻"""
    with locked(q):
        r = jload(q); t = time.time(); f = r.get("resend_full"); rs = r.get("resend")
        if r.get("status") != "expired" or not rs or r.get("resend_done") or r.get("resend_over") or not (full or f) or full and f and 0 <= t - f < 60: return r
        if f: rs["t"] = rs.get("t", 0) + max(0, t - max(f, rs.get("t", 0)))
        r["resend_full"] = t
        if not full: r.pop("resend_full"); r["resend_next"] = 0  # 枠が戻った走査で送る：満杯の前に付けた間隔を残さない（監査 49-3）
        jsave(q, r); return r


def _resend_expire(q, st, log):
    """期限（6 時間）までに送り直せなかった票に理由を残す（監査 31-3：記録も知らせも無く対象から外れた）．resend_done には書かない：届いた・受領を待つの判定に使う欄で，書くと古い票の遅い受領を期限なしに認める"""
    with locked(q):
        r = jload(q)
        if r.get("status") != "expired" or r.get("resend_done") or r.get("resend_over"): return
        why = "送り直しの期限（6 時間）を過ぎた．最後の状態：" + (str((r.get("resend_last") or ["", ""])[1]) or ("再読み込みの後に失敗した" if r.get("resend_attempts") else "一度も試していない（利用者か会話の動きが続いた，窓が無い，仮想メモリが足りない，新しい交代がある等）"))
        r["resend_over"] = [now(), why]; jsave(q, r)
    log.append(f"{now()} 交代票 {r.get('tag')}：{why}"); st.setdefault("resend", []).append([now(), r.get("tag"), why]); st["resend"] = st["resend"][-50:]


def _resend_tick(st, log, idle_need=None):
    """拡張ホストの停止で交代の指示文が届かなかった票（resend つき）を，窓を再読み込みして送り直す（12/16）．独立監査 V20 を反映：
    - 再読み込みは同じ窓の全ての会話・端末を止めるので，交代元の門の記録と同じフォルダの全ての会話の記録が idle_need 秒（既定 AROS_IDLE_TAKEOVER＝600）更新されず，
      交代元に受領待ちの票・失効票より新しい票が無く，利用者の入力が 30 秒止まっている時だけ行う（H1・H2）．
    - 票の番号を含む会話が既にあれば送り直さない（M5）．再読み込みの打鍵の前に回数を保存し，1 票 1 回まで．その手前の失敗（錠・前面の窓）は次の周回で再試行（M3・M4）．
    - 再読み込みが起きたかを main.log の拡張ホストの終了で確かめる．起きなければ窓が固まっているので，打鍵で送らずに窓を開き直してから送る（12/25）．
    - 票ごとに例外を捕らえ，他の票と監視を止めない（M3）"""
    if os.environ.get("AROS_NO_OPEN") or os.name != "nt" or _MG_HOLD: return  # 本体が繰り返し消えている間は待つ（監査 33-重大2）
    idle_need = float(os.environ.get("AROS_RESEND_IDLE", os.environ.get("AROS_IDLE_TAKEOVER", "600"))) if idle_need is None else idle_need
    tickets = []
    for q in glob.glob(os.path.join(ROT_D, "*.json")):
        try: tickets.append((q, jload(q)))
        except Exception: pass
    for q, r in tickets:
        rs = r.get("resend"); tag = r.get("tag"); frm = r.get("from"); folder = (rs or {}).get("folder")
        if r.get("status") != "expired" or not rs or r.get("resend_done") or r.get("resend_over"): continue
        try:
            full = _quota_full()  # 枠が満杯の間に送っても会話にならず，1 票 1 回の再読み込みを使い切る（12/27）．期限・再試行の間隔より先に見る（監査 48-重大1）
            if full or r.get("resend_full"): r = _resend_pause(q, full); rs = r.get("resend") or rs
            if full or r.get("status") != "expired": continue
        except Exception as e: st["resend_error"] = [now(), tag, f"{type(e).__name__}: {e}"]; continue
        if time.time() - rs.get("t", 0) <= RESEND_S and (r.get("resend_attempts", 0) >= 1 or time.time() < r.get("resend_next", 0)): continue
        try:
            if time.time() - rs.get("t", 0) > RESEND_S: _resend_expire(q, st, log); continue
            if any(o.get("from") == frm and o.get("t", 0) > r.get("t", 0) for _, o in tickets): continue  # 交代元が新しい交代を試した：古い票は送らない
            if _pending_from(frm) or _accepted_from(frm): continue
            if _hung_hold(st, folder) or _mem_short(): continue  # 仮想メモリが足りない間の再読み込みは欄が動かず，回数だけを使い切る（12/28）
            last = _folder_last(folder, frm)
            if time.time() - last < idle_need or _idle_s() < 30 or not screen_usable() or gui_busy(): continue
            if _new_transcript(folder, r.get("t", 0) - 5, frm, tag)[0]: continue  # 実は届いていた（受領が遅いだけ）
            nm = os.path.basename(str(folder).rstrip("/\\"))
            if gui_acquire(f"AROS 交代 {tag} の送り直し（窓の再読み込み）", minutes=5) is False: continue
            try:
                h = _find_window(nm) if _vscode_folder_unique(folder) else None
                stuck = bool(h) and any(x[3] == h for x in _hang_dialogs())  # 応答待ちのダイアログが既に出ている窓は，前面にも打鍵もできない：開き直しから始める
                if not stuck:
                    ok_, fmsg = focus_folder(folder)
                    t = _fg_title()
                    if not ok_ or "Visual Studio Code" not in t or not _title_has(t, nm) or _idle_s() < 5: continue  # 再試行（前面の窓が違う・窓が無い・前面化の間に利用者の入力が始まった：監査 72-中2）
                    h = _fg_hwnd()
                with locked(q):
                    r = jload(q)
                    if r.get("status") != "expired" or _accepted_from(frm): continue  # 票 17（監査 V28-中 1）：前面化の間に遅れて届いた交代先が受領した票の窓を再読み込みしない
                    r["resend_attempts"] = r.get("resend_attempts", 0) + 1; jsave(q, r)
                with _keep_input():  # 再読み込みと送り直しを一つの記録・復元で包む（監査 IME2-中3）
                    mark = _exthost_mark(); pids = _exthost_pids(folder); done = False; how = "再読み込み"; state = "ok"; blind = False; last_try = r.get("resend_soft", 0) >= 2
                    if not stuck:
                        done = _press_reload(folder, mark, pids, nm)
                    if done is None: state, how = "busy", "再読み込みの直前に利用者の操作が始まった"  # 打っていない：窓の判定も送信もせず，試行の回数を戻す（監査 b74-中1）
                    elif not done:  # 固まったと断定できた時だけ控えを記録する．断定できなければ票を戻して 3 回まで試す（監査 hang-H1・M1）
                        if gui_acquire(f"AROS 交代 {tag} の送り直し（固まった窓の開き直し）", minutes=5) is False: state, how = "busy", "画面を他の会話が使用中"
                        else: state, how = _hang_reopen(h, nm, lambda: _idle_s() >= 5 and _folder_last(folder, frm) <= last, mark, pids, folder)
                        if state == "alive" and mark is None and not stuck: state, how, blind = "ok", "再読み込み（起きたかを確かめる記録が無い．応答待ちのダイアログは出ない）", True  # 判定に使える記録が無い時も，固まっていないかを 60 秒見てから送る（監査 31-2：描画の固まった窓は IsHungAppWindow が 0 で，応答の有無だけでは見分けられない）
                        if state == "ok" and _idle_s() < 5: state = "busy"; how += "が，利用者の入力があるので前面にしない"  # 新しい窓を待つ間（最大 60 秒）に始まった入力を奪わない（監査 26-重大2）
                        elif state == "ok" and not focus_folder(folder)[0]: state = "gone"; how += "が，前面にできない"
                    if state == "ok" and not _window_ready(nm, float(os.environ.get("AROS_RELOAD_WAIT", "90"))): state = "gone"; how += "の後に窓が戻らない"
                    if state in ("ok", "alive", "gone") and _quota_full():  # 監査 47-4・48-重大2・49-1．固まったと確かめた窓（hung）だけは，控えの経路へ渡す．間隔は付けず，枠が戻った次の走査で送る（48-中2）
                        with locked(q): r = jload(q); r.update(resend_attempts=0, resend_next=0, resend_full=time.time(), resend_last=[now(), how + "の間に枠が 100% になった"]); jsave(q, r)
                        log.append(f"交代票 {tag} の送り直しを，枠が戻るまで待つ：{how}の間に枠が 100% になった"); continue
                    if state == "busy" or state in ("alive", "gone") and not last_try:
                        w = _resend_back(q, how, state != "busy"); log.append(f"交代票 {tag} の送り直しを {w} 分後にやり直す：{how}"); continue
                    if state in ("hung", "gone"): res = f"再読み込みが起きず，窓も開き直せない（{how}）"; _hung_note(st, folder, frm, h, how, log)
                    else:
                        if (st.get("hung") or {}).pop(_hung_key(folder), None): jsave(ACCT_F, st)
                        try:  # 復旧の待ち（数分）の間に最初の指示文の記録か受領が現れていれば送らない（監査 26-重大1：二つ目の会話ができた）
                            if _new_transcript(folder, r.get("t", 0) - 5, frm, tag)[0] or _accepted_from(frm) or _pending_from(frm): res = how + "→既に届いていた（送らない）"
                            else: res = how + "→" + sidebar_send(rs["prompt"], folder, tag, frm, since=r.get("t", 0))
                        except Refuse as e: res = f"{how}→送り直しの失敗：{e}"
                        if (blind or state == "alive") and "記録が一度もできない" in res and "交代元の会話へ" not in res: _hung_note(st, folder, frm, h, "応答するが，送っても会話が始まらない", log, resp=True)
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
            if not folder or _pending_from(frm) or _hung_hold(st, folder): continue  # 窓を特定できない予約は送らない・他の票が受領待ちなら二つ目を作らない（監査 V27-M2・M3）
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


_WATCH_TRY = {}  # 起動し直しに失敗した版 → 回数，"until" → 次に試す時刻


_BOOT_M = (None, None)


def _boot():
    """監視の起動台本（~/.aros/env/watch_boot.py．配布前検査に合格した写し）を部品として読む．無い・この処理が本体か本体の写しでない時は None，在るのに読めない・壊れている時は False（1 回だけ知らせる）"""
    global _BOOT_M
    p = os.path.join(GATE_D, "watch_boot.py")
    if not AROS_HOME or os.path.normcase(os.path.abspath(AROS_HOME)) not in (os.path.normcase(HERE), os.path.normcase(os.path.dirname(HERE))) or not os.path.isfile(p): return None
    try:
        import types
        with open(p, "rb") as f: b = f.read()
        if _BOOT_M[0] == b: m = _BOOT_M[1]  # 中身が同じ間は読み込んだ物を使う（周回ごとに呼ばれる）
        else: m = types.ModuleType("watch_boot"); m.__file__ = p; exec(compile(b, p, "exec"), m.__dict__); _BOOT_M = (b, m)
        if not (callable(getattr(m, "pick", None)) and callable(getattr(m, "main", None))): raise ValueError("pick か main が無い")
        _WATCH_TRY.pop("boot", None); return m
    except Exception as e:
        w = f"{type(e).__name__}: {e}"
        if _WATCH_TRY.get("boot") != w: _WATCH_TRY["boot"] = w; print(f"{now()} 監視の起動台本 {p} を読めない：{w}．直るまで，監視は今の版のまま起動し直さない（本体の `aros.py release-check` の合格で配り直される）", file=sys.stderr)
        return False


def _watch_target():
    """監視が動かすべき aros.py のファイル．本体の木は編集の途中でも保存の直後に読まれ，未監査の自動終了が 4 時間動いた（LESSON-031）ので，
    合格した版だけを返す．無ければ None．選び方は起動台本の pick の 1 か所だけに置く（親と子で選ぶ版が食い違わない）．台本の無い構成（公開版の利用者など）では，例外として，合格を確かめずに自分のファイルを返す"""
    b = _boot()
    if b is None: return os.path.abspath(__file__)
    if b is False: return None  # 台本が壊れている間は選べない：起動し直さない
    t = b.pick(AROS_HOME, SHARED, STATE_DIR); return t["file"] if t and t["why"] != "なし" else None


def _allow_log(r):  # 許可の理由は，取り消しや次の許可の後も残す
    with open(shared("watch_allow_log.jsonl"), "a", encoding="utf-8") as f: f.write(json.dumps(r, ensure_ascii=False) + "\n")


def watch_allow(reason):
    """緊急の戻し：本体の今の aros.py を，回帰試験の合格の前に監視へ読ませる．次の編集で指紋が変われば効力を失う．空の理由は取り消し"""
    if not IS_BODY: raise Refuse("watch-allow は本体から実行する")
    p = shared("watch_allow.json"); src = os.path.join(HERE, "aros.py")
    if not reason:
        try: os.remove(p); _allow_log({"clear": True, "t": now()})
        except FileNotFoundError: pass
        return "緊急の許可を取り消した．監視は合格した版へ戻る"
    with open(src, "rb") as f: compile(f.read(), src, "exec")
    r = {"sha": sha_norm(src), "version": body_version(), "reason": reason, "t": now()}; _allow_log(r); jsave(p, r)
    return "本体の今の aros.py を監視に許した（次の編集で効力を失う）．理由を記録した：" + p


def _watch_exec():
    """aros.py account-watch として起動された時，起動台本があればそれに任せて True を返す（台本から動いている時と，台本の無い・壊れた構成では False．監視を 0 本にしないため自分で動く）"""
    if globals().get("AROS_BOOT_SHA") or not _boot(): return False
    import runpy; old = sys.argv[0]
    try: runpy.run_path(os.path.join(GATE_D, "watch_boot.py"), run_name="__main__")
    except SystemExit as e:
        if e.code: raise
    finally: sys.argv[0] = old
    return True


def _watch_task():
    """タスク AROS_account_watch の (起動先が台本か, 実行ファイル)．タスクが無い・読めない時は None"""
    if os.name != "nt": return None
    try: r = subprocess.run(["schtasks", "/query", "/tn", "AROS_account_watch", "/xml"], capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError): return None
    x = r.stdout.decode("mbcs", "replace"); g = lambda k: (re.findall(rf"<{k}>(.*?)</{k}>", x, re.S) or [""])[0]
    return ("watch_boot.py" in g("Arguments"), g("Command")) if r.returncode == 0 and "<Exec>" in x else None


def _watch_task_prob():
    """起動先が本体の aros.py のままだと，ログオンのたびに，未監査の本体が台本より先に 1 度読み込まれる（票 63 の監査 2-中3）"""
    b = os.path.join(GATE_D, "watch_boot.py"); t = _watch_task()
    if t is None: return None
    try:
        with open(b, "rb") as f: compile(f.read(), b, "exec")
    except (OSError, SyntaxError, ValueError) as e:  # 窓の無い起動なので，台本が無い・壊れていても何も残らずに監視が 0 本になる（監査 3-低7）
        return f"監視のタスクが指す起動台本 {b} が無いか壊れている（{type(e).__name__}）：次の起動で監視が 0 本になる．本体で `aros.py release-check` に合格させて配り直す" if t[0] else None if isinstance(e, OSError) else f"起動台本 {b} が壊れていて（{type(e).__name__}），監視のタスクは未監査の本体を直接動かす．本体で `aros.py release-check` に合格させて配り直し，管理者の権限で `aros.py watch-task --apply` を実行する"  # 監査 4-低4
    return None if t[0] else "監視のタスク AROS_account_watch の起動先が，起動台本 watch_boot.py でない．管理者の権限で `aros.py watch-task --apply` を実行する"


def watch_task(apply=False):
    """監視のタスクの起動先を，配布前検査に合格した起動台本へ替える．何度実行しても同じ結果になる．引き金・権限・作業フォルダは変えず，動いている監視も止めない"""
    t = _watch_task(); boot = os.path.join(GATE_D, "watch_boot.py"); w = os.path.join(os.path.dirname(_py()), "pythonw.exe"); w = w if os.path.isfile(w) else _py()
    if t is None: raise Refuse("タスク AROS_account_watch が無いか，読めない")
    if t[0] and os.path.normcase(t[1]) == os.path.normcase(w): return f"済み：起動先は起動台本（{t[1]}）"
    if not apply: return f"起動先は{'起動台本' if t[0] else '本体の aros.py'}（{t[1]}）．`watch-task --apply`（管理者の権限）で {w} と {boot} に替える"
    if not _boot(): raise Refuse(f"起動台本 {boot} が無いか壊れている．本体の release-check の合格で配られる")
    q = lambda s: "'" + s.replace("'", "''") + "'"
    ps = ("$ErrorActionPreference='Stop'; $t=Get-ScheduledTask -TaskName AROS_account_watch; $a=$t.Actions[0]; $a.Execute=" + q(w) + "; $a.Arguments=" + q(f'-X utf8 "{boot}" account-watch') + "; Set-ScheduledTask -InputObject $t | Out-Null")
    import base64
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", base64.b64encode(ps.encode("utf-16-le")).decode()], capture_output=True, timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
    t = _watch_task()
    if r.returncode or not t or not t[0] or os.path.normcase(t[1]) != os.path.normcase(w): raise Refuse(f"起動先を替えられない（管理者の権限で実行する．終了コード {r.returncode}，今の起動先 {t}）")
    return f"起動先を替えた：{w} と {boot}"


def _watch_can_wait(src=None):
    """新しいファイルの版が，準備を知らせて待つ引き継ぎに対応しているか．古い版へ戻す時は，mutex を先に放す従来の引き継ぎを使う"""
    try: return "AROS_WATCH_READY" in open(src or os.path.abspath(__file__), encoding="utf-8").read()
    except (OSError, ValueError): return False


def _watch_reload_if_changed():
    """常駐の監視は起動時のコードで動き続けるため，修正がログオンまで効かなかった（12/15：19:40 起動の監視が，直した後もキューを消す旧版で動いていた）．
    自分のファイルが変わり，同じ指紋が 2 周期続き（書き換えの途中で起動し直さない），構文が正しければ，mutex を放して同じ引数で起動し直す．
    子が mutex を取り pid を書いたのを確かめてから自分は終わる．確かめられなければ mutex を取り直して旧版のまま続ける（監視を 0 本にしない．監査 V15-B1・B2）"""
    global _WATCH_SRC, _WATCH_NEW, _ACCT_MUTEX
    nt = os.name == "nt"; import ctypes
    pf = os.path.join(STATE_DIR, "account_watch.pid"); rf = os.path.join(STATE_DIR, "account_watch.ready"); prep = _WATCH_TRY.get("prep")
    def release():
        global _ACCT_MUTEX
        if nt and globals().get("_ACCT_MUTEX"): ctypes.windll.kernel32.CloseHandle(_ACCT_MUTEX); _ACCT_MUTEX = None
    if prep:  # 準備中の子がある：周回ごとに 1 回だけ見て，済むまで旧版が mutex を持ったまま見張りを続ける（監査 39-重大3）
        child, h, end = prep["child"], prep["h"], 0
        if child.poll() is None and time.time() < prep["end"]:
            try: ready_ = rtext(rf).strip() == str(child.pid)
            except OSError: ready_ = False
            if not ready_: return
            release(); end = time.time() + 60  # 子は起動を終えて待っている：mutex を渡せば直ちに pid を書く
        del _WATCH_TRY["prep"]
    else:
        try:
            if _WATCH_SRC is None: _WATCH_SRC = globals().get("AROS_BOOT_SHA") or sha_norm(os.path.abspath(__file__)); return  # 台本が実行した中身の指紋．後からファイルを読むと，その間の差し替えに気付けない
            src = _watch_target()
            if src is None:  # 合格した版が無い間は，今の版で動き続ける（票 63）
                _WATCH_NEW = None
                if not _WATCH_TRY.get("none"): _WATCH_TRY["none"] = True; print(f"{now()} 合格した版の aros.py が無い：今の版のまま動き続ける", file=sys.stderr)
                return
            _WATCH_TRY.pop("none", None)
            h = sha_norm(src)
            if os.path.normcase(_py()) != os.path.normcase(sys.executable or _py()): h += "|" + _py()  # 設定 python が入った・Store 版で起動された：コードの更新と同じ手順で，Store 版でない Python へ移る（票 38 の監査-中1）
            if h == _WATCH_SRC: _WATCH_NEW = None; return
            if h in _WATCH_TRY and time.time() < _WATCH_TRY.get("until", 0): return  # 失敗した版は間を置いて試し直す（計 3 回まで）
            if _WATCH_NEW != h: _WATCH_NEW = h; return  # 次の周期も同じ指紋なら起動し直す
            import py_compile; py_compile.compile(src, doraise=True, cfile=os.path.join(STATE_DIR, "aros_watch_check.pyc"))
        except Exception: return  # 書き換えの途中・構文の誤りでは旧版のまま動き続ける
        old_ = _WATCH_TRY.get("child")  # 前の子が終わったと確かめるまで次を起動しない：残った mutex を他の監視の証拠と誤ると監視が 0 本になる（監査 38-重大1）
        if old_ is not None:
            try:
                if old_.poll() is None: old_.kill(); return
            except Exception: return
            del _WATCH_TRY["child"]
        print(f"{now()} {'使う Python の変更' if '|' in h else 'コードの更新'}を検出：起動し直す", file=sys.stderr)
        env = {k: v for k, v in os.environ.items() if not k == "AROS_SESSION" or not v.startswith("acct-watch-")}; two = nt and _watch_can_wait(src)
        if two:
            env["AROS_WATCH_READY"] = str(os.getpid())
            try: os.remove(rf)  # 前の子の pid を今の子の準備と誤らない
            except OSError: pass
        else: release()
        boot = os.path.join(GATE_D, "watch_boot.py")  # 子は本体でなく台本から始める：壊れた・未監査の本体を 1 行も実行しない
        argv = [_py(), "-X", "utf8", boot, "account-watch"] if _boot() else [_py()] + list(sys.orig_argv[1:]) if hasattr(sys, "orig_argv") else [_py(), "-X", "utf8", os.path.abspath(__file__), "account-watch"]
        base = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0); child = None
        for fl in ((base | 0x01000000, base) if nt else (0,)):  # タスクのジョブから外す（親の終了で子が終わらない．監査 V15-B3）．ジョブが許さなければ外さずに起動
            try: child = subprocess.Popen(argv, env=env, cwd=os.getcwd(), close_fds=True, creationflags=fl); break
            except OSError as e: print(f"{now()} 新しい版を起動できない：{type(e).__name__}: {e}", file=sys.stderr); continue
        end = time.time() + float(os.environ.get("AROS_RELOAD_WAIT", "900"))  # 12/15：メモリの逼迫で子の起動に 3 分半，12/16 は 295 秒かかり，短い待ちでは旧版に戻った
        if two and child: _WATCH_TRY["prep"] = {"child": child, "h": h, "end": end}; print(f"{now()} 新しい版（pid {child.pid}）の準備を待つ．済むまで旧版が見張りを続ける", file=sys.stderr); return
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
    rc = child.poll() if child else None; late = child is not None and rc is None; dead = True; sent = False
    if late:  # 起動の途中で止まった子を残したまま次を起動しない（監査 35-中1）．終わらせるのは自分が起動した子だけ
        try:
            if open(pf).read().strip() == str(child.pid):  # 期限の直後に引き継いだ．通常の経路と同じく，生きているのを確かめてから終わる（監査 36-重大1）
                time.sleep(2)
                if child.poll() is None: os._exit(0)
        except OSError: pass
        dead = sent = False; err = ""
        for _ in range(1 if globals().get("_ACCT_MUTEX") else 12):  # mutex を持ったままなら，残った子は害が無いので 1 回だけ試して見張りへ戻る．放した後は，終わったと確かめるまで待つ（最長 2 分）．終了の要求と完了は別で，残った子の mutex を引き継ぎの成立と誤ると監視が 0 本になる（監査 37-重大1）
            try: child.kill(); sent = True
            except Exception as e: err = f"{type(e).__name__}: {e}"
            try: child.wait(10); dead = True; break
            except Exception as e: err = err or f"{type(e).__name__}: {e}"; time.sleep(1)
        if not dead: _WATCH_TRY["child"] = child; print(f"{now()} 起動の途中の子（pid {child.pid}）が終わったと確かめられない：{err}", file=sys.stderr)
    if "|" in h:  # 設定 python での起動に失敗：6 時間は今の Python を使う．コードの更新が，壊れた Python のために止まらない（票 38 の再監査-中1）
        q = h.split("|", 1)[1]; _PY_OK[q] = [(_PY_OK.get(q) or [None])[0], False, time.time() + 21600]; _WATCH_NEW = None
        print(f"{now()} 設定 python（{q}）で起動し直せない（{'子を起動できない' if child is None else f'子が終了 {rc}' if rc is not None else '時間切れ'}．Python か新しい版のコードの失敗）：6 時間は今の Python のまま続ける", file=sys.stderr)
        if nt and not globals().get("_ACCT_MUTEX"): _watch_retake(child, dead, sent, pf)
        return
    _WATCH_TRY[h] = _WATCH_TRY.get(h, 0) + 1; again_ = _WATCH_TRY[h] < 3; gap = 3600 if late else 600  # 時間切れは待つ間（既定 15 分）見張りが止まるので，間を長くとる
    print(f"{now()} 起動し直しを確かめられない：旧版のまま続ける（{'子を起動できない' if child is None else f'子が終了 {rc}' if rc is not None else '子の起動を待つ時間切れ'}．{f'{gap // 60} 分後に試し直す' if again_ else 'この版では試し直さない'}）", file=sys.stderr)
    _WATCH_NEW = None
    if again_: _WATCH_TRY["until"] = time.time() + gap  # 12/26：1 秒で失敗し，理由が残らず，次にファイルが変わるまで旧版が続いた
    else: _WATCH_SRC = h  # 同じ版で繰り返し起動し直さない
    if nt and not globals().get("_ACCT_MUTEX"): _watch_retake(child, dead, sent, pf)  # 準備の段で失敗した時は放していない（自分の mutex を他の監視と誤らない）


def _watch_retake(child, dead, sent, pf):
    """放した mutex を取り直して旧版の監視を続ける．他の監視が動いていれば自分が終わる（監視を 0 本にしない）．続けると決めれば pid ファイルに自分を書くので，後で動き出した子は，新しい版なら周回を始めず，旧い版なら周回を始めて自分が次の周回の前に終わる"""
    for _ in range(10):
        got, e = _watch_mutex()
        if got != "fail": break
        time.sleep(1)
    if got == "other" and dead: os._exit(0)  # 子か周期の起動が既に動いている
    if got != "got":  # 子の終了を確かめられない時は，mutex が在るだけでは他の監視の証拠にならない．pid の持ち主を確かめ，居なければ自分が続ける
        try: h_ = int(open(pf).read())
        except (OSError, ValueError): h_ = 0
        if h_ and h_ != os.getpid() and not (child is not None and h_ == child.pid and sent) and _pid_alive(h_): os._exit(0)
    if got == "fail": print(f"{now()} 監視の mutex を作れない（エラー {e}）：他の監視が居ないので続ける．周期の起動が始まれば譲る", file=sys.stderr)
    try: _watch_claim()  # 続けると決めた時だけ pid を書き戻す（死んだ子の pid を残さない．監査 V16-1・V17-2）
    except OSError: pass


def _limited_successor(x, lim=None):
    """x の会話と同じ作業フォルダに，x より新しく，解除の前の利用制限で止まった会話があるか（引き継ぎ先が制限で受領できないだけなら作り直さない）"""
    t0 = x.get("t0") or (0.0 if x.get("n", 0) > 0 or x.get("tried") else None)  # 旧版で積んだ試行済みの票は t0 が無い：時刻不明として全て見送りの対象にする
    if not x.get("cwd") or t0 is None: return False  # 一度も引き継ぎを試していなければ，同じフォルダの制限中の会話は無関係（監査 V19-M5）
    try: mt0 = _act_t(x["jsonl"])
    except (OSError, KeyError, TypeError): mt0 = 0
    k0 = os.path.normcase(os.path.abspath(x["cwd"]))
    for t in (limit_targets() if lim is None else lim):
        if t["sid"] == x["sid"] or os.path.normcase(os.path.abspath(t["cwd"])) != k0 or t["reset"] + float(os.environ.get("AROS_LIMIT_GRACE_S", "90")) + 120 <= time.time(): continue  # 見送りは _limit_tick の再開（解除＋猶予）の後まで続ける（監査 V19-M4：空白で二重の会話ができた）
        try:
            if _act_t(t["jsonl"]) > mt0 and _jsonl_t0(t["jsonl"]) >= t0 - 5: return True  # 試みの後に始まった会話＝自分の引き継ぎ先
        except OSError: pass
    return False


def _jload_safe(p):  # 書き込み途中などで読めない票は空として扱い，周回全体を止めない（監査 V24-L4）
    try: return jload(p) or {}
    except Exception: return {}


@_by_stat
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


def _user_hid(p):
    """利用者が一覧から隠した会話の記録か．一覧の整理（tidy_threads）が「最新でない」として自動で退けた会話は数えない：引き継ぎを待つ会話も退けられ，黙って消えた（票 43 の監査 6-重大1）"""
    if not p: return False
    d, sid = os.path.dirname(p), os.path.basename(p)[:-6].lower(); at = _archived_at(d, sid)
    try: return at is not None and not _archived_by_tidy(d, sid) and (_hidden(p) or _only_notices(p, at, need=0))  # 隠した後に完了通知への応答・作成中だった応答が付いただけなら，利用者が隠したまま（票 46．監査 8-低3）
    except OSError: return False


_OWN = "列に残した後に自分で応答している"


def _off(x):
    """列の項 x を引き継がない理由（無ければ ""）"""
    if _user_hid(x.get("jsonl")): return "利用者が一覧から隠した"
    if _accepted_from(x["sid"]): return "別の票で交代した"
    if x.get("keep_t") and x.get("jsonl") and _last_reply_t(x["jsonl"]) > x["keep_t"]: return _OWN
    q, p = x.get("sw_t"), x.get("jsonl")  # 切り替えの後に利用者が続きを打って応答が付いた会話は，後継を作ると二重になる．遅れた応答だけ・失敗で止まった会話は引き継ぐ（監査 11-中3）
    if isinstance(q, (int, float)) and p and os.path.exists(p) and _last_reply_t(p) > q and _resumed_by_user(p, q) and not _ends_in_error(p): return _OWN
    return ""


def _promote(st, Q, log=None):
    """列 Q から，引き継がない会話（_off）を外して返す．外した会話にまとめてあった記録が在れば，その最新の会話を代わりの項にする（一緒に消さない．監査 6-中3・低4・低5）"""
    if not isinstance(st.get("also"), dict): st["also"] = {}  # 壊れた形で周回を止めない（監査 6-低6）
    al = st["also"]; out = []; ids = {x["sid"] for x in Q}
    for x in Q:
        why = _off(x)
        if why:
            L = sorted(_also_of(st, x["sid"]), key=lambda a: _act_t(a[0])); al.pop(x["sid"], None)
            if log is not None: log.append(f"引き継がない：{x['sid'][:8]} は{why}")
            if why == _OWN and _resumed_by_user(x["jsonl"], x.get("keep_t") or x["sw_t"]): st["own"] = dict(list((st["own"] if isinstance(st.get("own"), dict) else {}).items())[-99:], **{x["sid"]: st.get("acct")})  # 30 分ごとの積み直しが再び引き継がないよう覚える（票 46．監査 8-中1）
            if not L: continue
            p, kt = L.pop(); k = os.path.basename(p)[:-6].lower()
            if L: al[k] = _also_of(st, k) + L
            if k in ids: continue
            ids.add(k); x = {"sid": k, "jsonl": p, "cwd": x.get("cwd"), "n": 0, "acct": x.get("acct"), "keep_t": kt}  # まとめた後に利用者が続きを打てば，送らない（監査 7-低3）
        out.append(x)
    return out


def _also_of(st, sid):
    """会話 sid の引き継ぎにまとめた会話の [記録のパス, まとめた時刻] のうち，まだ済んでいないもの（別の票で交代した・まとめた後に自分で応答した会話は除く：済んだ作業を掘り起こさない．再監査 4-中2）"""
    out = {}
    try: L = [(str(p), float(t)) for p, t in (st.get("also") or {}).get(sid, [])]
    except (AttributeError, TypeError, ValueError): return []  # 壊れた形は捨てる：周回を止めない（再監査 5-低3）
    for p, t in L:
        k = os.path.basename(p)[:-6].lower()
        if k != sid and os.path.exists(p) and not _user_hid(p) and not _accepted_from(k) and _last_reply_t(p) <= t: out.setdefault(p, t)
    return [[p, t] for p, t in out.items()]


def _queue_targets(st, cur, sw):
    """前のアカウントの会話を列に積み，積んだ会話 ID を返す．同じフォルダに，まだ送っていない古い会話が列に残っていれば（保留・画面が使えない・前の切り替えの分），
    最新の会話の項へ記録のパスをまとめ（st["also"]），1 つの後継に両方を続けさせる．別々に送ると二重になり，片方だけを送るともう片方の作業が消える（票 43 の再監査 2-重大1，3-重大1・中2・中3）．
    まとめ先が無い（監視の周回より先に，新しいアカウントで会話が始まった）時は，古い会話を列に残し，送る直前の _peer_verdict に任せる（再監査 4-重大1）"""
    Q = _promote(st, st.get("queue", [])); done = []; t = time.time()
    st["also"] = al = {k: v for k, v in st["also"].items() if isinstance(v, list)}
    key = lambda c: os.path.normcase(os.path.abspath(c)) if c else ""
    for tg in account_targets(st, cur, sw):
        if any(x["sid"] == tg["sid"] and x.get("acct") == cur for x in Q): continue
        mine = [x for x in Q if key(x.get("cwd")) == key(tg["cwd"])]; Q = [x for x in Q if all(x is not m for m in mine)]
        for x in mine:
            if x["sid"] == tg["sid"]: continue
            if _peer_verdict(x, st, cur)[0] != "taken":  # 12 時間の期限は account_targets が積む時だけに当てる：待つ間に過ぎた会話を黙って捨てない（監査 6-中2・中3，監査 7-中2）
                L = _also_of(st, x["sid"]) + ([[x["jsonl"], t]] if os.path.exists(x.get("jsonl") or "") else [])
                if L: al.setdefault(tg["sid"], []).extend(L)
            al.pop(x["sid"], None)
        Q.append(dict(tg, n=0, acct=cur, sw_t=sw or t)); done.append(tg["sid"])
    q = []
    for x in Q:
        if x.get("acct") != cur:
            sib = next(_newer_siblings(x, _last_reply_t(x["jsonl"]) or None), None) if os.path.exists(x.get("jsonl") or "") else None
            if not sib or _peer_verdict(x, st, cur)[0] == "taken": continue  # 後に始まった会話が無いのに対象でない＝元のアカウントへ戻った・記録が無い会話（従来どおり外す）
            x.update(acct=cur, keep_t=t)
        q.append(x)
    for k in list(al)[:-50]: del al[k]
    st["queue"] = q; return done


def _account_tick(st, log):
    if True:
        cur = acct_now(); tnow = time.time()
        if cur:
            prev = st.get("acct")
            if not prev:  # 初回：直近の全記録を今のアカウントのものとして記録する（往復 A→B→A での誤認を防ぐ．監査 V11-M1）
                account_scan(st, cur, tnow - float(os.environ.get("AROS_ACCT_ACTIVE_H", "12")) * 3600)
            cut = _switch_time(st.get("scan_t", tnow), tnow) if prev and prev != cur else None  # 前回の走査から切り替えまでの書き込みは前のアカウントに寄せる（監査 V11-M4）
            account_scan(st, cur, st.get("scan_t", tnow) - 1, prev, cut)  # 初回は記録しない（監視の前の書き込みは時刻で判定する）
            st["scan_t"] = tnow
            if prev and prev != cur:
                st.setdefault("switches", []).append([now(), prev, cur]); st["switches"] = st["switches"][-100:]
                _queue_targets(st, cur, cut)
                st.pop("own", None); st["acct"] = cur; st["switch_t"] = cut; jsave(ACCT_F, st)  # own は前のアカウントで続いていた会話：戻った時に除き続けない（監査 9-低）． 対象を積んでから保存（中断しても次の回に続ける．監査 V11-H2）
            elif prev == cur and tnow - st.get("requeue_t", 0) >= float(os.environ.get("AROS_ACCT_REQUEUE_S", "1800")):
                # 5 回の失敗で外した会話は，旧版の不具合が直っても二度と引き継がれなかった（12/15：灯火・EMS の 2 会話が code の時間切れで捨てられたまま）．
                # 前のアカウントのまま各フォルダで最新の会話を定期的に積み直す（新しい会話ができた・受領済みのものは account_targets が除く）
                st["requeue_t"] = tnow
                sw = st.get("switch_t")
                if sw is None and st.get("switches"):
                    try: sw = datetime.datetime.fromisoformat(st["switches"][-1][0]).timestamp()
                    except Exception: sw = None
                if sw is not None:
                    for sid_ in _queue_targets(st, cur, sw): log.append(f"{sid_[:8]}：引き継ぎを積み直す")
                jsave(ACCT_F, st)
            st["acct"] = cur
            q = _promote(st, [x for x in st.get("queue", []) if x.get("acct") == cur and x.get("n", 0) < 5], log)  # 戻った・受領済み・5 回失敗は外す
            busy = q and gui_busy()
            if q and (busy or not screen_usable()):  # 画面が使えない（RDP の切断・ロック）間と，画面の錠を他の会話が持つ間は積んだまま待つ．失敗の回数に数えない（12/15 ユーザー指示．錠の使用中で 3 会話が 5 回の失敗として外れた）
                if st.get("screen_wait") is None: st["screen_wait"] = now(); log.append(f"画面{'は ' + str(busy) + ' が使用中' if busy else 'が使えない'}ので引き継ぎを積んで待つ"); jsave(ACCT_F, st)
                run = []  # キューの q は空にしない（12/15 監査 V14-H1：待ちの間に末尾の保存がキューを空で上書きし，引き継ぎ 3 件が消えた）
            else: st.pop("screen_wait", None); run = sorted(q, key=lambda x: not _prio(x.get("cwd")))  # 優先のテーマから引き継ぐ
            lim_ = None  # 制限で止まった会話の一覧は周回で 1 回だけ取る（監査 V19-M3：見送りのたびに 15 秒ごとに全記録を走査した）
            for x in run:
                if _hung_hold(st, x.get("cwd")): continue  # 固まった窓へ送らない．失敗の回数に数えない
                if _off(x): continue  # 先の引き継ぎを待つ数分の間に交代が済んだ（12/18 AROS：周回の始めの一覧のまま送り，余分な会話ができた）
                if any(str(j_.get("from")).lower() == x["sid"] and _rot_inflight(j_, resend_s=1800)
                       for j_ in (_jload_safe(r_) for r_ in glob.glob(os.path.join(ROT_D, "*.json")))): continue  # 票の受領を門の期限まで待つ（二重の交代先を作らない）
                if time.time() < x.get("pf_next", 0) or time.time() - x.get("tried", 0) < float(os.environ.get("AROS_ACCT_RETRY_S", "60")): continue  # 錠の取り合いで票を量産しない（監査 V15-A1）
                if lim_ is None: lim_ = limit_targets()
                if _limited_successor(x, lim_): x["tried"] = time.time(); continue  # 見送りも試行の時刻に数え，60 秒は見直さない（監査 V19-M3）．引き継ぎ先の新しい会話が利用制限で止まっている：解除後に _limit_tick がその会話を再開する（12/16：票の期限切れの再試行で各テーマに新しい会話が 2 つずつできた）
                if time.time() - x.get("hold_t", 0) < float(os.environ.get("AROS_ACCT_RETRY_S", "60")): continue
                pv, pk = _peer_verdict(x, st, cur)  # 列に積んだ後に利用者が同じフォルダで始めた会話を，送る直前に見る（12/28 23:34：ある会話が作業中なのに，別の会話の後継を作り，二重になった．票 43）
                if pv == "hold":
                    if not x.get("hold_t"): log.append(f"引き継ぎを待つ：{x['sid'][:8]} と同じフォルダで会話 {pk[:8]} が動いている（作業を続けるなら引き継がない．短く終われば引き継ぐ）")
                    x["hold_t"] = time.time(); st["queue"] = q; jsave(ACCT_F, st); continue
                if pv == "taken": x["n"] = 99; (st.get("also") or {}).pop(x["sid"], None); st["queue"] = q; jsave(ACCT_F, st); log.append(f"引き継がない：{x['sid'][:8]} と同じフォルダの会話 {pk[:8]} が作業を続けている"); continue
                x["tried"] = time.time(); x.setdefault("t0", x["tried"])  # 最初の試みの時刻（引き継ぎ先の判別に使う）
                x["n"] = x.get("n", 0) + 1; st["queue"] = q; jsave(ACCT_F, st)
                try: m = account_handover(dict(x, also=[a_[0] for a_ in _also_of(st, x["sid"])]))
                except Exception as e: m = f"{x['sid'][:8]}：失敗（{type(e).__name__}: {e}）"
                _pf_flush(st, log); log.append(m); st.setdefault("handovers", []).append([now(), m]); st["handovers"] = st["handovers"][-200:]
                if _pf_held(m, x): x["n"] = x.get("n", 1) - 1
                elif "二枚目を送らない" in m or "別の票で交代済み" in m: x["n"] = x.get("n", 1) - 1; x["pf_next"] = time.time() + 600  # この会話は送れていない：別の票の後継が決まってから，送る直前の判定で決め直す（監査 6-低4）
                elif "未成立" not in m and "失敗" not in m and "受領なし" not in m: x["n"] = 99; (st.get("also") or {}).pop(x["sid"], None)  # 成立
                elif _gui_lost(m): x["n"] = x.get("n", 1) - 1  # 錠の取り合いに負けただけは失敗に数えない
                elif "時間切れ（PC の負荷）" in m and x.get("slow", 0) < 10: x["n"] = x.get("n", 1) - 1; x["slow"] = x.get("slow", 0) + 1  # 負荷の時間切れは失敗に数えない（上限 10 回は別に数える．30 回では監視が数時間止まる．監査 V18-3）
                jsave(ACCT_F, st)
            st["queue"] = _promote(st, [x for x in q if x.get("n", 0) < 5], log); jsave(ACCT_F, st)


LIMIT_RE = re.compile(rb'"apiError":"(?:usage_limit_reached|rate_limit[a-z_]*)"')


@_by_stat
def limit_state(p):
    """記録の最後の発言が利用制限の拒否なら (解除の時刻 epoch, 種別)，そうでなければ None（会計の行などは見ない）"""
    try: tail = _tail(p, 256 * 1024)
    except OSError: return None
    note_t = 0.0  # 上限の応答の後に入った背景処理の完了通知のうち最も新しいものの時刻
    for ln in reversed(tail.split(b"\n")):
        if b'"type":"user"' not in ln and b'"type":"assistant"' not in ln: continue
        if b'"isSidechain":true' in ln or b'"isMeta":true' in ln: continue
        if not LIMIT_RE.search(ln):
            if b'"type":"user"' in ln and b'"kind":' in ln:  # 機械の通知は発言に数えない（12/18 EMS：上限の直後の通知で検知から漏れ，再開されなかった）．判定は _awaits_user と共通（再監査 R2-03）
                try:
                    o_ = json.loads(ln)
                    if _machine_user(o_): note_t = max(note_t, datetime.datetime.fromisoformat(o_["timestamp"].replace("Z", "+00:00")).timestamp()); continue
                except (ValueError, KeyError, TypeError, AttributeError): pass
            return None
        m = re.search(rb'"resetsAt":(\d+)', ln)
        if m and note_t >= int(m.group(1)): return None  # 解除の後の通知：会話は自分で動き出している
        k = re.search(rb'"rateLimitType":"([a-z_]+)"', ln)
        if m: return int(m.group(1)), (k.group(1).decode() if k else "?")
        try: return last_activity(p) + 5 * 3600, "?"  # 解除の時刻が無ければ 5 時間後
        except Exception: return None
    return None


def _rot_superseded():
    """受領の前に利用制限で止まった交代先がある交代元の集合．交代票の受領待ちが期限切れでも，続きは交代先へ送る
    （12/18 AROS：交代元へ送ろうとして届かず，三つ目の会話を開いた）．交代先は，票の後に始まり冒頭に票の番号を持つ同じ置き場所の会話"""
    out = set(); old = time.time() - 8 * 86400
    for q, o in _rot_all():
        tag, frm = str(o.get("tag") or ""), str(o.get("from") or "").lower()
        if o.get("status") not in ("pending", "expired") or not tag or not frm or o.get("t", 0) < old: continue
        for src in glob.glob(os.path.join(transcripts_root(), "*", frm + ".jsonl")):
            for p in glob.glob(os.path.join(os.path.dirname(src), "*.jsonl")):
                try:
                    if os.path.normcase(p) == os.path.normcase(src) or os.path.getmtime(p) < o["t"] or _jsonl_t0(p) < o["t"] - 5: continue
                    has = _head_has(p, tag)
                except OSError: continue
                if has and limit_state(p) and not _hidden(p): out.add(frm)
    return out


def limit_targets(active_h=None):
    """各フォルダの最新でアーカイブされていない会話のうち，最後の発言が利用制限の拒否のもの"""
    active_h = float(os.environ.get("AROS_ACCT_ACTIVE_H", "12")) if active_h is None else active_h
    best = {}; done = {}; lim = time.time() - active_h * 3600; gone = _rot_retired() | _rot_superseded()  # 交代元と二重の交代の後発は最新の選定の前に除く（12/16 磁気：身を引いた側へ「続き」を送った）
    old = time.time() - float(os.environ.get("AROS_LIMIT_SCAN_D", "8")) * 86400  # 週の制限は止まってから最大 7 日続く：12 時間より古い記録も最新なら拾う（監査 V19-M5）
    for p in glob.glob(os.path.join(transcripts_root(), "*", "*.jsonl")):
        sid = os.path.basename(p)[:-6].lower()
        if not UUID_RE.match(sid) or sid in gone: continue
        try: mt = os.path.getmtime(p)
        except OSError: continue
        if mt < old: continue
        hid = _hidden(p, sid)  # 隠した会話は最新の選定の前に除く（12/23 EMS：アーカイブの後も記録が進んだ前の会話が最新に選ばれ，止まった担当の会話が再開の対象から消えた）
        cwd = _jsonl_cwd(p)  # 記録の置き場所の名前は日本語が全て - になり別のフォルダと衝突するので，作業フォルダで最新を決める
        if not cwd: continue
        k = os.path.normcase(os.path.abspath(cwd))
        if hid: done[k] = max(done.get(k, 0), _last_reply_t(p)); continue
        mt = min(mt, last_activity(p))  # 発言の時刻で比べる（監査 merge20261223-2）
        if k not in best or mt > best[k][0]: best[k] = (mt, sid, p, cwd)
    out = []
    for k, (mt, sid, p, cwd) in best.items():
        ls = limit_state(p)
        if ls and done.get(k, 0) > mt and (mt >= lim or ls[0] >= lim) and _skip_note(sid, "利用制限の再開"): continue  # 止まった後に別の会話で作業を済ませて隠した：古い会話を掘り起こさない（監査 merge20261223-4）
        if ls and mt < lim and ls[0] < lim: continue  # 古い記録は解除が直近（12 時間以内）か未来のものだけ（とうに解除された放置の会話を再開しない）
        if ls and os.path.isdir(cwd): out.append({"sid": sid, "jsonl": p, "cwd": cwd, "reset": ls[0], "kind": ls[1]})
    return out


_SKIPPED = set()


def _skip_note(sid, where):
    """後の会話で済ませて隠したとみなして対象から外した会話を，1 度だけ監視の記録に残す（別件の会話だった時に人が気付けるように．監査 merge20261223-D4）"""
    if (sid, where) not in _SKIPPED:  # 場面ごとに 1 度：停止を置く時の記録で，後の再開の時の記録を消さない（監査 F3）
        _SKIPPED.add((sid, where)); _RES_LOG.append(f"{where}の対象から外した：{sid[:8]} の後に同じフォルダの別の会話が応答し，隠されている（この会話の作業は自動では続けない）")
    return True


def _done_after(k, t, since=0.0, gone=None):
    """フォルダ k（normcase 済み）で，時刻 t の後に通常の応答をして隠された，担当でもある会話があるか（済ませて隠した：古い会話を掘り起こさない．査読 codex_merge20261223-4）"""
    gone = _rot_retired() if gone is None else gone
    for p in glob.glob(os.path.join(transcripts_root(), "*", "*.jsonl")):
        sid = os.path.basename(p)[:-6].lower()
        try:
            if not UUID_RE.match(sid) or sid in gone or os.path.getmtime(p) <= max(t, since) or not _hidden(p, sid): continue
        except OSError: continue
        c = _jsonl_cwd(p)
        if c and os.path.normcase(os.path.abspath(c)) == k and _last_reply_t(p) > t: return True
    return False


def _last_reply_t(p):
    """記録の末尾にある，通常の応答（利用制限などの失敗の応答を除く）の時刻．無ければ 0"""
    try:
        with open(p, "rb") as f:
            f.seek(0, 2); f.seek(max(0, f.tell() - 400_000)); L = f.read().decode("utf-8", "replace").splitlines()
    except OSError as e: _rd_err(e); return 0.0
    for ln in reversed(L):
        if '"assistant"' not in ln: continue
        try:
            o = json.loads(ln)
            if o.get("type") == "assistant" and not o.get("isApiErrorMessage") and not o.get("isSidechain") and (o.get("message") or {}).get("model") != "<synthetic>":  # 仕組みが作った応答は数えない（票 43 の再監査-低5）
                return datetime.datetime.fromisoformat(str(o["timestamp"]).replace("Z", "+00:00")).timestamp()
        except (ValueError, KeyError, AttributeError, TypeError): continue
    return 0.0


def _tail_objs(p, n):
    """記録の末尾 n バイトの行を，新しい順に辞書で返す（壊れた行・下請けの会話の行は除く）"""
    try:
        with open(p, "rb") as f: f.seek(0, 2); f.seek(max(0, f.tell() - n)); L = f.read().decode("utf-8", "replace").splitlines()
    except OSError as e: _rd_err(e); return
    for ln in reversed(L):
        try: o = json.loads(ln)
        except ValueError: continue
        if isinstance(o, dict) and not o.get("isSidechain"): yield o


def _synth(o): return isinstance(o.get("message"), dict) and o["message"].get("model") == "<synthetic>"


def _ends_in_error(p):
    """記録の最後の応答が，利用制限などの失敗か＝いまのアカウントでは続いていない．仕組みが作った応答は，失敗の印が無ければ飛ばす（_last_reply_t と揃える．監査 9-中2）"""
    for o in _tail_objs(p, 400_000):
        if o.get("type") == "assistant" and (o.get("isApiErrorMessage") or not _synth(o)): return bool(o.get("isApiErrorMessage"))
    return False


def _resumed_by_user(p, after):
    """時刻 after の後に人が発言し，その後に通常の応答が在るか．切り替えの前の要求の遅れた応答だけでは，続いていると数えない（監査 9-重大1）"""
    ans = False
    for o in _tail_objs(p, 4_000_000):
        try: t = datetime.datetime.fromisoformat(str(o.get("timestamp")).replace("Z", "+00:00")).timestamp()
        except ValueError: continue
        if t <= after: return False
        if o.get("type") == "assistant": ans = ans or not (o.get("isApiErrorMessage") or _synth(o))
        elif ans and _human_text(o) and not (o.get("type") == "user" and _machine_user(o)): return True
    return False


def _first_t(p):
    """記録の最初の時刻（会話の始まり）．読めなければ 0"""
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            for ln in itertools.islice(f, 200):
                if '"timestamp"' not in ln: continue
                try: return datetime.datetime.fromisoformat(str(json.loads(ln)["timestamp"]).replace("Z", "+00:00")).timestamp()
                except (ValueError, KeyError, TypeError): continue
    except OSError: pass
    return 0.0


def _newer_sibling(o):
    """_newer_siblings の最初の 1 つ（無ければ None）"""
    return next(_newer_siblings(o), None)


def _newer_siblings(o, t0=None):
    """同じ作業フォルダで，この会話が止まった後に始まって応答した別の会話の ID を順に返す（t0：止まった時刻．省けば最後の発言の時刻）．
    停止の前からある会話は，止めた会話の続きではないので数えない（監査 5e6146d-03f83c8 指摘 1）．
    12/19 AROS：停止の間にユーザーが新しい会話を開いて作業中なのに，止めた会話を更に別の会話へ引き継ぎ，二重になった"""
    sid = str(o.get("sid") or "").lower()
    try: t0 = _act_t(o["jsonl"]) if t0 is None else t0; me = os.path.normcase(os.path.abspath(o["cwd"]))
    except (OSError, KeyError, TypeError): return
    gone = None
    for p in glob.glob(os.path.join(glob.escape(os.path.dirname(o["jsonl"])), "*.jsonl")):
        k = os.path.basename(p)[:-6].lower()
        try:
            if k == sid or not UUID_RE.match(k) or os.path.getmtime(p) <= t0: continue
        except OSError: continue
        if _hidden(p, k) or _user_hid(p) or _last_reply_t(p) <= t0 or _first_t(p) <= t0: continue
        cwd = _jsonl_cwd(p)
        if not cwd or os.path.normcase(os.path.abspath(cwd)) != me: continue
        gone = _rot_retired() if gone is None else gone
        if k not in gone: yield k


def _own_siblings(x, own):
    """own（会話 ID の集合）のうち，x と同じ作業フォルダの，隠れておらず失敗の応答で止まっていない会話の ID を順に返す"""
    try: d = os.path.dirname(x["jsonl"]); me = os.path.normcase(os.path.abspath(x["cwd"]))
    except (KeyError, TypeError): return
    for k in sorted(own - {str(x.get("sid") or "").lower()}):
        p = os.path.join(d, k + ".jsonl")
        try:
            if not os.path.exists(p) or _hidden(p, k) or _user_hid(p) or _ends_in_error(p): continue
            cwd = _jsonl_cwd(p)
        except OSError: continue
        if cwd and os.path.normcase(os.path.abspath(cwd)) == me: yield k


def _reply_span(p, since=0.0):
    """記録の通常の応答の (数, 始まりから最後の応答までの秒)．since を与えれば，その時刻より後の応答だけを数え，その最初の応答から測る．1 つの応答は複数の行に分かれるので message.id で数える（再監査-中2）．失敗の応答・下請けの会話・仕組みが作った応答（model が <synthetic>）は数えない"""
    ids = set(); t = first = 0.0
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            for i, ln in enumerate(f):
                if '"assistant"' not in ln: continue
                try:
                    o = json.loads(ln)
                    if o.get("type") != "assistant" or o.get("isApiErrorMessage") or o.get("isSidechain") or (o.get("message") or {}).get("model") == "<synthetic>": continue
                    u = datetime.datetime.fromisoformat(str(o["timestamp"]).replace("Z", "+00:00")).timestamp()
                    if u <= since: continue
                    first = min(first or u, u); t = max(t, u); ids.add((o.get("message") or {}).get("id") or i)
                except (ValueError, KeyError, AttributeError, TypeError): continue
    except OSError as e: _rd_err(e)
    t0 = first if since else _first_t(p)
    return len(ids), (t - t0 if t and t0 else 0.0)


def _tool_open(p):
    """最後の発言が道具の呼び出しで，その結果がまだ無いか"""
    try: L = _tail(p, 512 * 1024).split(b"\n")
    except OSError as e: _rd_err(e); return False
    for ln in reversed(L):
        if b'"user"' not in ln and b'"assistant"' not in ln: continue
        try:
            o = json.loads(ln)
            if o.get("type") not in ("user", "assistant") or o.get("isSidechain"): continue
            c = (o.get("message") or {}).get("content"); return o["type"] == "assistant" and isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "tool_use" for b in c)
        except (ValueError, AttributeError): continue
    return False


def _peer_verdict(x, st=None, cur=None):
    """引き継ぎを待つ会話 x の後に同じフォルダで始まった会話を見て (判定, 会話 ID) を返す．
    taken：10 分以上・10 回以上応答した会話がある＝作業を引き受けた．hold：まだ短いが 15 分以内に動いた＝決めずに待つ．send：無い，または短く終わった（1 問 1 答で x の作業を捨てない．票 43 の監査-重大1）．
    x の止まった時刻は最後の通常の応答で決める：背景の処理の完了通知や失敗の応答は止まった後にも書き足され，新しい会話を見落とした（同 中2）．
    st・cur を与えれば，今のアカウント cur で利用者が続けている会話（st["own"]）も，x より前に始まっていても見る：切り替えの後の応答だけを数える（票 46．監査 8-低2）"""
    hold = None; own = (st or {}).get("own"); own = {k for k, v in own.items() if v == cur} if cur and isinstance(own, dict) else set()
    try: t0 = _last_reply_t(x["jsonl"]) or None
    except (KeyError, TypeError): return "send", None
    sw = (st or {}).get("switch_t"); sw = sw if isinstance(sw, (int, float)) else 0.0
    for k in dict.fromkeys([*_newer_siblings(x, t0), *_own_siblings(x, own)]):
        p = os.path.join(os.path.dirname(x["jsonl"]), k + ".jsonl"); n, sec = _reply_span(p, sw if k in own else 0.0)
        if k in own and not sw: n = 0  # 切り替えの時刻が分からなければ，前の応答と区別できないので，引き受けたとは数えない（監査 11-低4）
        if n >= 10 and sec >= 600: return "taken", k
        try:
            if time.time() - _act_t(p) < (7200 if _tool_open(p) else 900): hold = k  # 道具の結果を待っている間は静かでも動いている（長い試験など．再監査-中3）．落ちて結果が来ないものは 2 時間で諦める
        except OSError: continue
    return ("hold", hold) if hold else ("send", None)


def limit_resume(x):
    """解除の後，止まった会話を新しい会話へ引き継ぐ（交代票と受領で宛先を保証する）．
    12/22 再監査 R2-01：止まった会話そのものへの打鍵は，サイドバーに出ている会話を打鍵の前に確かめられず，承認待ちの別の会話へ届きうるので廃止した"""
    if _accepted_live(x["sid"], root_of(x["cwd"]) if x.get("cwd") else None): return f"{x['sid'][:8]}：別の会話が受領済みなので，新しい会話は開かない"  # 受領先の記録が無い偽の票は失効させて引き継ぐ（監査 codex_t29re3-重大3）
    nw = _newer_sibling(x)  # 利用者が別の会話を始めた場合も二重にしない（票 25）
    if nw: return f"{x['sid'][:8]}：同じフォルダの新しい会話 {nw[:8]} が続けているので，新しい会話は開かない"
    return f"{x['sid'][:8]}：新しい会話へ引き継ぐ → " + account_handover({"sid": x["sid"], "jsonl": x["jsonl"], "cwd": x["cwd"]}, why="利用制限の解除")


def _theme_has_work(r):
    """テーマに続ける作業票（ready・doing・期日の来た deferred）があるか．DB は読むだけ"""
    dbp = os.path.join(r, "management", "state.db")
    if not os.path.exists(dbp): return False
    q = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True, timeout=5)
    try: return q.execute("select 1 from task where status in ('ready','doing') or (status='deferred' and until<=?) limit 1", (now(),)).fetchone() is not None
    finally: q.close()


_MACHINE_HEAD = ("<task-notification", "<system-reminder", "<command-", "<local-command", "<bash-", "<user-prompt-submit-hook")


def _machine_user(o):
    """type=user の記録が人の発言でなく機械の通知・道具の結果か．属性（isMeta・要約・kind）を本文より先に見る（再監査 R2-03：kind=task-notification の本文にタグが無い通知を人の返答と数えた）．
    人の発言には origin.kind=human が付く（12/26：これも機械と数え，返事をした会話を返答待ちと誤り，未受領の交代先を見つけられなかった）"""
    if o.get("kind") or _injected(o): return True  # origin.kind（task-notification など）も機械（監査 codex_t29re3-重大4）
    c = (o.get("message") or {}).get("content")
    ts = [c] if isinstance(c, str) else [b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text"] if isinstance(c, list) else []
    return not any(t.strip() and not t.lstrip().startswith(_MACHINE_HEAD) for t in ts)


_ASK_W = ("返答を待", "承認を待", "よいですか", "良いですか", "ご判断")


def _asks(t):
    """応答の文がユーザーの判断・承認を求めているか：最後の非空の 3 行のどれかが問い（？）で終わるか，承認待ちの語を含む（監査 codex_t29re3-重大4：問いの後に『承認の返答を待っています．』が続くと見落とした）"""
    ls = [l for l in t.splitlines() if l.strip()][-3:]
    return any(l.rstrip("）)」*_ 　").endswith(("？", "?")) or any(w in l for w in _ASK_W) for l in ls)


def _awaits_user(p):
    """記録の最後の応答の文が問い（？）で終わる＝ユーザーの判断・承認を待って止まった会話か（監査 t29-中2：承認待ちの会話へ「続き」を打鍵して無承認で進めない）．
    機械の通知（isMeta・背景の完了・命令の出力）は人の返答と数えない（再監査 R02）．道具の呼び出しの途中で止まった会話は返答待ちでない（自己監査 t29-再1）．
    末尾 8 MB の途中から始まる行は捨て，最後の手番を確定できなければ保留（True）にする（再監査 R07）"""
    W = 8 * 1024 * 1024
    try:
        with open(p, "rb") as f:
            f.seek(0, 2); n = f.tell(); f.seek(max(0, n - W)); lines = f.read().split(b"\n")  # JSONL は LF で区切る（str.splitlines は文字列の中の U+2028 等でも割る：再監査 R2-02）
    except OSError: return False
    cut = n > W
    if cut and lines: lines = lines[1:]
    for ln in reversed(lines):
        if not ln.strip(): continue
        try: o = json.loads(ln.decode("utf-8", "replace"))
        except ValueError: continue
        if not isinstance(o, dict) or o.get("isSidechain"): continue
        if o.get("type") == "user":
            if not _machine_user(o): return False  # 最後が人の発言（未応答）
            continue
        if o.get("type") != "assistant": continue
        c = (o.get("message") or {}).get("content")
        if isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "tool_use" for b in c): return False  # 道具の呼び出しの途中で止まった（手番は終わっていない）
        ts = [b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text"] if isinstance(c, list) else [c] if isinstance(c, str) else []
        t = "".join(ts).strip()
        if t: return _asks(t)
    return cut


def _sub_mtime(p, sid, exact=True):
    """会話の内部エージェント（<sid>/subagents/）の記録の最新の更新時刻．親の記録が静かでも内部エージェントが動いていれば生きている（監査 t29-中2）"""
    m = 0.0; d_ = os.path.join(os.path.dirname(p), sid, "subagents")
    try: L = _ls_jsonl(d_)
    except OSError as e: _rd_err(e); return m  # 一覧を読めないことを「内部エージェントが無い」と区別する
    for f, s_ in L:
        try: m = max(m, os.path.getmtime(os.path.join(d_, f)) if exact else s_.st_mtime)
        except OSError as e: _rd_err(e)
    return m


RECENT_S = 2 * 86400  # この秒数以内の記録は動いている会話かもしれない


def _pmap(f, L):
    """L の各要素の f を順に返す．多ければ 8 本を並行に読む（飽和したディスクでは 1 本ずつ待つ時間が合計になる）"""
    if len(L) < 16: return [f(x) for x in L]
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as ex: return list(ex.map(f, L))


def _ls_jsonl(d):
    """フォルダ d の *.jsonl の [(名, 属性)]．属性はフォルダの一覧から取り，ファイルを 1 件ずつ開かない：PC の起動の直後は HDD が飽和して 1 回 70〜100 ms かかり，
    2,122 件の時刻を 1 件ずつ読む索引に 533 秒かかった（12/29．届け出 31261b62）．ただし書き手が開いたままの記録では一覧の値が古い（票 51 の監査 中1）ので，直近の記録の時刻は呼び出し元が実物から読み直す"""
    out = []
    with os.scandir(d) as it:
        for e in it:
            if not e.name.endswith(".jsonl"): continue
            try: out.append((e.name, e.stat()))
            except FileNotFoundError: pass
            except OSError as x: _rd_err(x)
    return out


def _subs_mtime(E):
    """会話の一覧 E の内部エージェントの記録の，最新の更新時刻．親が直近のものだけ，記録の実物の時刻を読む"""
    t = time.time() - RECENT_S; return max(_pmap(lambda e: _sub_mtime(e[2], e[1], e[0] >= t), E), default=0.0)


def _fresh(E):
    """会話の一覧 E のうち直近のものの更新時刻を，いまの実物で読み直した写し．索引を作った後に応答した会話を，打ち切りで落とさない（票 51 の監査 2 回目 軽1）"""
    t = time.time() - RECENT_S
    def one(e):
        try: return (max(e[0], os.path.getmtime(e[2])), *e[1:]) if e[0] >= t else e
        except OSError: return e
    return _pmap(one, E)


def _max_t(E, f, slack=0.0):
    """max(f(e))．f(e) は更新時刻 e[0] + slack を超えない．新しい順に見て，残りが追い越せない所で打ち切る：
    終わった会話 約 570 件の末尾を全て開き，PC の起動の直後の 5 テーマの調べに 671 秒かかった（12/29．届け出 31261b62）"""
    m = 0.0
    for e in sorted(E, key=lambda e: -e[0]):
        if e[0] + slack <= m: break
        m = max(m, f(e))
    return m


def _conv_index(tnow):
    """直近 2 日の会話の一覧：(パスの正規化, cwd → 所属テーマ, {所属テーマ: [(更新時刻, sid, 記録, cwd)]})"""
    nf = lambda p: os.path.normcase(os.path.abspath(str(p)))
    RC = {}  # cwd → 所属テーマ（root_of．入れ子のテーマは最も近いもの）．監査 codex_t29re3-中1：テーマの下位フォルダで開いた会話も集約する
    def rt_(c):
        k = nf(c)
        if k not in RC: RC[k] = nf(root_of(c) or c)
        return RC[k]
    _cwds_sync(); convs = {}  # 所属テーマ → [(更新時刻, sid, 記録, cwd)]．アーカイブ済み・交代で退いた会話も「最後に動いた時刻」には数える
    try:
        with os.scandir(transcripts_root()) as it: D = [e.name for e in it if e.is_dir()]  # 並べ替えない：同じ会話の記録が 2 か所にある時は，フォルダの一覧の順で先のものを選ぶ
    except OSError: D = []
    N = []
    for d_ in D:
        try: L = _ls_jsonl(os.path.join(transcripts_root(), d_))
        except OSError: continue
        N += [(os.path.join(transcripts_root(), d_, f), s_) for f, s_ in L if UUID_RE.match(f[:-6].lower()) and s_.st_mtime >= tnow - RECENT_S]
    def mt_(x):
        try: return os.path.getmtime(x[0])
        except OSError: return None
    for (p, s_), mt in zip(N, _pmap(mt_, N)):
        if mt is None: continue
        n = _RD[0]; cwd = _cwd_ls(p, s_)
        if cwd: convs.setdefault(rt_(cwd), []).append((mt, os.path.basename(p)[:-6].lower(), p, cwd))
        elif _RD[0] != n: convs.setdefault(None, []).append((p, _RD[1]))  # 読めなかった記録
    _cwds_sync(); return nf, rt_, convs


def _theme_entries(r, nf, rt_, convs, gone=None):
    """テーマ r の会話の一覧 [(更新時刻, sid, 記録, cwd)]．gone（退いた会話）を渡すと，このテーマの記録を読めない時に例外を上げる．渡さなければ読めない記録を飛ばす"""
    E = list(convs.get(nf(r), [])); have = {e[1] for e in E}
    # テーマの記録のフォルダの会話は古さで除かない（監査 t29-低4，再監査 R2-05：3 日前の親の子が動いている・担当が 3 日前に止まった時に，最近の別の親だけを見て誤った）．
    # フォルダ名は日本語の名前で衝突するので cwd で照合する（再監査 R03）
    n = _RD[0]; d_ = theme_transcript_dir(r); bad = {p: e for p, e in convs.get(None, []) if p in _CWD_OF}; shared = any(nf(x) != nf(r) and _slug(x) == _slug(r) for x in _MG_PATHS)  # 別のフォルダの読めない記録は，持ち主が分かるものだけを調べる
    if gone is not None and _RD[0] != n: raise _RD[1]
    try: L = _ls_jsonl(d_) if d_ else []
    except OSError as e:
        if gone is not None: raise
        L = []
    for f, s_ in L:
        k_ = f[:-6].lower(); q = os.path.join(d_, f)
        if k_ in have or not UUID_RE.match(k_): continue
        try:
            n = _RD[0]; c_ = _cwd_ls(q, s_)
            if c_ and rt_(c_) == nf(r): E.append((os.path.getmtime(q) if s_.st_mtime >= time.time() - RECENT_S else s_.st_mtime, k_, q, c_)); have.add(k_); bad.pop(q, None)
            elif c_: shared = True; bad.pop(q, None)
            elif _RD[0] != n: bad[q] = _RD[1]
        except FileNotFoundError: pass
        except OSError as e: bad[q] = e
    for q, e in bad.items() if gone is not None else ():
        # 読めない記録がこのテーマのものか（監査 40-重大2）：前に読めた時の作業フォルダで決める．一度も読めていなければ，別のテーマと共有するフォルダで自分の会話が他に読める時だけ，別のテーマのものとみなす
        if os.path.basename(q)[:-6].lower() in gone: continue
        try:
            n = _RD[0]; mt = max(os.path.getmtime(q), _sub_mtime(q, os.path.basename(q)[:-6]))  # 古い親の内部エージェントだけが動いていることがある（監査 41-重大1）
            if _RD[0] == n and mt < time.time() - 2 * 86400: continue  # 直前まで動いていた会話ではない
        except FileNotFoundError: continue
        except OSError: pass
        if (rt_(_CWD_OF[q]) == nf(r)) if q in _CWD_OF else not (shared and any(x[1] not in gone for x in E)): raise e
    return E


def _pick_conv(E, gone):
    """担当の会話：退いた会話を除き，隠していない会話を優先し，最後の発言が最も新しいもの（更新時刻は窓の終了で一斉に進む）"""
    live = [e for e in E if e[1] not in gone]
    def top(L, ok):  # 新しい順に見て，更新時刻が今の最良の時刻より古くなれば打ち切る（同じ時刻は会話 ID で決まるので続ける）
        best = None
        for i, e in sorted(enumerate(L), key=lambda x: -x[1][0]):
            if best and e[0] < best[0][0]: break
            if not ok(e): continue
            k = (min(e[0], last_activity(e[2])), e[1], -i)  # 同じ会話の記録が 2 か所にあれば，一覧で先のもの
            if best is None or k > best[0]: best = (k, e)
        return best and best[1]
    return top(live, lambda e: not _hidden(e[2], e[1])) or top(live or E, lambda e: True)


STOP_WAIT_SLACK_S = 120.0  # 停止フックが印を書いた後に，その停止の最後の応答が記録へ書かれるまでの余裕


def _wait_kind(sid, p):
    """印の waiting: の行（停止フックが通した時刻 @秒 つき）が今も有効なら mem か user．通した後に発言があれば待ちは終わっている．
    比べるのは行の時刻：印の更新時刻と比べると，再開した後にメモを足しただけで古い待ちが生き返る（監査 3-低5）"""
    d = os.environ.get("AROS_KEEP_DIR") or (None if os.environ.get("AROS_STATE_DIR") else CFG.get("keep_dir"))
    if not d: return None
    try:
        with open(os.path.join(d, str(sid)), encoding="utf-8", errors="replace") as h: m = re.findall(r"(?m)^waiting: (mem|user)\b.*@(\d+)[ \t\r]*$", h.read())
        return m[-1][0] if m and (_last_talk(p) or 0) <= int(m[-1][1]) + STOP_WAIT_SLACK_S else None
    except (OSError, ValueError, TypeError): return None


def _stop_wait(sid, p):
    """停止フックが「待ち」として止まることを許した会話か（票 65．印の waiting: の行）．user＝ユーザーの返答まで，mem＝余裕が下限の 3 倍（門の解除の線）へ戻るまで，新しい会話を開かない．
    メモリの記録が 3 分より古い・読めない時は待たせない（監視の不具合で永久に止めない）"""
    k = _wait_kind(sid, p)
    if k != "mem": return k
    try:
        r = jload(MEM_F); ok = 0 <= time.time() - os.path.getmtime(MEM_F) < 180 and r["commit_free_gb"] < 3 * r["min_commit_gb"]
        return "mem" if ok else None
    except (OSError, ValueError, KeyError, TypeError): return None


def orphan_targets(tnow=None):
    """票 29：稼働中のテーマで，続ける作業票があるのに，そのフォルダの会話の記録（内部エージェントも含む）が AROS_ORPHAN_S 秒（既定 20 分）以上どれも動いていないもの．
    12/22 テレメトリは rotate の偽の交代先（届け出 1be5ee3c）を信じて自ら止まり，監視は利用制限と受領待ちしか拾わないので 33 分放置された．
    配分の一時停止・停止の印・受領待ち・利用制限の見張りの対象は，それぞれの経路が再開するので除く．
    活動の時刻はフォルダの全会話で集計し，送り先は担当の会話（交代で退いた会話でない最新）を選ぶ（再監査 R05・R06）"""
    tnow = time.time() if tnow is None else tnow
    quiet = float(os.environ.get("AROS_ORPHAN_S", "1200"))
    if os.path.exists(QUOTA_STOP): return []
    nf, rt_, convs = _conv_index(tnow)
    paced = set()
    for s, o in _pace_marks().items():
        paced.add(str(s).lower())
        if o.get("cwd"): paced.update((nf(o["cwd"]), rt_(o["cwd"])))
    out = []; gone = pend = None
    for t in sdb().execute("select * from themes order by id"):
        r = t["path"]
        try:
            if not os.path.exists(pj_path(r)) or jload(pj_path(r)).get("state", "active") != "active": continue
            work = _theme_has_work(r)
        except Exception: continue  # 1 テーマの破損で見張りを止めない
        E = _theme_entries(r, nf, rt_, convs)
        if not E: continue  # 記録が無いテーマ（まだ始めていない）は対象外
        last = max(max(e[0] for e in E), _subs_mtime(E))
        if tnow - last < quiet: continue  # 親か内部エージェントのどれかが動いているなら対象外
        gone = _rot_retired() if gone is None else gone
        pend = _pending_all() if pend is None else pend
        mt, sid, p, cwd = _pick_conv(E, gone)
        if nf(r) in paced or any(e[1] in paced or e[1] in pend for e in E): continue
        if _awaits_user(p) or _stop_wait(sid, p): continue
        mw = _wait_kind(sid, p) == "mem"
        if not work and not mw: continue  # 作業票が無くても，メモリの回復を待って止まった会話は，回復したら起こす（監査 3-中1）
        out.append({"sid": sid, "jsonl": p, "cwd": r, "root": r, "quiet_s": int(tnow - last), "archived": _hidden(p, sid), "mem": mw})
    return out


ORPHAN_MEM_N = 12  # メモリの待ちが明けた再開の上限（1 日）．余裕が線の前後で揺れると正常な待ちが続くので，停滞の 3 回とは別に数える（設計値．監査 4-低3）
ORPHAN_WIN_N = 6  # 窓の側の失敗を回数に数えない上限（1 日）．1 回に 8〜15 分を使うので，直らない窓を無制限には試さない（設計値）
ORPHAN_ALIVE_S = 1800.0  # 試行からこの秒数より後にも発言があれば，その再開は成功していたとみなす（設計値：受領待ち 240 秒と孤立の検知 20 分より長く取る）


def _orphan_tick(st, log):
    """孤立したテーマを 1 周に 1 件だけ再開する．同じテーマへは AROS_ORPHAN_RETRY_S 秒（既定 1 時間）おき，1 日 3 回まで．
    試行の記録は orphan_tries に置く（orphans は一覧の整理の警告が毎回上書きする：再監査 R01）．
    監視の周回は毎回状態を読み直すので，走査の時刻と試行の記録は外部の操作の前にここで保存する（再監査 R2-04：保存されず 15 秒ごとに再試行した）"""
    if _MG_HOLD: return  # 本体が繰り返し消えている間は窓を開かない（試行の回数も使わない．監査 33-重大2）
    tnow = time.time()
    if tnow - st.get("orphan_scan_t", 0) < float(os.environ.get("AROS_ORPHAN_SCAN_S", "120")): return
    st["orphan_scan_t"] = tnow
    O = st.get("orphan_tries")
    if not isinstance(O, dict): O = st["orphan_tries"] = {}
    for k in [k for k, v in O.items() if not isinstance(v, dict) or tnow - v.get("t0", v.get("t", 0)) > 86400]: del O[k]  # 1 日 3 回の窓は最初の試行から 24 時間（監査 t29-低5）
    lim_sids = set(st.get("limits", {}))
    for x in orphan_targets(tnow):
        if x["sid"] in lim_sids or _hung_hold(st, x["cwd"]): continue  # 利用制限の再開（_limit_tick）に任せる．固まった窓へ送らない
        o = O.get(os.path.normcase(x["root"])) or {"n": 0, "t": 0, "t0": tnow, "first": now()}
        if (o["n"] or o.get("m")) and (_last_talk(x["jsonl"]) or 0) > o.get("t", 0) + ORPHAN_ALIVE_S: o = {"n": 0, "t": 0, "t0": tnow, "first": now()}  # 再開の後に動き続けた会話の新しい停止は数え直す（12/23 灯火：7 時間動いた後の停止を，前日の 3 回の上限で放置した）
        kn, cap = ("m", ORPHAN_MEM_N) if x.get("mem") and o.get("sid") != x["sid"] else ("n", 3); o.setdefault(kn, 0)  # 同じ会話が再び選ばれたら前の再開は失敗なので，停滞の側で数える（監査 5-低A）
        if o[kn] >= cap or tnow < o.get("pf_next", 0) or tnow - o.get("t", 0) < float(os.environ.get("AROS_ORPHAN_RETRY_S", "3600")): continue
        full = _quota_full()
        if full:  # 枠が満杯の間は新しい会話が応答できない：送らず，回数に数えない（12/27 テレメトリ2027 は 3 回を使い切り，枠が戻った後も再開されなかった）
            if st.get("orphan_full") != full: st["orphan_full"] = full; log.append(f"孤立したテーマの再開を待つ：{os.path.basename(x['root'])}（{full}）")
            jsave(ACCT_F, st); return
        st.pop("orphan_full", None)
        if gui_busy() or not screen_usable(): jsave(ACCT_F, st); return  # 画面が使えるまで待つ（次の周回．回数に数えない）
        O[os.path.normcase(x["root"])] = o
        t_, s_ = o["t"], o.get("sid"); o[kn] += 1; o["sid"] = x["sid"]; o["t"] = tnow; jsave(ACCT_F, st); m = orphan_resume(x)
        if _pf_held(m, o) or _gui_lost(m): o[kn] -= 1; o["t"] = t_; o["sid"] = s_
        elif "記録が一度もできない" in m and "交代元の会話へ" not in m and o.get("w", 0) < ORPHAN_WIN_N: o[kn] -= 1; o["sid"] = s_; o["w"] = o.get("w", 0) + 1  # 窓の側の失敗：窓が直った後の再開の回数を残す．指示文が交代元へ入った時は窓が動いているので数える（監査 72-低3）（12/28 灯火は仮想メモリの不足で 3 回を使い切った）
        jsave(ACCT_F, st); log.append(f"孤立したテーマを検知：{os.path.basename(x['root'])}（作業票があるのに会話が {x['quiet_s'] // 60} 分動いていない．最後の会話 {x['sid'][:8]}）→ {m}")
        return
    jsave(ACCT_F, st)


def orphan_resume(x, why="孤立したテーマの再開"):
    """孤立したテーマを新しい会話へ引き継ぐ（交代票と受領の仕組みで宛先と二重を防ぐ）．
    12/22 再監査 R2-01・R2-06：最後の会話への打鍵は，サイドバーに出ている会話を確かめられず別の承認待ちの会話へ届き，
    大きな応答で送信の確認が外れて余分な会話を開いたので廃止した"""
    if _accepted_live(x["sid"], x.get("root") or (root_of(x["cwd"]) if x.get("cwd") else None)): return "別の会話が受領済みなので，新しい会話は開かない"  # 監査 codex_t29re3-重大3
    nw = _newer_sibling(x)
    if nw: return f"同じフォルダの新しい会話 {nw[:8]} が続けているので，新しい会話は開かない"
    return "新しい会話へ引き継ぐ → " + account_handover({"sid": x["sid"], "jsonl": x["jsonl"], "cwd": x["cwd"]}, why=why)


LIMIT_LIFT_PCT = 95.0  # 公式の使用率がこれ未満なら枠は空いている．拒否は 100% で起きるので，表示の丸めと再開の直後の消費の分だけ下に置く


def _limit_lifted(o, cur):
    """記録された解除の時刻より前に枠が解放されたか（12/23：週の枠が 02:42 に 0% へ戻ったのに，記録の解除時刻 12/25 07:00 まで全会話が待った）．
    止まった会話の検知と記録の最後の更新のどちらより後に取得した，同じアカウントの公式の使用率だけを証拠にする．止めた枠の値が要り，もう一方の枠も空いていること"""
    if o.get("kind") not in ("five_hour", "seven_day") or not cur or o.get("acct") != cur or not _num(o.get("found_t")): return False
    u = _official_usage(cur)
    if not u or time.time() - u["t"] > OFFICIAL_LIVE_S: return False  # 古い値は，取得の後の消費を含まない（査読 codex_merge20261223-6）
    try: t0 = max(o["found_t"], os.path.getmtime(o["jsonl"]))
    except (OSError, KeyError, TypeError): t0 = o["found_t"]
    return u["t"] > t0 and all((u[k][0] < LIMIT_LIFT_PCT and u[k][1] > time.time()) if k in u else k in (u.get("idle") or ()) for k in ("five_hour", "seven_day"))


def _lift_key(o): return f"{os.path.normcase(os.path.abspath(str(o.get('cwd') or '')))}|{o.get('kind')}|{int(o.get('reset', 0)) // 3600}"


def _lift_count(st, o, tnow):
    """記録の解除時刻より前の再開を，フォルダ・枠・解除時刻（1 時間の刻み）ごとに数える．解除時刻を過ぎた項は消す"""
    if tnow >= o.get("reset", 0): return
    c = st.setdefault("lifts", {}); k = _lift_key(o); c[k] = c.get(k, 0) + 1
    for x in [x for x in c if (int(x.rsplit("|", 1)[1]) + 1) * 3600 < tnow]: del c[x]


def _limit_tick(st, log):
    """利用制限（5 時間・週）で止まった会話を見張り，解除の時刻を過ぎたら自動で再開する（12/16 ユーザー「アカウント切り替え（実質上限解放），
    5時間利用制限解放のいずれを常に見張り，自動的に活動を再開する．全スレッドについて」）．アカウントの切り替えは _account_tick が新しい会話へ引き継ぐ．
    裏でセッションを起動しない：ユーザーの窓のサイドバーの会話へ送るだけ"""
    if _MG_HOLD: return  # 同上（監査 33-重大2）
    tnow = time.time()
    if tnow - st.get("limit_scan_t", 0) < float(os.environ.get("AROS_LIMIT_SCAN_S", "60")): return
    st["limit_scan_t"] = tnow; cur = acct_now()
    L = st.setdefault("limits", {})
    seen = set()
    for x in limit_targets():
        seen.add(x["sid"]); o = L.get(x["sid"])
        if not o or o.get("reset") != x["reset"]: L[x["sid"]] = dict(x, acct=cur, n=0, found=now(), found_t=time.time()); log.append(f"利用制限を検知：{x['sid'][:8]}（{os.path.basename(x['cwd'])}．{x['kind']}．解除 {datetime.datetime.fromtimestamp(x['reset']).strftime('%m/%d %H:%M')}）")
    def _moved(o):  # 解除の後に記録が進んだ＝手で続けた・別の経路で再開した（監査 V-wip22b-1：進んだ会話へ「続き」を再送しない）
        try: return _act_t(o["jsonl"]) > max(o.get("reset", 0), o.get("found_t", 0)) + 30  # 基準は解除と項の作成の遅い方＋猶予（再監査-3：作成の直後の付随の書き込みで誤って外さない）
        except (OSError, KeyError, TypeError): return False
    def _stale(o): return tnow - o.get("found_t", o.get("reset", tnow)) > 86400  # 5 時間枠の停止の項は 24 時間で外す（再監査-3：アカウントが替わったまま残り続けない）
    for k in [k for k in L if k not in seen and (not L[k].get("quota") or L[k].get("n", 0) >= 5 or _moved(L[k]) or _stale(L[k]))]:
        if L[k].get("n", 0) < 5 and not L[k].get("quota"): log.append(f"利用制限の見張りから外した：{k[:8]}（再開済みか，同じフォルダの別の会話が後に応答した．この会話の作業は自動では再開しない）")  # 監査 merge20261223-B3
        del L[k]  # 再開した・手で続けた・最新でなくなった会話は外す（5 時間枠の停止の再開は送り終えるまで残す）
    q = st.get("queue", []); slots = _resume_slots(); forced = False
    try: gap = float(os.environ.get("AROS_RESUME_GAP_S", "120"))  # 再開は 1 本ずつ，この間隔で（枠の解放の直後の一斉の再開で消費と PC の負荷が跳ねる．12/18 ユーザーの指示 A）
    except ValueError: gap = 120.0
    cap_wait = float(os.environ.get("AROS_CAP_MAX_WAIT_S", "1800"))  # 上限で待つ長さの上限．超えたら周期あたり 1 件だけ上限を越えて通す（監査 V-wip22b-1：飢餓の防止）
    for sid, o in sorted(L.items(), key=lambda kv: (not _prio(kv[1].get("cwd")), kv[1].get("reset", 0))):  # 優先のテーマ，早く止まった会話の順
        if o.get("acct") and cur and o["acct"] != cur: continue  # アカウントが変わった：会話は続けられないので切り替えの引き継ぎ（_account_tick）に任せる
        if os.path.exists(QUOTA_STOP): break  # 停止の印がある間は送っても門が拒否する：印が外れてから送る（監査 5e6146d-低3）
        if any(y["sid"] == sid for y in q) or _accepted_from(sid) or _pending_from(sid) or _hung_hold(st, o.get("cwd")): continue  # 受領待ちの間に送り直さない（二重の交代先を作らない）
        early = tnow < o["reset"] + float(os.environ.get("AROS_LIMIT_GRACE_S", "90")); ck = "n0" if early else "n"  # 早い解除の試行は別に数える：その失敗で，本来の解除の後の再開の回数を使い切らない（監査 merge20261223-D1）
        if not early and o.pop("n0", None) is not None: o.pop("slow", None)  # 負荷の時間切れだけなら n0 は 0 に戻っている
        if o.get("n", 0) >= 5 or o.get(ck, 0) >= 5: continue
        if early:
            if not _limit_lifted(o, cur): continue
            lk_ = _lift_key(o)
            if st.get("lifts", {}).get(lk_, 0) >= 2:  # 交代先も拒否され続ける時に，新しい会話を増やし続けない（監査 merge20261223-B4）
                if not o.get("lift_max"): o["lift_max"] = 1; log.append(f"早い解除による再開は 2 回試した：{sid[:8]} は記録の解除時刻まで待つ")
                continue
            if not o.get("lift_log"): o["lift_log"] = 1; log.append(f"利用制限は記録の解除時刻より前に解除された（公式の使用率で確認）：{sid[:8]} を再開する")
        if tnow < o.get("pf_next", 0) or tnow - o.get("tried", 0) < float(os.environ.get("AROS_ACCT_RETRY_S", "60")): continue
        if 0 <= time.time() - st.get("resume_t", 0) < gap: break  # 前の再開から間を置く．次の周回で優先の順に続ける
        over = False  # cap_t＝空き 0 を最初に見た時刻．空きのある周期で消す（再監査-1：古い cap_t で即座に上限を越えない）
        if slots <= 0:
            o.setdefault("cap_t", tnow)
            if forced or tnow - o["cap_t"] < cap_wait:
                if o.get("wait") != "cap": o["wait"] = "cap"; log.append(f"利用制限は解除：同時のセッションが上限 {CFG.get('max_active')} に達しているので再開を待つ（{sid[:8]}）")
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
        nw = _newer_sibling(o)
        if not nw and o.get("jsonl") and o.get("cwd") and os.path.exists(o["jsonl"]) and _done_after(os.path.normcase(os.path.abspath(o["cwd"])), _act_t(o["jsonl"])):
            del L[sid]; log.append(f"再開しない：{sid[:8]} の後に同じフォルダの別の会話が応答し，隠されている（作業は自動では再開しない）"); continue
        if nw:  # 同じフォルダの新しい会話が作業を続けている：止めた側は再開しない（票 25）
            del L[sid]; log.append(f"再開しない：{sid[:8]} の後に同じフォルダの新しい会話 {nw[:8]} が続けている"); continue
        o.pop("wait", None); o["tried"] = time.time(); o[ck] = o.get(ck, 0) + 1; jsave(ACCT_F, st)
        try: m = limit_resume(o)
        except Exception as e: m = f"{sid[:8]}：失敗（{type(e).__name__}: {e}）"
        log.append(m); st.setdefault("resumes", []).append([now(), m]); st["resumes"] = st["resumes"][-200:]
        if "再開した" in m or "：成立" in m or ("引き継ぐ" in m and "受領なし" in m): st["resume_t"] = time.time(); _lift_count(st, o, tnow)  # 会話が動き出した時だけ間を置く：失敗は次の会話を待たせない
        if _pf_held(m, o): o[ck] -= 1
        elif "再開した" in m or "：成立" in m: o["n"] = 99; slots -= 1
        elif "引き継ぐ" in m and "受領なし" in m: slots -= 1  # 受領待ちの引き継ぎも 1 つの会話を動かす（監査-低5）．未成立・失敗は動かしていないので数えない（監査 V-wip22b-3）
        elif _gui_lost(m): o[ck] -= 1
        elif "時間切れ（PC の負荷）" in m and o.get("slow", 0) < 10: o[ck] -= 1; o["slow"] = o.get("slow", 0) + 1
        if early and o.get("n0", 0) >= 5 and o.get("n", 0) < 5: log.append(f"早い解除による再開は 5 回失敗した：{sid[:8]} は記録の解除時刻まで待つ")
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
    tag, r = _rotation(None, f" の後に引継ぎ {path} を読み，{os.getcwd()} で確認を挟まず続ける．")
    if r.get("status") == "reserved": return f"予約（交代票 {tag}．画面が使えない）．常駐の監視が画面の復帰で送る．この会話は作業を続け，引継ぎ {path} を更新し続ける"
    return f"成立（交代票 {tag}）．この会話の道具は以後拒否される．続行の印は受領の処理が扱ったので，道具を使わず一行で報告して応答を終える"


def rotate(root, extra=""):
    hp = os.path.join(root, "management", "HANDOFF.md")
    if not os.path.exists(hp) or time.time() - os.path.getmtime(hp) > 1800 or "- 次の一手：" not in rtext(hp):
        raise Refuse("先に aros.py handoff で引継ぎを書く（30 分以内の引継ぎの項が要る）")
    try: write_now(db(root), root, fresh=True)  # 新しい会話が開始時に読む NOW から旧い会話向けの交代の節を除く（票 24）
    except Exception: pass
    try: tag, r = _rotation(root, "", extra)
    except BaseException as ex:  # Refuse 以外の例外・中断でも巻き戻す（監査 1fc4955-低5）
        me = str(caller_session() or "").lower()
        # 自分の受領待ちの票を失効させる（pending のまま残すと NOW の交代の節が戻らない．監査 1fc4955 再-中1）．
        # ただし送信済みの票（sent_t）と中断（KeyboardInterrupt・SystemExit）では失効させない：交代先が起動中で，失効させると takeover が拒否され交代が宙に浮く（監査 b62d6a6-中）．
        for q in ([] if isinstance(ex, (KeyboardInterrupt, SystemExit)) else glob.glob(os.path.join(ROT_D, "*.json"))):
            try:
                with locked(q):
                    o = jload(q)
                    if me and str(o.get("from") or "").lower() == me and o.get("status") == "pending" and not o.get("sent_t"): o.update(status="expired", expired_t=time.time(), why="交代の未成立（例外）"); jsave(q, o)
            except Exception: pass
        try: write_now(db(root), root, fresh=False)  # 未成立：この会話は続くので交代の節を NOW に戻す（監査 a395a8c-5）
        except Exception: pass
        try: jupdate(pj_path(root), lambda pj: pj.setdefault("rotations", []).append([now(), "未成立"]))
        except Exception: pass
        raise
    if r.get("status") == "reserved":
        jupdate(pj_path(root), lambda pj: pj.setdefault("rotations", []).append([now(), tag, "予約"]))
        return (f"予約（交代票 {tag}．画面が使えない：RDP の切断・ロック）．常駐の監視が画面の復帰で新しい会話を開いて送る．"
                f"この会話は作業を続け，区切りごとに aros.py handoff で引継ぎを更新する（新しい会話は実行の時点の HANDOFF.md を読む）．予約中は門が上限の拒否を猶予する")
    return f"成立（交代票 {tag}，交代先 {str(r.get('to'))[:8]}）．この会話の道具は以後拒否される．続行の印は受領の処理が扱ったので，道具を使わず一行で報告して応答を終える"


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
    if _stale_copy(root):
        rel = fix and release_ok(); up = rel and upgrade_from_body(root, auto=True)  # 本体が未合格の間は更新だけを見送り，他の修復の報告と後ろの検査を続ける（12/24：拒否の例外が doctor 全体を止めていた）
        out.append((f"版が古い：{pv} < {bv}" if _vt(bv) > _vt(pv) else f"版 {bv} は同じだが，写しの中身が本体と違う") + ("（更新した）" if up else "（rollback で自動の更新を止めているので更新しない．再開は本体から upgrade）" if rel else "（本体の今の版に回帰試験の合格の記録が無いので更新を見送った）" if fix else ""))
    try: jload(os.path.join(root, "governance", "REQUIREMENTS.json")); jload(os.path.join(root, "knowledge", "LESSONS.json"))
    except Exception as e: out.append(f"台帳の JSON が読めない：{e}（git の履歴から戻す）")
    return out or ["問題なし"]


def _stale_copy(root):
    """テーマの写しが本体より古いか：版が小さいか，版が同じで中身が違う（同じ版番号のまま直した版も配る．チャットの査読 A16-H14）"""
    bv = body_version(); pv = jload(pj_path(root)).get("aros_version"); own = os.path.join(root, ".aros", "aros.py")
    if not bv or not AROS_HOME or _vt(bv) < _vt(pv): return False
    try: return _vt(bv) > _vt(pv) or (os.path.isfile(own) and sha_norm(own) != sha_norm(os.path.join(AROS_HOME, "aros.py")))
    except OSError: return False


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


def _min_commit(): return _first_num(_min_commit_default(), AROS_MIN_COMMIT_GB=os.environ.get("AROS_MIN_COMMIT_GB"), min_commit_gb=CFG.get("min_commit_gb"))


MIN_COMMIT_GB = _min_commit()


def lease(res, limit, ttl_min, holder):
    cf = commit_free_gb()
    if res == "agents" and cf is not None and cf < MIN_COMMIT_GB:
        raise Refuse(f"PC のコミットの余裕 {cf:.1f} GB が {MIN_COMMIT_GB:g} GB 未満．内部エージェントを増やさず直列に処理する")
    try:
        limit = int(limit); ttl = float(ttl_min)
    except ValueError: raise Refuse("上限は整数，--ttl は分（数）で指定する")
    if limit < 1 or not (0 <= ttl <= 1440): raise Refuse("上限は 1 以上，--ttl は 0〜1440 分")
    lc = CFG.get("lease_caps"); lc = lc.get(res) if isinstance(lc, dict) else lc and f"{lc}（資源ごとの表でない）"
    cap = _first_num(AGENTS_MAX_DEFAULT if res == "agents" else None, 1, lease_caps=lc, max_agents=CFG.get("max_agents") if res == "agents" else None)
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
                r = subprocess.run([_py(), "-X", "utf8", os.path.join(wcopy, "tests", os.path.basename(t))], cwd=wcopy,
                                   capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
            except subprocess.TimeoutExpired: raise Refuse(f"試験 {os.path.basename(t)} が 600 s で終わらない")
            if r.returncode != 0: raise Refuse(f"試験 {os.path.basename(t)} が不合格：{(r.stdout + r.stderr)[-300:]}")
        shutil.rmtree(work, ignore_errors=True)
        dst = os.path.join(lib, name); old = dst + ".old"
        pv = os.path.join(AROS_HOME, "library", "PROVENANCE.json"); src = {"from_theme": jload(pj_path(root)).get("theme_id"), "from": skill_dir, "at": now(), "tests": [os.path.basename(t) for t in tests]}
        with locked(pv):  # 入れ替えと出所の記録を 1 つの処理だけが行う（チャットの査読 A16-H16）
            P = jload(pv) if os.path.exists(pv) else {}  # 読めない時は入れ替える前に止まる
            if os.path.exists(old) and not os.path.exists(dst): os.replace(old, dst)  # 前回が入れ替えの途中で落ちた：正常な旧版を戻してから始める
            if os.path.exists(old): shutil.rmtree(old)
            if os.path.exists(dst): os.replace(dst, old)  # 旧版は退避してから入れ替える
            try: os.replace(new, dst); P[name] = src; jsave(pv, P)
            except BaseException:
                if os.path.exists(old):
                    if os.path.exists(dst): os.replace(dst, new)
                    os.replace(old, dst)
                raise
            shutil.rmtree(old, ignore_errors=True)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        if work: shutil.rmtree(work, ignore_errors=True)  # 不合格・時間切れでも消す（Codex 21）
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


GATES = ("ctx_guard.py", "mem_guard.py", "watch_boot.py")  # 門：本体の作業ツリーでなく，回帰試験に合格した版の写し（~/.aros/env）を動かす（監査 A06）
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
    py = _py().replace("\\", "/"); mg = os.path.join(GATE_D, "mem_guard.py").replace("\\", "/")
    cg = os.path.join(GATE_D, "ctx_guard.py").replace("\\", "/")
    # 写しが消えても全会話の道具を止めない（python は無いファイルで exit 2＝拒否になる．監査 V06-05）：ファイル名を保ったまま有無を確かめて実行する
    gate = {"type": "command", "command": f'"{py}" -I -S -c "import os,runpy,sys;p=sys.argv[1];os.path.isfile(p) and runpy.run_path(p,run_name=chr(95)*2+chr(109)+chr(97)+chr(105)+chr(110)+chr(95)*2)" "{cg}"', "timeout": 15}
    return [("PreToolUse", "ctx_guard.py", {"matcher": "", "hooks": [gate]}),  # 1 回の起動で測定・警告・拒否（道具ごとの費用を半分に）
            ("Stop", "ctx_guard.py", {"hooks": [gate]}),  # 最後の応答文が日本語でなければ差し戻す（12/16 ユーザー「全て日本語で．ログも」）
            ("PreToolUse", "mem_guard.py", {"matcher": "^(Agent|Task)$", "hooks": [{"type": "command", "command": f'"{py}" -I -S "{mg}" agent', "timeout": 30}]}),
            ("SessionStart", "mem_guard.py", {"hooks": [{"type": "command", "command": f'"{py}" -I -S "{mg}" start', "timeout": 30}]})]


def _gate_py_dead(cmd):
    """フックの命令が指す Python（Store 版でない完全なパス）が無ければ，そのパス．起動できないフックは道具を止めず，門が黙って効かなくなる．
    起動しては確かめない：仮想メモリの不足の時に，正常な Python を壊れていると誤り，Store 版へ戻してしまう（再監査-中1）"""
    m = re.match(r'"([^"]*[\\/]pythonw?\.exe)"', cmd, re.I); q = m.group(1) if m else ""
    if not q or not os.path.isabs(q) or "windowsapps" in q.lower(): return ""
    return "" if os.path.lexists(q) else q


def gate_py_probs():
    """登録済みの AROS の門のうち，Python が無いもの（check の要対処．票 38 の再監査-中2）"""
    try: hk = jload(os.path.join(os.path.expanduser("~"), ".claude", "settings.json")).get("hooks", {}); cs = {h["command"] for L in hk.values() for e in L for h in e.get("hooks", []) if isinstance(h.get("command"), str)}
    except (OSError, ValueError, AttributeError, TypeError): return []
    g = [c for c in cs if any(os.path.join(GATE_D, n).replace("\\", "/").lower() in c.replace("\\", "/").lower() for n in GATES)]
    return [f"文脈とメモリの門のフックが指す Python が無い（{q}）：門が効いていない．本体で `aros.py setup --apply-hooks` を実行して書き直す" for q in sorted({_gate_py_dead(c) for c in g} - {""})]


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
        mine = [h for e in L for h in e.get("hooks", []) if re.search(r"[/\\\\]" + re.escape(mark) + r'"?(\s|$)', h.get("command") or "") and nm(e.get("matcher")) == nm(ent.get("matcher"))]
        if mine:  # 既にある：作業ツリー・~/.claude/hooks の門を指していれば写しへ移す（引数と python は保つ）
            for h in mine:
                c0 = h["command"]; m_ = re.match(r'"([^"]*WindowsApps[^"]*)"', c0, re.I); q_ = _py(m_.group(1)).replace("\\", "/") if m_ else ""
                if m_ and q_ != m_.group(1).replace("\\", "/"): c0 = h["command"] = f'"{q_}"' + c0[m_.end():]; added.append(f"{ev_}:{mark} の Python を Store 版でないものへ移した")
                q0 = _gate_py_dead(c0)
                if q0 and sys.executable:  # 移した先の Python が消えた（票 38 の監査-中2）
                    q_ = _py(os.path.join(os.path.dirname(sys.executable), re.split(r"[\\/]", q0)[-1])).replace("\\", "/")
                    if q_.lower() != q0.replace("\\", "/").lower(): c0 = h["command"] = f'"{q_}"' + c0[len(q0) + 2:]; added.append(f"{ev_}:{mark} の Python が無いので書き直した")
                if tail not in c0.replace("\\", "/"):
                    c1 = re.sub(r'"[^"]*' + re.escape(mark) + '"', lambda _: f'"{tail}"', c0)
                    h["command"] = c1 if tail in c1 else want; added.append(f"{ev_}:{mark} を写しへ移した")
            continue
        L.append(ent); added.append(f"{ev_}:{mark}")
    up = d.get("hooks", {}).get("UserPromptSubmit", [])  # 0.4 の発言ごとの見張りは門に置き換えた（二重に測らない）
    for e in up:
        n0 = len(e.get("hooks", [])); e["hooks"] = [h for h in e.get("hooks", []) if "ctx_guard.py" not in (h.get("command") or "")]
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
    if not (isinstance(r, dict) and r.get("ok") and r.get("sha") == sha_norm(os.path.join(AROS_HOME, "aros.py"))): return False
    try: return bool(r.get("gates")) and r["gates"] == {g: sha_norm(os.path.join(AROS_HOME, "env", os.path.basename(g))) for g in r["gates"]}  # 門も試験した版と同じ時だけ（チャットの査読 A16-C03）．門の一覧は記録のものを使う：この写しの GATES を使うと，門を足した版へ二度と更新しない（監査 fix18-F6）
    except OSError: return False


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


# 指紋の外の実物（~/.claude の設定・規則，governance/，archives_index/，VS Code の拡張，会話の記録，木の全ての .ps1）を読む試験：合格を使い回さず毎回走らせる（監査 merge20261224-K1）
LIVE_TESTS = {"test_env.py", "test_facts.py", "test_lossless.py", "test_official.py", "test_ps1_bom.py", "test_rc_account.py", "test_rotate_optimum.py"}


def _tests_fp(ts):
    """試験の結果を左右するものの指紋：これが同じ間だけ，前の走行の合格を使う（_release_check）"""
    fs = [os.path.join(HERE, n) for n in ("aros.py", "VERSION", "README.md", os.path.join("management", "REVIEW_REGISTER.json"))] + list(ts)
    fs.append(os.path.join(os.path.expanduser("~"), ".claude", "hooks", "keep-running.js"))  # test_quota_guard・test_quota_pace が実物を動かす
    if os.environ.get("AROS_TEST_TARGET"): fs.append(os.path.abspath(os.environ["AROS_TEST_TARGET"]))  # 差し替えた対象の中身（チャットの査読 A16-H03）
    ex = [[x, os.path.getsize(x), int(os.path.getmtime(x))] for x in (shutil.which(n) for n in ("git", "node")) if x and os.path.exists(x)]  # 試験が使う道具の版（起動せず，ファイルの大きさと時刻で見る）
    fs.append(CONFIG_PATH)  # AROS_CONFIG を差し替えない試験は実物の設定を読む（監査 fix16-M1）
    cl = os.path.join(HERE, ".claude"); own = {os.path.join(cl, n) for n in ("keep-running", "settings.local.json")}  # 会話の印とこの PC だけの設定は試験の対象でない（監査 K3）
    for d in ("env", "evals", "templates", "library", ".claude", os.path.join("knowledge", "baseline")):
        for r, ds, ns in os.walk(os.path.join(HERE, d)):
            ds[:] = sorted(x for x in ds if x != "__pycache__"); fs += [f for f in (os.path.join(r, n) for n in sorted(ns)) if f not in own]
    ev = sorted([k.upper(), v] for k, v in os.environ.items() if k.upper().startswith("AROS_") and k.upper() != "AROS_TEST_JOBS")  # AROS_TEST_TARGET などは試験の対象を変える．同時数は結果を変えない
    return hashlib.sha256(json.dumps([sys.version, ev, ex] + [[f, sha_norm(f)] for f in fs if os.path.isfile(f)]).encode()).hexdigest()


def _release_check():
    res, fails = {}, {}; sha0, g0 = sha_norm(os.path.join(HERE, "aros.py")), gate_shas(os.path.join(HERE, "env"))  # 試験する版の指紋（門も含む．監査 V05b-2）
    # 試験は 1 本ごとに別プロセス・別の一時フォルダで動き互いに独立なので，同時に走らせる（12/18）．長いもの（package の 3 本・ops・drift）を先頭に置く．同時数は AROS_TEST_JOBS（既定 4．PC の操作を妨げない上限）
    from concurrent.futures import ThreadPoolExecutor
    # 合格した試験を 1 本ごとに残し，やり直しでは残りだけを走らせる（12/24：CPU の飽和で一部が時間切れになるたびに全部をやり直していた）．指紋が同じで 24 時間以内の合格だけを使う．指紋の外の実物を読む LIVE_TESTS は毎回走らせる
    pp = os.path.join(STATE_DIR, "release_partial.json"); os.makedirs(STATE_DIR, exist_ok=True); lk = os.path.join(STATE_DIR, "release-check.lock"); mu = threading.Lock()
    def one(t):
        r = run1(t); n = os.path.basename(t)
        with mu:
            if _tests_fp(ts) == fp:  # 試験の間に木が変わっていれば残さない
                if r[0] == 0: part["ok"][n] = time.time()
                else: part["ng"][n] = part["ng"].get(n, 0) + 1
                jsave(pp, part)
            try:
                if open(lk, encoding="utf-8").read().strip() == str(os.getpid()): os.utime(lk)  # 2 時間を超える走行の錠を，別の実行に古いとみなさせない
            except OSError: pass
            print(f"{now()} {'合格' if r[0] == 0 else '不合格'} {n}" + ("" if r[0] == 0 else f"（終了コード {r[0]}）\n{r[1]}"), file=sys.stderr, flush=True)  # 途中で止めても不合格の理由が残るよう，その場で書く（2027/01/01：test_audit45 の理由を失った）
        return r
    def run1(t):
        try:
            p = subprocess.run([_py(), "-X", "utf8", t], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5400, cwd=HERE, env=dict(_child_env(), AROS_NO_ARCHIVE="1", AROS_RELEASE_CHECK="1", AROS_PANE_MIN_GB="0"))  # 会話の ID を渡さない（監査 merge20261223-5）
            return p.returncode, "\n".join(l for l in (p.stdout + "\n" + p.stderr).splitlines() if l.strip() and not l.startswith("合格"))[-2000:]  # 時々落ちる試験の原因を後から特定できるよう，合格の行を除いた出力の末尾を残す（12/15 test_ops が 1 回だけ不合格で再現せず）
        except subprocess.TimeoutExpired: return "時間切れ", ""
    ts = sorted(sorted(glob.glob(os.path.join(HERE, "evals", "test_*.py"))), key=lambda t: os.path.basename(t) not in ("test_package.py", "test_package_approval.py", "test_package_life.py", "test_ops.py", "test_drift.py"))
    try: jobs = max(1, int(os.environ.get("AROS_TEST_JOBS") or 4))
    except ValueError: jobs = 4
    fp = _tests_fp(ts)
    try: part = jload(pp)
    except (OSError, ValueError): part = {}
    if not (isinstance(part, dict) and part.get("fp") == fp and isinstance(part.get("ok"), dict) and isinstance(part.get("ng"), dict)): part = {"fp": fp, "ok": {}, "ng": {}}
    part = {"fp": fp, **{k: {n: v for n, v in part[k].items() if isinstance(v, (int, float)) and not isinstance(v, bool)} for k in ("ok", "ng")}}  # 数でない値は使わない（チャットの査読 A16-M05）
    used = [t for t in ts if os.path.basename(t) not in LIVE_TESTS and 0 <= time.time() - part["ok"].get(os.path.basename(t), 0) < 86400]; todo = [t for t in ts if t not in used]
    got = {t: (0, "") for t in used}
    with ThreadPoolExecutor(jobs) as ex: got.update(zip(todo, ex.map(one, todo)))
    for t in sorted(ts):
        rc, out = got[t]; res[os.path.basename(t)] = rc
        if rc and out: fails[os.path.basename(t)] = out
    ok = all(v == 0 for v in res.values()) and bool(res); bv = body_version()
    if fails: res["不合格の出力"] = fails  # 合否の判定の後に足す（判定に混ぜない）
    if used: res["前の走行の合格を使った"] = sorted(os.path.basename(t) for t in used)
    if part["ng"]: res["同じ版での不合格の回数"] = dict(part["ng"])  # 時々落ちる試験を，やり直しの合格で隠さない
    if ok and _tests_fp(ts) != fp: ok = False; res["試験中の編集"] = "試験の対象の木が試験の間に変わった"
    if ok and (sha_norm(os.path.join(HERE, "aros.py")), gate_shas(os.path.join(HERE, "env"))) != (sha0, g0): ok = False; res["試験中の編集"] = "aros.py か門が試験の間に変わった"
    if ok:
        try: res["門の写しを更新"] = install_gates(os.path.join(HERE, "env"), g0) or "変更なし"  # 合格した版だけが全会話の門になる（記録より先に写す．監査 V05b-3）
        except Exception as e: ok = False; res["門の写しの失敗"] = str(e)[:300]
    jupdate_create(shared("releases.json"), lambda o: o.__setitem__(bv, {"ok": ok, "sha": sha0, "gates": g0, "t": now(), "tests": res}))
    if ok: jupdate_create(shared("approved.json"), lambda o: o.__setitem__(sha0, {"version": bv, "t": now()}))  # 合格した指紋の消えない一覧（版ごとの記録は再検査で上書きされる）
    return ok, res


def jupdate_create(p, fn):
    if not os.path.exists(p): jsave(p, {})
    return jupdate(p, fn)


def upgrade_from_body(root, auto=False):  # 回帰試験に合格した版だけを，一時ファイルから原子的に入れ替える．旧版は版ごとに残す（査読 E02・E05・E06）．auto＝自動の更新：rollback が止めたテーマは替えずに False を返す
    if not release_ok(): raise Refuse(f"本体の版 {body_version()} は回帰試験の合格の記録が無い（本体で `aros.py release-check`）．配布しない")
    src = os.path.join(AROS_HOME, "aros.py"); dst = os.path.join(root, ".aros", "aros.py"); bv = body_version()
    with open(src, "rb") as f: body = f.read().replace(b"\r\n", b"\n")
    sha = hashlib.sha256(body).hexdigest()
    if sha != (jload(shared("releases.json")).get(bv or "") or {}).get("sha"): raise Refuse("本体の aros.py が合格の確認の後に変わった．配布しない（本体で `aros.py release-check` の後にやり直す）")  # 監査 audit20-6
    compile(body, src, "exec")  # 構文だけを確かめる（書き出さない）
    with locked(dst):  # 同時の更新で，後の処理が新しい版を旧い版の控えとして残し，rollback が戻らなかった（監査 audit20-6）
        pj0 = jload(pj_path(root)); pv = pj0.get("aros_version")
        if auto and not pj0.get("autoupgrade", True): return False  # 錠を待つ間に rollback が自動の更新を止めた（監査 audit22-4）
        def resume(pj):  # 明示の更新は自動の更新を再開する．錠の外で書くと直後の rollback の停止を消し（監査 audit23），置き換えの前に書くと更新の失敗でも停止が消えた（監査 audit24-1）
            if not auto and not pj.get("autoupgrade", True): pj["autoupgrade"] = True
        same = os.path.exists(dst) and sha_norm(dst) == sha
        if same and pv == bv:
            if not auto and not pj0.get("autoupgrade", True): jupdate(pj_path(root), resume)
            return True  # 先の処理が同じ版へ更新し終えている．中身が同じでも版が上がる時は控えを残す：残さないと rollback が「戻す版が無い」と拒否した（test_ops）
        if os.path.exists(dst):
            bk = os.path.join(root, ".aros", "backups"); os.makedirs(bk, exist_ok=True)
            shutil.copy2(dst, os.path.join(bk, f"aros_{pv}_{datetime.datetime.now().strftime('%Y%m%d%H%M%S%f')}.py"))
        write_atomic(dst, body.decode("utf-8"))
        def f(pj): pj["aros_version"] = bv; pj.setdefault("upgrades", []).append([now(), pv, bv, "自動（試験合格の版）"]); resume(pj)
        jupdate(pj_path(root), f); return True


def rollback(root):  # 直前の版へ戻し，自動の更新を止める（正常な構成への復元．査読 E05）
    dst = os.path.join(root, ".aros", "aros.py")
    with locked(dst):  # 更新と同じ錠：更新の途中に割り込むと，戻した版が上書きされた（監査 audit22-4）
        bk = sorted(glob.glob(os.path.join(root, ".aros", "backups", "aros_*.py")), key=os.path.getmtime)
        if not bk: raise Refuse("戻す版が無い（.aros/backups/）")
        with open(bk[-1], "rb") as f_: old = f_.read().replace(b"\r\n", b"\n").decode("utf-8")
        write_atomic(dst, old); ver = os.path.basename(bk[-1]).split("_")[1]
        def f(pj): pj["aros_version"] = ver; pj["autoupgrade"] = False; pj.setdefault("upgrades", []).append([now(), "rollback", ver])
        jupdate(pj_path(root), f)
    return ver


def upgrade(root):  # 本体から明示に配る（試験の合格が要る）．自動の更新を止めていたテーマも再開する
    dst = os.path.join(root, ".aros", "aros.py")
    if os.path.abspath(dst) == os.path.abspath(__file__): raise Refuse("upgrade は本体から実行する")
    old = jload(pj_path(root)).get("aros_version"); upgrade_from_body(root)
    return old, body_version()


def session_start(stdin_text):
    try: j = json.loads(stdin_text or "{}")
    except Exception: j = {}
    root = root_of(j.get("cwd") or os.getcwd())
    if not root: return ""
    pinned = os.path.join(root, ".aros", "aros.py"); warn = ""
    if os.path.isfile(pinned) and os.path.abspath(pinned) != os.path.abspath(__file__):
        r = subprocess.run([_py(), "-X", "utf8", pinned, "session-start"], input=json.dumps(j), capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode == 0 and r.stdout.strip(): return r.stdout
        warn = f"[AROS 警告] テーマに固定した版 .aros/aros.py が失敗した（終了コード {r.returncode}：{(r.stderr or '')[-200:]}）．本体の版で表示する．`aros.py upgrade` を検討．\n"
    c = db(root); write_now(c, root)
    return warn + rtext(os.path.join(root, "management", "NOW.md"))


MUTATING = {"register", "pause", "resume", "directive", "migrate", "add", "next", "start", "done", "fail", "infeasible", "defer", "unstall", "supersede", "handoff", "lesson", "approve", "now", "upgrade", "rotate", "doctor", "criteria-reset", "request-approval", "rollback", "exp", "exp-flag", "replan"}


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
    if a[0] == "watch-allow":
        if len(a) < 2: raise Refuse('watch-allow "<理由>" | watch-allow --clear')
        print(watch_allow("" if a[1] == "--clear" else a[1])); return 0
    if a[0] == "watch-task": print(watch_task("--apply" in a)); return 0
    if a[0] == "account-watch" and _watch_exec(): return 0
    if a[0] == "account-watch": print(account_watch(once="--once" in a)); return 0
    if a[0] == "usage":
        f = shared("usage_book.json"); b = _qload(f, None, _usage_ok) if os.path.exists(f) else None
        print("作成：" + usage_page(b) if b else "台帳がまだ無い（常駐の監視 account-watch が作る）"); return 0
    if a[0] == "quota-override":
        if len(a) < 3: print("使い方：aros.py quota-override <期限 ISO|off> \"<ユーザーの発言の原文の一部>\""); return 2
        print(quota_override(root_of(os.getcwd()), a[1], a[2])); return 0
    if a[0] == "quota-obs": print(quota_obs(a[1] if len(a) > 1 else None, a[2] if len(a) > 2 else None, a[3] if len(a) > 3 else None)); return 0
    if a[0] == "pace-off":
        for k in ("AROS_SESSION", "CLAUDE_CODE_SESSION_ID"): os.environ.pop(k, None)  # 名乗りを使わず，門の記録から呼び出し元を確かめる
        print(pace_off(a[1] if len(a) > 1 else "", a[2] if len(a) > 2 else "", caller_session())); return 0
    if a[0] == "issue": print(issue_add(a[1] if len(a) > 1 else "", caller_session(), os.getcwd())); return 0
    if a[0] == "issue-done": print(issue_done(a[1] if len(a) > 1 else "", a[2] if len(a) > 2 else "")); return 0
    if a[0] == "orphan-shells":
        L = orphan_shells(); print("\n".join(["PID\t開始\tCPU 秒\tMB"] + [f"{p}\t{datetime.datetime.fromtimestamp(c):%m/%d %H:%M}\t{u:.0f}\t{m:.0f}" for p, c, _, u, m in L] + [_shell_msg(L)]) if L else "対象なし"); return 0  # 一覧だけ（終わらせない）
    if a[0] == "retire-procs": print("\n".join(retire_procs(kill="--kill" in a)) or "対象なし"); return 0  # 既定は一覧だけ
    if a[0] == "tidy-threads": print("\n".join(tidy_threads(dry="--dry" in a)) or "整理済み"); return 0
    if a[0] == "name":  # このテーマの会話の名前（一覧の題）
        r = root_of(os.getcwd())
        if not r: raise Refuse("AROS のテーマのフォルダで実行する")
        if len(a) < 2: print(thread_name(r)); return 0
        jupdate(pj_path(r), lambda pj: pj.update(thread_name=a[1])); print("名前：" + a[1]); return 0
    if a[0] == "account-handover":  # 手動：切り替えの後に引き継ぐべき会話を表示し，--apply で引き継ぐ
        st = jload(ACCT_F) if os.path.exists(ACCT_F) else {}; cur = acct_now()
        ts = account_targets(st, cur, float(a[a.index("--before") + 1]) if "--before" in a else time.time())
        for k_ in [k_ for k_, v_ in (st["own"] if isinstance(st.get("own"), dict) else {}).items() if v_ == cur]: print(f"{k_[:8]}：今のアカウントで利用者が続けているので除く（失敗の応答で止まれば対象に戻る）", file=sys.stderr)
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
    if a[0] == "reclaim":
        if len(a) < 2: raise Refuse("reclaim <交代票>")
        print(reclaim(a[1])); return 0
    if a[0] == "release-check":
        ok, res = release_check(); print(("合格：" if ok else "不合格：") + json.dumps(res, ensure_ascii=False))
        if ok and os.environ.get("AROS_NO_PUSH") != "1":  # 票 20：合格した版だけを GitHub の非公開の倉庫へ逐次 push（個人情報の走査つき．失敗しても合格は保つ）
            try:
                p = subprocess.run([_py(), "-X", "utf8", os.path.join(HERE, "env", "publish.py"), "--push"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, cwd=HERE)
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
    if not IS_BODY and _stale_copy(root) and not os.environ.get("AROS_UPGRADED") and not os.environ.get("AROS_NO_AUTOUPGRADE") and jload(pj_path(root)).get("autoupgrade", True) and release_ok():
        if upgrade_from_body(root, auto=True): print(f"AROS を {pv} → {bv} に自動で更新した", file=sys.stderr)  # テーマの写しが古ければ本体の新しい版に自分で入れ替えて，同じ命令をやり直す（最新版の常時配布）
        r = subprocess.run([_py(), "-X", "utf8", os.path.join(root, ".aros", "aros.py")] + sys.argv[1:], env=dict(os.environ, AROS_UPGRADED="1"))
        return r.returncode
    c = db(root); cmd = a[0]; rc = 0
    need = {"directive": 2, "migrate": 2, "promote": 2, "add": 5, "start": 2, "done": 2, "fail": 3, "infeasible": 3, "defer": 4, "unstall": 3, "supersede": 4, "handoff": 4, "lesson": 6, "approve": 3, "request-approval": 2, "criteria-reset": 3, "exp": 7, "exp-flag": 4, "brief": 2, "replan": 2}
    named = {}
    for k in ("--watch", "--force", "--session", "--claim", "--no-exp", "--task"):  # 名前つきの引数を位置の引数から除く
        if k in a:
            i = a.index(k)
            if i + 1 >= len(a): raise Refuse(f"{k} の値が無い")
            named[k] = a[i + 1]; a = a[:i] + a[i + 2:]
    caller = caller_session() if cmd in ("start", "done", "fail", "infeasible", "defer", "exp") else None
    if cmd in need and len(a) < need[cmd]: raise Refuse(f"{cmd} の引数が足りない（使い方は aros.py --help）")
    if cmd in ("check", "now", "done", "report", "status", "next") or cmd in MUTATING: stale_scan(c, root)
    if cmd == "add": print(add(c, root, a[1], a[2], a[3], a[4], a[5] if len(a) > 5 else "", named.get("--watch", "")))
    elif cmd in ("next", "start") and paused(root): raise Refuse("停止中のテーマ（resume で再開）")
    elif cmd == "next":
        r = claim(c, caller_session() or named["--claim"]) if "--claim" in named else (ready(c) or [None])[0]  # 所有者は会話 ID（監査 0.5-1）
        print(json.dumps(dict(r), ensure_ascii=False) if r else "票なし")
        if not r:
            for k, w in stagnant(c).items(): print(stag_text(k, w), file=sys.stderr)
    elif cmd == "start": start(c, a[1], caller)
    elif cmd == "done": ok = done(c, root, a[1], caller, named.get("--force", ""), named.get("--no-exp", "")); print("完了" if ok else "不合格"); rc = 0 if ok else 1
    elif cmd == "fail": fail(c, a[1], a[2], caller, named.get("--force", ""), named.get("--no-exp", ""))
    elif cmd == "infeasible": infeasible(c, a[1], a[2], caller, named.get("--force", "")); print("実行不能として記録")
    elif cmd == "defer": defer(c, a[1], a[2], a[3], caller, named.get("--force", "")); print("保留として記録")
    elif cmd == "drift": d = drift(c, root); print("\n".join("- " + x for x in d) or "逸脱なし"); rc = 1 if d else 0
    elif cmd == "terminal":
        n, rows = terminal(c); print("票の終わり方：" + "，".join(f"{k} {v}" for k, v in n.items()))
        for x in rows: print(f"- #{x['id']} {x['req']} {x['kind']}：{x['title'][:40]}（{x['detail']}）")
    elif cmd == "family":
        if len(a) == 2: raise Refuse("family <系統の名> <原理> [既存の系統との違い]")
        print("登録：" + family_add(c, *a[1:4]) if len(a) > 2 else "\n".join(f"- {r['name']}：{r['principle']}" for r in c.execute("select * from family order by t")) or "登録なし")
    elif cmd in ("exp", "exp-flag"):
        print(f"記録 {exp_add(c, root, *a[1:7], a[7] if len(a) > 7 else '', caller, named.get('--task', '')) if cmd == 'exp' else exp_flag(c, root, *a[1:4])}"); w = stag_state(c, a[1])["why"]
        if w: print(stag_text(a[1], w))
    elif cmd == "brief":
        p = brief(c, root, a[1]); print(f"材料：{p}\n経緯を渡さず，内部エージェント research-director にこのファイルのパスだけを渡す（係が無ければ `doctor --fix` で雛形から補う．内部エージェントを使えない時は，別の模型の査読に同じファイルを渡す）．回答は言い換えずに {os.path.join(os.path.dirname(p), 'answer_' + os.path.basename(p)[6:])} へ保存する")
    elif cmd == "replan": print(replan(c, root, a[1], a[2]) if len(a) > 2 else f"書式を作った：{replan_new(c, root, a[1])}\n埋めてから `replan {a[1]} <この文書>`")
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
