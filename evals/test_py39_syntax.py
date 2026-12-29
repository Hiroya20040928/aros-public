"""公開版の条件（Python 3.9 以上）：3.12 以降でしか通らない書き方を，配るコードから見つける（2026-12-29．f 文字列の中の同じ引用符で，3.9〜3.11 では全体が起動しなくなる誤り）"""
import ast, glob, io, os, sys, tokenize
R = os.environ.get("AROS_TEST_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def bad(src):
    """3.9 で構文の誤りになる行と理由．3.12 未満では，その Python 自身の構文の検査だけを行う"""
    try: ast.parse(src, feature_version=(3, 9))
    except SyntaxError as e: return [(e.lineno, str(e.msg))]
    if sys.version_info < (3, 12): return []
    out = []; L = src.split("\n"); end = 0; st = []  # st：開いている f 文字列の区切り（引用符）
    for t in tokenize.generate_tokens(io.StringIO(src).readline):
        n = tokenize.tok_name[t.type]
        if n in ("FSTRING_END", "TSTRING_END"): st.pop(); continue
        up = st[:-1] if n in ("FSTRING_MIDDLE", "TSTRING_MIDDLE") else st  # 自分の地の文は，外側の式の中にある時だけ調べる
        if up:
            if any(q in t.string for q in up): out.append((t.start[0], "f 文字列の式の中に，外側と同じ引用符がある"))
            elif "\\" in t.string: out.append((t.start[0], "f 文字列の式の中に \\ がある"))
            elif "\n" in t.string.strip("\n") and any(len(q) == 1 for q in up): out.append((t.start[0], "1 行の f 文字列の式の中に，改行を含む文字列がある"))
            elif 0 < end < t.start[0] and L[end - 1].rstrip("\r").endswith("\\"): out.append((t.start[0], "f 文字列の式の中に \\ による行の継続がある"))
            elif n == "COMMENT": out.append((t.start[0], "f 文字列の式の中に注釈がある"))
            elif n in ("NL", "NEWLINE") and any(len(q) == 1 for q in up): out.append((t.start[0], "1 行の f 文字列の式の中に改行がある"))
        end = t.end[0]
        if n in ("FSTRING_START", "TSTRING_START"): st.append(t.string.lstrip("rRbBfFtTuU"))
    return out


if __name__ == "__main__":
    ng = 0; q = '"'
    for name, src, want in (("同じ引用符", f"x = f{q}{{{q}a{q}}}{q}\n", True), ("入れ子の f 文字列", f"x = f{q}{{f{q}a{q}}}{q}\n", True), ("式の中の \\", "x = f'{\"\\n\"}'\n", True), ("式の中の改行", "x = f'{\n1}'\n", True), ("行の継続", 'x = f"""{1 + \\\n2}"""\n', True), ("改行を含む三重引用符", "x = f'{" + q * 3 + "a\nb" + q * 3 + "}'\n", True), ("match 文", "match 1:\n    case 1: pass\n", True),
                            ("違う引用符", "x = f\"{'a' if 1 else f'b{1}'}\\n\"\n", False), ("三重引用符の中", 'x = f"""{"a"}\n"""\n', False), ("書式の指定", "x = f'{1:>{2}} {{}}'\n", False), ("地の文の行の継続", "x = f'{1}a\\\nb{2}'\n", False), ("三重引用符の式の改行", 'x = f"""{1 +\n2}"""\n', False)):
        if sys.version_info < (3, 12) and want: continue
        ok = bool(bad(src)) == want; ng += not ok; print("合格" if ok else "不合格", "検査の自己試験：" + name)
    fs = [os.path.join(R, "aros.py")] + sorted(f for p in ("env/*.py", "evals/*.py", "templates/**/*.py", "library/**/*.py") for f in glob.glob(os.path.join(R, p), recursive=True))
    for f in fs:
        for ln, why in bad(open(f, encoding="utf-8-sig").read()): ng += 1; print(f"不合格 {os.path.relpath(f, R)}:{ln} {why}")
    print(f"調べたファイル {len(fs)} 本，不合格 {ng}"); sys.exit(1 if ng or len(fs) < 2 else 0)
