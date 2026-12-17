"""Codex（ChatGPT の契約で動く CLI）による独立査読．ブラウザを使わない（12/14：ブラウザの接続口からユーザーの全タブが見える問題の根本対策）．
使い方：python -X utf8 review_codex.py <ZIP またはフォルダ> --out <査読.md> [--focus "<査読の観点>"] [--model <名>]
- ZIP は新しい空のフォルダに展開し，Codex は読み取り専用（-s read-only）・記録を残さない（--ephemeral）で走らせる．
- 追加の課金は無い（Codex の利用枠を使う）．Codex が無い・未ログインなら終了コード 4．
- 査読の結果は全件を採用・部分採用・不採用に分けて根拠を記録する（無条件に採用しない）．
終了コード：0 完了，4 実行できない，5 結果が空・形式違反．"""
import argparse, os, shutil, subprocess, sys, tempfile, time, zipfile

PROMPT = """あなたは経緯を知らない独立の査読者である．作業フォルダの全てのファイルを，省略せず1文字ずつ全て読んでから査読せよ．
観点：{focus}
必ず次を確かめる：目的と要求に対する達成度，設計の破綻条件・反例，コードの不具合（境界・例外・競合・文字コード・OS 差），試験が主張を本当に確かめているか，文書とコードの不一致，安全性（秘密の漏洩・破壊的操作），再現性．
出力は日本語．先頭行を必ず `REVIEW-RESULT` とし，次に「読んだファイルの一覧（全件）」，続いて指摘を重大度（致命・重大・中・軽微）の順に，各件「ファイル:行」「事実」「なぜ問題か」「直し方」で書く．推測は推測と明記する．機能の不足を指摘するときは，それで実際に壊れる筋書き（入力と誤った出力）を必ず添える．最後に総評を3行以内，最終行を `REVIEW-END` とする．{drop}"""


def drop_note():
    """過去の採用率が 0 の型（env/review_types.py の集計）を出さないよう依頼に足す（票 11）．"""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); from review_types import latest_drop
        d = latest_drop()
    except ImportError: d = []  # 公開版に集計の道具が無い時だけ空（他の例外は隠さない．監査 V21-5）
    return ("\n次の型の指摘は過去に採用が 0 件なので出さない：" + "，".join(d) + "．") if d else ""


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("src"); ap.add_argument("--out", required=True)
    ap.add_argument("--focus", default="研究・開発の基盤としての目的の達成度と正しさ"); ap.add_argument("--model")
    a = ap.parse_args()
    exe = shutil.which("codex")
    if not exe: print("Codex が無い（npm i -g @openai/codex の後 codex login）"); return 4
    st = subprocess.run([exe, "login", "status"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if st.returncode != 0: print("Codex が未ログイン（codex login）"); return 4
    work = tempfile.mkdtemp(prefix="review_codex_")
    if os.path.isdir(a.src): shutil.copytree(a.src, os.path.join(work, "src"), symlinks=True, ignore=shutil.ignore_patterns(".git"))
    else:
        with zipfile.ZipFile(a.src) as z:
            for m in z.namelist():  # 外へ出るパスを拒否
                if os.path.isabs(m) or ".." in m.replace("\\", "/").split("/"): print("ZIP に不正なパス：", m); return 4
            z.extractall(os.path.join(work, "src"))
    out = os.path.abspath(a.out); os.makedirs(os.path.dirname(out), exist_ok=True)
    if os.path.exists(out): os.replace(out, out + ".prev")  # 前回の結果は残し，今回の成功と取り違えない（査読 X13）
    cmd = [exe, "exec", "-s", "read-only", "--skip-git-repo-check", "--ephemeral", "-C", os.path.join(work, "src"), "-o", out]
    if a.model: cmd += ["-m", a.model]
    t = time.time()
    try: r = subprocess.run(cmd + ["-"], input=PROMPT.format(focus=a.focus, drop=drop_note()), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=float(os.environ.get("AROS_REVIEW_TIMEOUT", "3600")))
    except subprocess.TimeoutExpired:  # 時間の上限（査読 X11）
        shutil.rmtree(work, ignore_errors=True); print("Codex 査読：時間切れ（AROS_REVIEW_TIMEOUT 秒）"); return 6
    shutil.rmtree(work, ignore_errors=True)
    body = open(out, encoding="utf-8").read() if os.path.exists(out) else ""
    print(f"Codex 査読：終了コード {r.returncode}，{time.time() - t:.0f} s，{len(body)} 字 → {out}")
    if r.returncode != 0: print((r.stderr or "")[-800:]); return 4
    return 0 if body.lstrip().startswith("REVIEW-RESULT") and "REVIEW-END" in body[-400:] else 5  # 先頭と末尾の印で途中切れを検出（査読 X12）


if __name__ == "__main__":
    sys.exit(main())
