"""文脈の見張り（Claude Code の PostToolUse hook．標準ライブラリのみ・常駐しない・失敗しても作業を止めない）．
12/14 の性能監査：消費の 98 % が主管の会話で，文脈 30〜97 万トークンのまま数百〜1 万回応答していた（1 応答の重みは文脈に比例）．
記録の末尾だけを読んで直近の文脈の大きさを測り，目安（~/.aros/config.json の rotate_tokens，既定 150,000）を超えたら，
15 回の道具の呼び出しごとに交代の手順を文脈に差し込む．交代は会話が自分で行う（aros.py handoff → aros.py rotate）．"""
import json, os, sys

HOME = os.path.expanduser("~")


def cfg():
    try: return json.load(open(os.environ.get("AROS_CONFIG") or os.path.join(HOME, ".aros", "config.json"), encoding="utf-8"))
    except Exception: return {}


def ctx_of(tp):
    with open(tp, "rb") as f:
        f.seek(max(0, os.path.getsize(tp) - 262144)); lines = f.read().decode("utf-8", "replace").splitlines()
    for line in reversed(lines):
        if '"usage"' not in line: continue
        try: o = json.loads(line)
        except Exception: continue
        u = (o.get("message") or {}).get("usage") if o.get("type") == "assistant" and not o.get("isSidechain") else None
        if u: return (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
    return None


def theme_of(d):
    d = os.path.abspath(d or ".")
    while True:
        if os.path.isfile(os.path.join(d, ".aros", "project.json")): return d
        n = os.path.dirname(d)
        if n == d: return None
        d = n


def advice(j):
    """交代が要るなら指示の文を返す（要らなければ None）．決定論的．"""
    tp = j.get("transcript_path")
    if not tp or not os.path.exists(tp) or "/subagents/" in tp.replace("\\", "/"): return None
    C = cfg(); lim = int(os.environ.get("AROS_ROTATE_TOKENS") or C.get("rotate_tokens") or 150000)
    ctx = ctx_of(tp)
    if not ctx or ctx < lim: return None
    home = (C.get("home") or "").replace("\\", "/"); th = theme_of(j.get("cwd"))
    how = (f"`python -X utf8 \"{th}/.aros/aros.py\" handoff \"<済み>\" \"<未解決>\" \"<次の一手>\"` の後 `python -X utf8 \"{th}/.aros/aros.py\" rotate`" if th else
           f"引継ぎ（済み・未解決・次の一手・関係ファイル）をファイルに書き，`python -X utf8 \"{home}/aros.py\" rotate-file \"<そのファイル>\"`")
    return (f"[AROS 交代] この会話の文脈は {ctx:,} トークンで目安 {lim:,} を超えた（1 応答の消費は文脈の大きさに比例する）．"
            f"ユーザーに頼まず，今の小さな区切りで自分で交代する：{how}．新しい会話が続きを担い，この会話では以後作業しない（keep-running の印があれば外す）．")


def due(sid, every=15):  # 道具の呼び出し every 回に 1 回だけ測る（毎回の読み込みを省く）
    sd = os.path.join(HOME, ".aros", "ctx_guard"); os.makedirs(sd, exist_ok=True); sp = os.path.join(sd, "".join(ch for ch in (sid or "x") if ch.isalnum() or ch == "-")[:80] + ".n")
    try: n = int(open(sp).read() or 0) + 1
    except Exception: n = 1
    open(sp, "w").write(str(n)); return n % every == 1


def emit(event, msg):  # 呼び出し元の標準出力の文字コードに依らず UTF-8 で書く（Claude Code は UTF-8 で読む）
    sys.stdout.flush(); sys.stdout.buffer.write((json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": msg}}, ensure_ascii=False) + "\n").encode("utf-8")); sys.stdout.buffer.flush()


def main():
    j = json.loads(sys.stdin.read() or "{}"); ev = j.get("hook_event_name") or "PostToolUse"
    if ev == "PostToolUse" and not due(j.get("session_id")): return
    m = advice(j)
    if m: emit(ev, m)


if __name__ == "__main__":
    try: main()
    except Exception: pass
