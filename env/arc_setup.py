"""ARC（富士通 OneCompression の Addressable Recall Compaction）を Claude Code に入れる・外す・確かめる（AROS env）．

使い方（uv などの Python 3.12 で）：
  python -X utf8 arc_setup.py install    # バックアップ → venv と onecomp 1.5.0 → 門を ~/.claude/hooks へ → settings.json に追記
  python -X utf8 arc_setup.py uninstall  # settings.json から AROS の ARC の項目だけを外す（他の設定は触らない）
  python -X utf8 arc_setup.py status     # 入っているかと保存の大きさ

設計（2026-12-14 実測に基づく）：
- 対象は Bash と PowerShell だけ．Read と Grep は limit・head_limit で既に上限があり，意図して読んだ内容を削ると取り戻しの往復が増えるため外す．
- ARC のフックは 1 回 0.45 s かかるので，前段の門 arc_gate.py（自前の処理は 0.01 s 未満．短い出力では os・sys 以外を読み込まない．12/15 実測）が 7,000 字を超えた出力だけを ARC に渡す．
- 保存先は ~/.aros/config.json の arc_root（無ければ ~/.aros/arc_archive）．14 日より古い保存は門が 1 日 1 回消す．
- 取り戻しのコマンド onecomp-arc-recall は読み取り専用で，承認なしで使えるよう permissions.allow に 2 行足す．
"""
import json, os, shutil, subprocess, sys, time

HOME = os.path.expanduser("~")
SETTINGS = os.path.join(HOME, ".claude", "settings.json")
VENV = os.path.join(HOME, ".onecomp-arc")
_B = "Scripts" if os.name == "nt" else "bin"; _X = ".exe" if os.name == "nt" else ""
VPY = os.path.join(VENV, _B, "python" + _X)
RECALL = os.path.join(VENV, _B, "onecomp-arc-recall" + _X).replace("\\", "/")
GATE_SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "arc_gate.py")
GATE = os.path.join(HOME, ".claude", "hooks", "arc_gate.py")


def base_python():  # 門は標準ライブラリだけを使うので，venv の中継（python.exe が本体を子として起動する）を通さず本体を直接使う．負荷時に 2 倍速い（12/14 実測 3.2 s → 1.6 s）
    try:
        home = [l.split("=", 1)[1].strip() for l in open(os.path.join(VENV, "pyvenv.cfg"), encoding="utf-8") if l.startswith("home")][0]
        p = os.path.join(home, "python.exe" if os.name == "nt" else "python3")
        if os.path.isfile(p): return p
    except (OSError, IndexError):
        pass
    return VPY


COMMAND = f'"{base_python()}" -I -S "{GATE}" --platform claude'.replace("\\", "/")
MATCHER = "^(Bash|PowerShell)$"
ALLOW = [f"Bash({RECALL}:*)", f"PowerShell({RECALL}:*)"]
PIN = "onecomp==1.5.0"
def _cfg():
    try: return json.load(open(os.environ.get("AROS_CONFIG") or os.path.join(HOME, ".aros", "config.json"), encoding="utf-8"))
    except Exception: return {}


BACKUP_DIR = _cfg().get("backup_dir") or os.path.join(HOME, ".aros", "backup")
ARC_ROOT = _cfg().get("arc_root") or os.path.join(HOME, ".aros", "arc_archive")


def load():
    with open(SETTINGS, encoding="utf-8") as f:
        return json.load(f)


def save(d, base_mtime=None):
    if base_mtime is not None and os.path.getmtime(SETTINGS) != base_mtime:  # 読んだ後に他が書いた（監査 15）
        raise SystemExit("settings.json が読んだ後に変わった．もう一度実行する")
    tmp = SETTINGS + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
        f.write("\n")
    json.load(open(tmp, encoding="utf-8"))  # 書いたものが読めることを確かめてから置き換える
    os.replace(tmp, SETTINGS)


def ours(h):
    return "arc_gate.py" in h.get("command", "") or "onecomp-arc-hook" in h.get("command", "")


def is_ours(entry):
    return any(ours(h) for h in entry.get("hooks", []))


def strip(d):  # ARC の hook の項目だけを外す．同じエントリの他の hook と，利用者自身の許可は残す（監査 14）
    post = d.get("hooks", {}).get("PostToolUse", [])
    for e in post:
        e["hooks"] = [h for h in e.get("hooks", []) if not ours(h)]
    post[:] = [e for e in post if e.get("hooks")]
    if not post and "PostToolUse" in d.get("hooks", {}):
        del d["hooks"]["PostToolUse"]
    allow = d.get("permissions", {}).get("allow", [])
    allow[:] = [a for a in allow if a not in ALLOW]
    return d


def backup():
    os.makedirs(BACKUP_DIR, exist_ok=True)
    dst = os.path.join(BACKUP_DIR, f"settings_{time.strftime('%Y%m%d_%H%M%S')}.json")
    shutil.copy2(SETTINGS, dst)
    return dst


def install():
    if not os.path.exists(VPY):
        py = sys.executable
        subprocess.run([py, "-m", "venv", VENV], check=True)
    subprocess.run([VPY, "-m", "pip", "install", "-q", "--no-deps", PIN], check=True)
    os.makedirs(os.path.dirname(GATE), exist_ok=True)
    shutil.copy2(GATE_SRC, GATE)
    b = backup(); m0 = os.path.getmtime(SETTINGS)
    d = strip(load())
    d.setdefault("hooks", {}).setdefault("PostToolUse", []).append(
        {"matcher": MATCHER, "hooks": [{"type": "command", "command": COMMAND, "timeout": 60}]})
    allow = d.setdefault("permissions", {}).setdefault("allow", [])
    allow += [a for a in ALLOW if a not in allow]
    save(d, m0)
    print(json.dumps({"installed": True, "backup": b, "command": COMMAND, "matcher": MATCHER}, ensure_ascii=False))
    print("新しいセッションから有効（既存のセッションは /hooks で読み直す）．")


def uninstall():
    b = backup(); m0 = os.path.getmtime(SETTINGS)
    save(strip(load()), m0)
    print(json.dumps({"uninstalled": True, "backup": b}, ensure_ascii=False))


def status():
    d = load()
    on = any(is_ours(e) for e in d.get("hooks", {}).get("PostToolUse", []))
    root = ARC_ROOT
    size = sum(os.path.getsize(os.path.join(root, n)) for n in os.listdir(root)) if os.path.isdir(root) else 0
    print(json.dumps({"installed": on, "venv": os.path.exists(VPY), "gate": os.path.exists(GATE), "archive_bytes": size}, ensure_ascii=False))


if __name__ == "__main__":
    {"install": install, "uninstall": uninstall, "status": status}[sys.argv[1] if len(sys.argv) > 1 else "status"]()
