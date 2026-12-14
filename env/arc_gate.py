"""ARC の前段の門（AROS env）．PostToolUse の入力を読み，ツールの出力が短いときは何もせず即座に終える．
長いときだけ OneCompression ARC のフック（onecomp-arc-hook）に渡す．どの失敗でも元の出力をそのまま通す（fail-open）．
理由：ARC のフックは 1 回 0.45 s かかり，全てのシェル呼び出しの 99 % を占める短い出力にも同じ時間を足すため（2026-12-14 実測）．
引数はそのまま ARC のフックへ渡す（例：--platform claude）．"""
import os, sys

try:
    THRESHOLD = int(os.environ.get("AROS_ARC_GATE_CHARS", "7000"))
except ValueError:  # 不正な値でも素通しを壊さない（監査 18）
    THRESHOLD = 7000
# 既定  # ARC の既定の置き換え閾値 8000 字より少し下
HOME = os.path.expanduser("~")
_BIN = ("Scripts", "onecomp-arc-hook.exe") if os.name == "nt" else ("bin", "onecomp-arc-hook")
HOOK = os.path.join(HOME, ".onecomp-arc", *_BIN)


def _arc_root():  # 環境変数 > ~/.aros/config.json の arc_root > ~/.aros/arc_archive
    try:
        import json as _j
        r = _j.load(open(os.environ.get("AROS_CONFIG") or os.path.join(HOME, ".aros", "config.json"), encoding="utf-8")).get("arc_root")
    except Exception: r = None
    return r or os.path.join(HOME, ".aros", "arc_archive")


ROOT = os.environ.get("ONECOMP_ARC_HOOK_ROOT") or _arc_root()
KEEP_DAYS = 14


def size(resp):
    if isinstance(resp, str):
        return len(resp)
    if isinstance(resp, dict):
        return sum(size(v) for v in resp.values())
    if isinstance(resp, list):
        return sum(size(v) for v in resp)
    return 0


def prune():
    import time
    stamp = os.path.join(ROOT, ".last_prune")
    try:
        if time.time() - os.path.getmtime(stamp) < 86400:
            return
    except OSError:
        pass
    cut = time.time() - KEEP_DAYS * 86400
    for n in os.listdir(ROOT):  # 本体（.sqlite3）の時刻で判定し，-wal・-shm も一緒に消す．1 件の失敗で止めない（監査 19）
        if not n.endswith(".sqlite3"): continue
        p = os.path.join(ROOT, n)
        try:
            if max(os.path.getmtime(q) for q in (p, p + "-wal", p + "-shm") if os.path.exists(q)) >= cut: continue  # WAL が新しければ残す（Codex 10）
            os.rename(p, p + ".del")  # 使用中なら Windows では改名に失敗して残る．先に本体を外してから付属を消す
            for q in (p + "-wal", p + "-shm", p + ".del"):
                if os.path.exists(q): os.remove(q)
        except OSError:
            pass
    open(stamp, "w").close()


def ctx_hint(raw):  # 文脈の見張り（ctx_guard）を同じプロセスで 15 回に 1 回だけ行う．数えるだけの回は部品を読み込まない（門の速さを保つ）
    try:
        i = raw.find(b'"session_id"')
        if i < 0 or raw.find(b'"transcript_path":""') >= 0: return
        j = raw.find(b'"', raw.find(b':', i) + 1) + 1; sid = "".join(ch for ch in raw[j:raw.find(b'"', j)].decode("ascii", "replace")[:80] if ch.isalnum() or ch == "-")
        sp = os.path.join(HOME, ".aros", "ctx_guard", sid + ".n")
        try:
            with open(sp, "r+") as f: n = int(f.read() or 0) + 1; f.seek(0); f.write(str(n)); f.truncate()
        except Exception:  # 無い・壊れた回数の記録は作り直す（黙って止まらない．監査 0.4.0-4）
            os.makedirs(os.path.dirname(sp), exist_ok=True); open(sp, "w").write("1"); n = 1
        if n % 15 != 1: return
        import json
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import ctx_guard as G
        msg = G.advice(json.loads(raw))
        if msg: G.emit("PostToolUse", msg)
    except Exception:
        pass


def main():
    raw = sys.stdin.buffer.read()
    if len(raw) <= THRESHOLD:  # 入力全体が閾値以下なら出力も閾値以下．json を読み込まずに終える（速さのため）
        ctx_hint(raw)
        return
    import json, subprocess
    try:
        payload = json.loads(raw)
    except ValueError:
        return
    if size(payload.get("tool_response")) <= THRESHOLD:
        return
    os.makedirs(ROOT, exist_ok=True)
    env = dict(os.environ, ONECOMP_ARC_HOOK_ROOT=ROOT)
    r = subprocess.run([HOOK, *sys.argv[1:]], input=raw, capture_output=True, env=env, timeout=50)
    if r.returncode == 0 and r.stdout.strip():
        sys.stdout.buffer.write(r.stdout)
    try:
        prune()
    except OSError:
        pass


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # fail-open：元の出力をそのまま通す
        print(f"arc_gate skipped: {type(e).__name__}: {e}", file=sys.stderr)
    sys.exit(0)
