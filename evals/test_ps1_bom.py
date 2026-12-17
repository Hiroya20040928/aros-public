"""Windows PowerShell 5.1 は BOM の無い .ps1 を CP932 として読み，日本語を含むと構文エラーで黙って止まる
（12/17：票 21 の elevate_watch.ps1 が管理者で起動しても何もせず終わった）．
AROS の道具の .ps1 で非 ASCII を含むものは全て UTF-8 の BOM つきであることを確かめる．"""
import json, os, sys
def _extra():  # 本体の外の置き場所（共有の場所とその隣の rules）は設定から取る（公開版に個人のパスを載せない）
    try:
        c = json.load(open(os.environ.get("AROS_CONFIG") or os.path.join(os.path.expanduser("~"), ".aros", "config.json"), encoding="utf-8"))
        s = os.environ.get("AROS_SHARED") or (c.get("shared") if isinstance(c, dict) else None)
    except Exception: s = os.environ.get("AROS_SHARED")
    if not s: return []
    s = s.rstrip("/\\")
    return [s, os.path.join(os.path.dirname(s), "rules")]


ROOTS = [os.path.dirname(os.path.dirname(os.path.abspath(__file__)))] + [r for r in _extra() if os.path.isdir(r)]
bad, n = [], 0
for r in ROOTS:
    if not os.path.isdir(r): continue
    for d, ds, fs in os.walk(r):
        ds[:] = [x for x in ds if x not in (".git", "archive", "archives_index", "backups", "node_modules")]
        for f in fs:
            if not f.lower().endswith(".ps1"): continue
            p = os.path.join(d, f); b = open(p, "rb").read(); n += 1
            if any(c >= 0x80 for c in b) and not b.startswith(b"\xef\xbb\xbf"): bad.append(p)
if _extra() and not any(os.path.isdir(r) for r in _extra()): print("警告：設定の共有の場所が無く，本体の外の .ps1 を走査していない")  # 監査 88b3cfe-3
print(f"{'合格' if not bad else '不合格'} 非 ASCII を含む .ps1 は BOM つき（{n} 件を走査）")
for p in bad: print("  BOM なし：", p)
sys.exit(1 if bad else 0)
