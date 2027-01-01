"""票 20 の回帰試験：旧方式と AROS の実測の比較（env/perf_compare.py）と GitHub への逐次 push．
(a) 人の発言を数え，交代票・監視の自動送信は「自動の送信」に分ける．(b) 同じ応答の分割行は 1 応答とし最後の値の重みを採る．
(c) 日本時間の日付で期間（旧方式 ～12/13，移行 12/14～15，AROS 12/16～）に振り分ける．(d) Sonnet は 0.6 倍．
(e) 内部エージェントの応答は主管と分け，重みは期間の合計に入る．(f) 書き込み（Write・Edit）を数える．
(g) 2 回目は（大きさ，時刻）が同じ記録を読み直さず同じ結果を返す．(h) release-check の合格で env/publish.py --push を呼ぶ（逐次 push）．"""
import importlib.util, json, os, re, subprocess, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sp = importlib.util.spec_from_file_location("pc", os.environ.get("AROS_TEST_PC") or os.path.join(ROOT, "env", "perf_compare.py")); P = importlib.util.module_from_spec(sp); sp.loader.exec_module(P)
ok = True


def chk(name, cond):
    global ok
    print(("合格 " if cond else "不合格 ") + name); ok = ok and bool(cond)


def user(t, text): return {"type": "user", "timestamp": t, "message": {"role": "user", "content": text}}
def asst(t, mid, model, out, tools=()):
    return {"type": "assistant", "timestamp": t, "message": {"id": mid, "model": model, "content": [{"type": "tool_use", "name": n, "input": {}} for n in tools],
                                                             "usage": {"input_tokens": 10, "output_tokens": out, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}}}


with tempfile.TemporaryDirectory() as d:
    proj = os.path.join(d, "proj"); os.makedirs(os.path.join(proj, "s1", "subagents"))
    rows = [user("2026-12-10T01:00:00Z", "これを直して"), asst("2026-12-10T01:00:05Z", "m1", "claude-opus-5-5", 100, ["Edit"]),
            asst("2026-12-10T01:00:06Z", "m1", "claude-opus-5-5", 200, ["Read"]),  # 同じ応答の分割行
            user("2026-12-13T15:30:00Z", "日本時間では 12/14"),  # UTC 12/13 → 日本時間 12/14 00:30＝移行
            user("2026-12-16T02:00:00Z", "AROS テーマ「x」の続き．交代票 R1"), user("2026-12-16T02:01:00Z", "続きをお願いします．（利用制限の解除を常駐の監視が検知して自動で送った．）"),
            user("2026-12-16T02:02:00Z", "進めて"), asst("2026-12-16T02:02:05Z", "m2", "claude-sonnet-5-5", 100, ["Write", "Bash", "Bash"])]
    with open(os.path.join(proj, "s1.jsonl"), "w", encoding="utf-8") as f: f.write("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n")
    with open(os.path.join(proj, "s1", "subagents", "a1.jsonl"), "w", encoding="utf-8") as f:
        f.write(json.dumps(asst("2026-12-16T03:00:00Z", "m3", "claude-opus-5-5", 1000, ["Edit"])) + "\n")
    cache = os.path.join(d, "c.json")
    files = P.scan([d], cache); res = P.compare(files, {"2026-12-17": 2})
    old, mid, new = (res[n] for n, _, _ in P.PERIODS)
    chk("(a) 人の発言と自動の送信を分ける", old["人の介入"] == 1 and mid["人の介入"] == 1 and new["人の介入"] == 1 and new["自動の送信"] == 2)
    chk("(b) 同じ応答は 1 回・最後の値", old["応答（主管）"] == 1 and abs(old["重み付きトークン（百万）"] * 1e6 - (10 + 5 * 200)) < 1e4 and old["道具の呼び出し"] == 2)
    chk("(c) 日本時間で期間に振り分ける", mid["稼働日"] == 1 and old["稼働日"] == 1 and new["commit"] == 2)
    w_new = 0.6 * (10 + 500) + (10 + 5000)
    chk("(d)(e) Sonnet 0.6 倍・内部エージェントを分けて合計に入れる", new["応答（主管）"] == 1 and new["応答（内部エージェント）"] == 1 and abs(new["重み付きトークン（百万）"] * 1e6 - w_new) < 1e4)
    chk("(f) 書き込みを数える", old["ファイルの書き込み"] == 1 and new["ファイルの書き込み"] == 2 and new["道具の呼び出し"] == 4)
    calls = []; real = P.scan_file; P.scan_file = lambda p: calls.append(p) or real(p)
    res2 = P.compare(P.scan([d], cache), {"2026-12-17": 2}); P.scan_file = real
    chk("(g) 変わらない記録は読み直さない", not calls and res2 == res)
    real_auto = P.AUTO; P.AUTO = P.re.compile(real_auto.pattern + "|進めて"); P.scan_file = lambda p: calls.append(p) or real(p)
    res3 = P.compare(P.scan([d], cache), {"2026-12-17": 2}); P.scan_file = real; P.AUTO = real_auto
    chk("(g3) 人と機械の判定の規則を変えたらキャッシュを使わず読み直す（t27c の自分の発見）", calls and res3[P.PERIODS[2][0]]["人の介入"] == 0)
    txt = P.render(res); chk("(g2) 報告の表を作る", "| 人の介入 |" in txt and "旧方式" in txt)
with tempfile.TemporaryDirectory() as d:  # (i)(j) 監査 V-21-1・V-21-3
    u1 = dict(user("2026-12-16T05:00:00Z", "常駐の監視が止まっている．交代票も見て"), uuid="U1")
    a1 = asst("2026-12-16T05:00:05Z", "m9", "claude-opus-5-5", 100, ["Edit"])
    for fn in ("x.jsonl", "x_fork.jsonl"):  # 会話の複製で同じ履歴が 2 つの記録に写った
        with open(os.path.join(d, fn), "w", encoding="utf-8") as f: f.write(json.dumps(u1, ensure_ascii=False) + "\n" + json.dumps(a1) + "\n")
    r = P.compare(P.scan([d], None), {})[P.PERIODS[2][0]]
    chk("(i) 記録をまたぐ同じ発言・応答は 1 回だけ数える", r["人の介入"] == 1 and r["応答（主管）"] == 1 and r["道具の呼び出し"] == 1 and r["ファイルの書き込み"] == 1)
    chk("(j) 本文に監視・交代の語を含む人の発言は人の介入に数える", r["人の介入"] == 1 and r["自動の送信"] == 0)
with tempfile.TemporaryDirectory() as d:  # (k) 重みを丸めずに比べる（(b)(d) の許容差 1 万は値より大きく，重みの誤りを見つけない）
    def one(usage, model="claude-opus-5-5"):
        r = asst("2026-12-16T06:00:00Z", "k", model, 0); r["message"]["usage"] = usage; fp = os.path.join(d, "k.jsonl")
        with open(fp, "w", encoding="utf-8") as f: f.write(json.dumps(r) + "\n")
        return P.scan_file(fp)["a:k"][6]
    base = {"input_tokens": 10, "output_tokens": 100, "cache_read_input_tokens": 1000, "cache_creation_input_tokens": 400}
    chk("(k1) 内訳の無い書き込みは 5 分（1.25）", abs(one(base) - (10 + 500 + 50 + 500)) < 1e-6)
    mix = dict(base, cache_creation={"ephemeral_1h_input_tokens": 300, "ephemeral_5m_input_tokens": 100})
    chk("(k2) 1 時間の書き込みは 2.0，5 分は 1.25", abs(one(mix) - (10 + 500 + 50 + 600 + 125)) < 1e-6)
    chk("(k3) モデルの倍率は全体に掛かる", abs(one(mix, "claude-sonnet-5-5") - 0.6 * 1285) < 1e-6)
    RATE = {"claude-opus-5-6": 0.05, "claude-opus-5-5": 0.05, "claude-sonnet-5-6": 0.05, "claude-sonnet-5-5-20260901": 0.05, "claude-fable-5-2": 0.025, "claude-fable-5-1": 0.025, "claude-mythos-5-2": 0.025,
            "claude-fable-5": 0.1, "claude-opus-5": 0.1, "claude-opus-5-20260101": 0.1, "claude-sonnet-5": 0.1, "claude-opus-4-8": 0.1, "claude-haiku-5-5": 0.1, "claude-haiku-4-5": 0.1, "claude-opus-5-50": 0.1, None: 0.1}
    chk("(k4) キャッシュの読みの重みは公式の料金表のモデル別の倍率（日付つきの名前，5-50 のような別の版を取り違えない）", all(P.read_w(m) == w for m, w in RATE.items()))
    chk("(k5) 費用の計算がその重みを使う（読み 1000 の差が 100 と 50 と 25）", [round(one(base, m) - 1010, 6) for m in ("claude-opus-4-8", "claude-opus-5-6", "claude-fable-5-2")] == [100, 50, 25])
src = open(os.path.join(ROOT, "aros.py"), encoding="utf-8").read()
ide = "<ide_opened_file>The user opened the file e:\\x\\a.py in the IDE.\nThis may or may not be related.</ide_opened_file>"
mach = [ide + "AROS テーマ「x」（E:\\y）の続き．", ide + "\n" + ide + " 前の会話（1234abcd）は Claude Code のアカウントの切り替えで続けられなくなった",  # 擬似パス
        "前の会話（1234abce）は利用制限で止まり，解除の後に", "前の会話は文脈が大きくなったため交代した．引継ぎ E:\\a を読み", "（交代票 Rabcdef12）`python -X utf8 .aros/aros.py takeover Rabcdef12`", "（交代票 Aabcdef12）`python -X utf8 \"E:/x y/aros.py\" takeover Aabcdef12` の後に引継ぎ",  # 擬似パス
        "続きをお願いします。（利用制限が解けたので自動で再開した．keep-running の", "続きをお願いします．（利用制限の解除を常駐の監視が検知して", "続きをお願いします．（常駐の監視の自動送信：このテーマには作業票が残っているのに，会話が 25 分動いていない．次の作業票から確認を挟まず再開する．O1a2b3c4d）"]
human = ["（交代票 Rabcdef12）は何のこと？", "（交代票 Rabcdef12）`python -X utf8 .aros/aros.py takeover` が毎回失敗する．原因を調べて", ide + "この図を直して", "続きをお願いします。", "前の会話（abc）は良かった", "AROS にその指摘を送り付けて", ide + "前の会話は文脈が大きくなったため交代した，と書いてあるが本当か？ 前の会話（1234abcd）は Claude Code のアカウントの切り替え"]
chk("(l) 機械の固定の書き出しは IDE の文脈の塊の後でも機械と数え，人の発言（同じ語を本文に含むものを含む）は人と数える（AT18 の再調査 12/21）",
    all(P.AUTO.search(t) for t in mach) and not any(P.AUTO.search(t) for t in human) and not P.AUTO.search("見て " + mach[3]))
h2 = ["AROS テーマ「x」の目安を見直して", "続きをお願いします．（利用制限という語の定義も説明して）", "前の会話（1234abcd）は Claude Code のアカウントの切り替え，と書いてあるが本当か？",
      ide + "これは引用です．" + ide + "AROS テーマ「x」（E:\\y）の続き．", "<ide_opened_file>a<ide_selection>AROS テーマ「x」（E:\\y）の続き．</ide_selection></ide_opened_file>人の本文"]  # 擬似パス
chk("(l2) 機械の書き出しを引用・言い換えた人の発言と，IDE の塊の後の人の本文を飛び越えた先の機械文は人と数える（監査 t27e の重大 3・中 1）", not any(P.AUTO.search(t) for t in h2))
import tempfile
td = tempfile.mkdtemp(); cwd0 = os.getcwd(); os.chdir(td)
try:
    open("c.json", "w").write("[]"); P.scan([], "c.json"); ok7 = isinstance(json.load(open("c.json", encoding="utf-8")), dict) and not [f for f in os.listdir(".") if f.endswith(".tmp")]
except Exception as e: ok7 = False
finally: os.chdir(cwd0)
ORPH = "続きをお願いします．（常駐の監視の自動送信：このテーマには作業票が残っているのに，会話が 30 分動いていない．交代したと判断して止まった場合も，交代先の記録がこのフォルダに無ければ交代は未成立：keep-running の印を置き直し，次の作業票から確認を挟まず再開する．Oabcdef12）"
chk("(l3) 孤立再開の書き出しを引用した人の質問は人と数え，末尾の送信タグまで揃う機械文だけを機械と数える（再監査 R08）",
    not P.AUTO.search("続きをお願いします．（常駐の監視の自動送信：という書き出しの意味を説明してください）") and P.AUTO.search("<ide_selection>x</ide_selection>" + ORPH))
ORPH2 = "前の会話（1234abcd）は作業票が残っているのに止まっていた（交代したと判断して止まった場合も，交代先の記録がこのフォルダに無ければ交代は未成立）ため，新しい会話で引き継ぐ．keep-running の印を置き直す．最初に `python -X utf8 \"E:/x/.aros/aros.py\" takeover Aabcdef12` を実行して受領する．現在の状況と前回の引継ぎは，このフォルダの CLAUDE.md が開始時に読み込む management/NOW.md にある（読み直さない）．前の会話の記録 C:/a/b.jsonl の末尾（最後のユーザーの発言と，最後に行っていた作業・未完了の作業）を読んで状況を復元し，確認を挟まず続きに着手する．最後のユーザーの発言が届かずに終わっていれば，その発言への対応から始める．（交代票 Aabcdef12）"  # 擬似パス
ORPH_Q = "続きをお願いします．（常駐の監視の自動送信：という書き出しと末尾タグの意味を説明してください．例：Oabcdef12）"
chk("(l4) 書き出しと末尾のタグを引用した人の質問は人と数え，引継ぎの新しい書き出し（孤立・利用制限の解除）は機械と数える（再監査 R2-07）",
    not P.AUTO.search(ORPH_Q) and P.AUTO.search(ORPH) and P.AUTO.search(ORPH2)
    and P.AUTO.search("前の会話（1234abcd）は利用制限で止まったため，解除の後に新しい会話で引き継ぐ．最初に"))
ORPH2_Q = "前の会話（1234abcd）は作業票が残っているのに止まっていた（という判断の根拠を説明してください）"
chk("(l5) 孤立の現行の引継ぎ文は全体（交代票の一致まで）で照合し，書き出しを引用した人の質問・票の食い違う文は人と数える（監査 codex_t29re3-中2）",
    not P.AUTO.search(ORPH2_Q) and P.AUTO.search(ORPH2) and not P.AUTO.search(ORPH2.replace("（交代票 Aabcdef12）", "（交代票 A00000000）")))
chk("(m) 相対のファイル名のキャッシュと型の壊れたキャッシュでも止まらず，一時ファイルを残さない（監査 t27e の中 5・中 7）", ok7)
chk("(h) release-check の合格で publish.py --push を呼ぶ", re.search(r"publish\.py.{0,200}--push", src, re.S) is not None and "AROS_NO_PUSH" in src)
def _tu(t, mid, out, blocks, uuid):  # 道具のブロックに ID を持つ応答の 1 行
    return {"type": "assistant", "timestamp": t, "uuid": uuid, "message": {"id": mid, "model": "claude-opus-5-5", "content": [{"type": "tool_use", "id": b, "name": n, "input": {}} for b, n in blocks],
            "usage": {"input_tokens": 10, "output_tokens": out, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}}}


with tempfile.TemporaryDirectory() as d:  # (n) 同じ応答の部分記録と完全記録：読む順で集計値を変えない（票 28．監査 t27e の中 6）
    part = [_tu("2026-12-20T01:00:05Z", "mx", 100, [("tb1", "Edit")], "u1")]
    full = part + [_tu("2026-12-20T01:00:06Z", "mx", 300, [("tb2", "Write")], "u2")]
    def wr(fp, rows):
        with open(fp, "w", encoding="utf-8") as fh: fh.write("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n")
    wr(os.path.join(d, "a.jsonl"), part); wr(os.path.join(d, "b.jsonl"), full)
    evp, evf = P.scan_file(os.path.join(d, "a.jsonl")), P.scan_file(os.path.join(d, "b.jsonl"))
    r1 = P.compare([(False, evp), (False, evf)], {}); r2 = P.compare([(False, evf), (False, evp)], {})
    n = next(k for k, v in r1.items() if v["応答（主管）"])
    chk("(n) 部分記録と完全記録の読む順で道具・書き込み・重みが同じで，道具は ID の和集合（2 件）", r1 == r2 and r1[n]["道具の呼び出し"] == 2 and r1[n]["ファイルの書き込み"] == 2 and r1[n]["応答（主管）"] == 1)
    r3 = P.compare([(True, evp), (False, evf)], {}); r4 = P.compare([(False, evf), (True, evp)], {})
    chk("(n2) 内部エージェントの記録と主管の記録に同じ応答があれば，順に依らず主管として数える", r3 == r4 and r3[n]["応答（主管）"] == 1 and r3[n]["応答（内部エージェント）"] == 0)

with tempfile.TemporaryDirectory() as d8:
    row = {"type": "assistant", "timestamp": "2026-12-17T03:00:00Z", "uuid": "u1", "message": {"id": "m1", "model": "claude-opus-5-5", "content": [{"type": "tool_use", "name": "Edit", "input": {}}],
           "usage": {"input_tokens": 1, "output_tokens": 1, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}}}
    f8 = os.path.join(d8, "x.jsonl"); open(f8, "w", encoding="utf-8").write((json.dumps(row) + "\n") * 2)
    e8 = P.scan_file(f8)["a:m1"]
    chk("(o) ID の無い道具のブロックを持つ同じ行を 2 回読んでも道具・書き込みは 1 件（再監査 R2-08）", e8[3] == 1 and e8[4] == 1 and e8[5] == 1)

# (p)〜(s) 票 49：シェル経由の書き込みと，キャッシュの読みを一律 0.1 倍にした重みを別の行で出す（従来の行は変えない）
SH_YES = ["cat > a.py <<'EOF'\nx\nEOF", "cat <<EOF >> a.txt\nx\nEOF", "echo 'a | b' > f.txt", "python - <<'EOF'\nopen('a','w').write('x')\nEOF", "python -c \"from pathlib import Path; Path('a').write_text('x')\"",
          "sed -i 's/a/b/' f", "sed -n -i.bak 's/a/b/' f", "sed -E -i 's/a/b/' f", "@'\nx\n'@ | Set-Content -Path a.txt", "Set-Content a.txt 'x'", "$x | Out-File a.txt", "[IO.File]::WriteAllText('a','x')",
          "python - <<'EOF'\nimport json\njson.dump(d, open('a','w'))\nEOF", "git apply a.patch", "perl -pi -e 's/a/b/' f", "node -e \"fs.writeFileSync('a','x')\"", "cd x && printf '%s' y > z",
          "[IO.File]::AppendAllText('a','x')", "Add-Content a.txt 'x'", "python -c \"open('a','wb').write_bytes(b'')\"", "f.writelines(L)", "node -e \"fs.writeFile('a','x',f)\"",
          "cat <<'EOF' | tee a.py\nx\nEOF", "echo x | tee -a a.txt", "sed -e 's/a/b/' -i f", "perl -0777 -i -pe 's/a/b/' f", "@'\nx\n'@ > a.py",
          "echo x > E:/r/keep_running/abc; echo y > a.txt", "echo x > hooks/keep-running.js",  # 擬似パス
          "Set-Content result.txt 'keep_running'", "echo x > report_keep_running.md", "Set-Content -Encoding utf8 a.txt 'E:/r/keep_running/a'", "python -c \"open('a','w').close()\"", "python -c \"f=open(os.path.join(d,'a'), mode='wb'); print('x',file=f)\"",  # 擬似パス
          "python -c \"import json,sys; json.dump({},open('a','w')); print(sys.stdout)\"", "grep -n x a.txt; python -c \"p.write_text('x')\"",
          "grep -n x a.txt | python -c \"open('o','w').write('x')\"", "K=E:/r/keep_running; K=out.txt; echo x > \"$K\"", "echo a > E:/r/keep_running/a; sed -i 's/a/b/' src.py", "A=out.txt K=E:/r/keep_running/a; echo x > $A",  # 擬似パス
          "Set-Content -AsByteStream out.txt 'E:/r/keep_running/a'", "gci E:/r/keep_running; Select-String 'x' a.txt | % { $sw.Write($_) }",  # 擬似パス
          "grep x a.txt | Set-Content out.txt", "cat a.txt 2>/dev/null > b.txt", "echo x 2>/dev/null >> f", "tee a.py <<'EOF'\nx\nEOF", "sed 's/a/b/' -i f", "p='out.txt'\nq='E:/r/keep_running/a'\nopen(p,'w').write('x')"]  # 擬似パス
SH_NO = ["ls -la 2>/dev/null", "cat a.txt 2>&1 | head", "cat a > /dev/null", "echo 'a -> b'", "echo x >&2", "python x.py > log.txt 2>&1", "python - <<'EOF'\nprint(1)\nEOF", "grep -n 'Set-Content' a.ps1", "sed -n '1,5p' a.py",
         "python -c \"import sys; sys.stdout.write('x')\"", "sys.stdout.buffer.write(b'x')", "git diff --stat", "Get-Content a.txt | Out-Null", "python -c \"print(json.dumps(d))\"", "cat a.txt > $null", "echo \"a > b\"", "sed 's/-i/x/' f", "", None,
         "echo x > nul", "python -c \"import sys; sys.stderr.write('x')\"", "echo $((a >= 1))", "git apply -R --check p", "git apply --stat p", "echo x | tee /dev/null",
         "echo '票' > E:/r/keep_running/abc", "K=E:/r/keep_running\necho '票' > \"$K/abc\"", "$S = 'E:/r/keep_running'; Set-Content \"$S/abc\" '票'", "Set-Content -Path E:\\r\\keep_running\\abc '票'",  # 擬似パス
         "printf '票' > \"E:/r/keep_running/a\"; grep -q a .claude/keep-running || echo a >> .claude/keep-running",  # 擬似パス
         "echo x > E:/r/KEEP_RUNNING/a", "python -c \"from pathlib import Path; Path('E:/r/keep_running/a').write_text('x')\"", "python -c \"open('E:/r/keep_running/a','w').write('x')\"", "[IO.File]::WriteAllText('E:/r/keep_running/a','x')",  # 擬似パス
         "Set-Content -Value 'x' -LiteralPath E:/r/keep_running/a", "grep -F '.write(' a.py", "cat a | grep \"open('a','w')\"", "git apply --numstat p.patch", "echo x > \"/dev/null\"", "python -c \"open('a','r').read(); open('b')\"",  # 擬似パス
         "sed -i '/owner: a; b/d' \"E:/r/.claude/keep-running\"", "K=E:/r/.claude/keep-running; sed -i.bak 's|a|b|' \"$K\"; ls", "d=E:/r/keep_running; f=$d/abc; [ -e $f ] || echo x > $f; cat $f", "K=\"$D\"/.claude/keep-running; echo x >> \"${K}\"",  # 擬似パス
         "grep -n \"a\\|\\.write(\\|json.dump(\" a.py | cut -c1-9", "sed -e 's/a/b/' -i E:/r/keep_running/a",  # 擬似パス
         "echo x > \"$CLAUDE_PROJECT_DIR\"/.claude/keep-running", "echo x >> \"$D\"/keep_running/abc", "python - <<'EOF'\np='E:/r/keep_running/a'\nopen(p,'w').write('x')\nEOF",  # 擬似パス
         "python -c \"json.dump(d, open('E:/r/keep_running/a','w'))\"", "Add-Content E:/r/keep_running/a 'x'", "'x' | Out-File -FilePath E:/r/keep_running/a", "grep -n \"sed -i\" aros.py", "rg \"git apply\" docs/", "grep -E \"Out-File|Set-Content\" a.ps1",  # 擬似パス
         "grep -rn 'apply_patch' .", "grep -n 'WriteAllText(' a.ps1", "grep -n \"echo .* > \" a.sh", "timeout 30 grep -rn \".write(\" .", "find . -name '*.py' | xargs grep -n '.write('", "sed 's/a/b/' f; ls -i f"]
sw = getattr(P, "shell_write", None)
bad = ["（関数が無い）"] if sw is None else [c for c in SH_YES if not sw(c)] + [c for c in SH_NO if sw(c)]
chk(f"(p) 命令文がファイルへ書くかを見分ける（書く {len(SH_YES)} 件・書かない {len(SH_NO)} 件）{bad if bad else ''}", not bad)
KS, KT, KU, KR = "シェル経由の書き込み（推定）", "重み付きトークン/書き込み（シェル経由を含む．万）", "重み付きトークン（読みを一律 0.1．百万）", "重み付きトークン/書き込み（シェル経由を含む・読みを一律 0.1．万）"
with tempfile.TemporaryDirectory() as d:
    def row(uid, mid, blocks, read, model="claude-opus-5-6"):
        return {"type": "assistant", "timestamp": "2026-12-17T03:00:00Z", "uuid": uid, "message": {"id": mid, "model": model, "content": [{"type": "tool_use", "id": b, "name": n, "input": i} for b, n, i in blocks],
                "usage": {"input_tokens": 0, "output_tokens": 0, "cache_creation_input_tokens": 0, "cache_read_input_tokens": read}}}
    r1 = row("v1", "q1", [("b1", "Bash", {"command": SH_YES[0]}), ("b2", "Edit", {})], 40_000_000); r2 = row("v2", "q1", [("b3", "PowerShell", {"command": "Set-Content a 'x'"}), ("b4", "Bash", {"command": "ls"}), ("b5", "Read", {"command": SH_YES[0]})], 40_000_000)
    r3 = row("v3", "q2", [("b6", "Write", {})], 10_000_000, "claude-opus-4-8")
    wr(os.path.join(d, "a.jsonl"), [r1]); wr(os.path.join(d, "b.jsonl"), [r1, r2, r3])
    ea, eb = P.scan_file(os.path.join(d, "a.jsonl")), P.scan_file(os.path.join(d, "b.jsonl")); n3 = P.PERIODS[2][0]
    x, y = P.compare([(False, ea), (False, eb)], {})[n3], P.compare([(False, eb), (False, ea)], {})[n3]
    chk("(q) シェル経由は別の行で数え，従来の書き込み・道具の行は変えない（複製・部分記録でも 1 回）", x == y and x.get(KS) == 2 and x["ファイルの書き込み"] == 2 and x["道具の呼び出し"] == 6)
    chk("(r) 読みを一律 0.1 にした重みは別の行で，従来の重みはモデル別のまま（4000 万の読み：200 万と 400 万，旧いモデルの 1000 万は両方 100 万）", x["重み付きトークン（百万）"] == 3.0 and x.get(KU) == 5.0)
    chk("(r2) 比の行は書き込みとシェル経由の和で割る（300 万/4＝75 万，500 万/4＝125 万）", x.get(KT) == 75.0 and x.get(KR) == 125.0 and x["重み付きトークン/書き込み（万）"] == 150.0)
    txt = P.render(P.compare([(False, eb)], {})); chk("(r3) 報告の表と注に新しい行が出る", f"| {KS} |" in txt and f"| {KR} |" in txt and "シェル経由" in txt.split("注：")[1])
    cp = os.path.join(d, "c.json"); P.scan([d], cp); rs = P.compare(P.scan([d], cp), {})[n3]; chk("(s) キャッシュから読んでも同じ値", rs == x)
    if hasattr(P, "SHELL_W"):
        v0 = P.cache_ver(); keep = P.SHELL_W; P.SHELL_W = re.compile("x"); v1 = P.cache_ver(); P.SHELL_W = keep; chk("(s2) 見分けの規則を変えたら古いキャッシュを使わない", v0 != v1)
    else: chk("(s2) 見分けの規則を変えたら古いキャッシュを使わない", False)

import time as _t
slow = []
for nm, c in (("改行", "\n" * 100000), ("echo", "echo " * 20000), ("行をまたぐ引用符", "echo 'a\nb' \"c\nd\" " * 5000), ("閉じない引用符", "echo '" * 20000), ("空白", "sed " + " " * 100000), ("cat と tee", "cat a | " * 12000), ("印の反復", "echo x > keep_running/a\n" * 4000), ("open", "open(" * 20000), ("open の引数", "open(a" + "(b)" * 30000), ("印の変数", "K=keep_running\n" * 7000 + "echo x > $K\n" * 100), ("書き込み先の無い命令", "ls keep_running/a\nSet-Content -Value " + "a" * 350), ("同じく引用符", "ls keep_running/a\nSet-Content -Value " + "'a'" * 120), ("印の変数の種類", "".join(f"K{i}=keep_running\n" for i in range(4000)) + "echo x > $K1\n" * 3000), ("代入", "a=" * 50000 + "keep_running"), ("検索と引用符", "keep_running\ngrep " + "'a' \"b\" .write( " * 7000), ("印への sed", "sed -i s/a/b/ keep_running/a\n" * 3000)):
    t0 = _t.perf_counter(); P.shell_write(c); e = _t.perf_counter() - t0
    if e > 10: slow.append((nm, round(e, 1)))
chk(f"(t) 約 10 万字の命令文でも見分けが 10 秒以内に終わる{slow if slow else ''}", not slow)
with tempfile.TemporaryDirectory() as d:  # (u) 同じ道具の ID で値が違う記録（入力が空の部分記録）は，読む順に依らず大きい方を採る
    a, b = row("w1", "z1", [("k1", "Bash", {})], 0), row("w2", "z1", [("k1", "Bash", {"command": SH_YES[0]})], 0); F = {}
    for nm, rows in (("a", [a]), ("b", [b]), ("ab", [a, b]), ("ba", [b, a])): F[nm] = os.path.join(d, nm + ".jsonl"); wr(F[nm], rows)
    S = {nm: P.scan_file(fp) for nm, fp in F.items()}; got = [P.compare([(False, S[i]) for i in g], {})[n3][KS] for g in (("a", "b"), ("b", "a"), ("ab",), ("ba",))]
    chk(f"(u) 値の違う同じ道具は順に依らず 1 件 {got}", got == [1, 1, 1, 1])
    so, ha = row("w3", "z2", [], 10_000_000, "claude-sonnet-5-6"), row("w4", "z3", [], 10_000_000, "claude-haiku-5-5"); wr(F["a"], [so, ha]); g = P.compare([(False, P.scan_file(F["a"]))], {})[n3]
    chk("(u2) 読みを一律 0.1 にした重みにもモデルの倍率（0.6・0.2）が掛かる", g[KU] == 0.8 and g["重み付きトークン（百万）"] == 0.5)
    # (w) 値の違う使用量の写しは，1 つの写し（従来の重みが最大の方）から両方の重みを採る．内部エージェントの分も一律の重みに入る
    A_, B_ = row("w5", "z4", [], 20_000_000), row("w6", "z4", [], 0); B_["message"]["usage"]["input_tokens"] = 1_500_000
    wr(F["a"], [A_]); wr(F["b"], [A_, B_]); sa, sb = P.scan_file(F["a"]), P.scan_file(F["b"]); g1, g2 = (P.compare([(False, i), (False, j)], {})[n3] for i, j in ((sa, sb), (sb, sa)))
    chk("(w) 値の違う写しでは両方の重みを同じ写しから採る（どちらの順でも 150 万）", g1 == g2 and g1[KU] == 1.5 and g1["重み付きトークン（百万）"] == 1.5)
    g = P.compare([(True, sa)], {"2026-12-17": 3})[n3]; chk("(w2) 内部エージェントの分も一律 0.1 の重みに入り，commit の行は変わらない", g[KU] == 2.0 and g["重み付きトークン（百万）"] == 1.0 and g["commit"] == 3 and g["重み付きトークン/commit（万）"] == 33.3)
    wr(F["a"], [row("w7", "z5", [("k5", "Bash", {"command": SH_YES[0]}), ("k6", "Bash", {"command": SH_YES[1]})], 20_000_000)])  # (w3) 内部エージェントのシェル書き込みも件数と比に入る
    g = P.compare([(True, P.scan_file(F["a"]))], {})[n3]; chk("(w3) 内部エージェントのシェル経由の書き込みも件数と比に入る（100 万/2＝50 万，200 万/2＝100 万）", g[KS] == 2 and g[KT] == 50.0 and g[KR] == 100.0)
    # (x) 会話の記録（.jsonl）を保存先にすると止める
    x0 = open(F["a"], encoding="utf-8").read()
    for op in ("--cache", "--out"):
        r = subprocess.run([sys.executable, "-X", "utf8", P.__file__, "--root", d, "--repos", d, "--cache", os.path.join(d, "c9.json"), op, F["a"]], capture_output=True, text=True, encoding="utf-8", errors="replace")
        chk(f"(x) {op} に会話の記録を指すと，書かずに止まる", r.returncode != 0 and open(F["a"], encoding="utf-8").read() == x0); open(F["a"], "w", encoding="utf-8").write(x0)
    # (y) 保存先のフォルダを作れない・保存の途中で中断・中身の壊れたキャッシュ
    fl = os.path.join(d, "file"); open(fl, "w").close(); d3 = os.path.join(d, "r3"); os.makedirs(d3); wr(os.path.join(d3, "a.jsonl"), [A_])
    try: y1 = len(P.scan([d3], os.path.join(fl, "sub", "c.json"))) == 1
    except Exception: y1 = False
    chk("(y) 保存先のフォルダを作れなくても集計は続ける", y1)
    cp = os.path.join(d, "c3.json"); P.scan([d3], cp); cj = json.load(open(cp, encoding="utf-8")); [v.update(ev=[]) for k_, v in cj.items() if k_ != "_v"]; json.dump(cj, open(cp, "w", encoding="utf-8"))
    try: y2 = P.compare(P.scan([d3], cp), {})[n3][KU] == 2.0
    except Exception: y2 = False
    chk("(y2) 中身の型が壊れたキャッシュは読み直す", y2)
    jd = P.json.dump
    def half(o, fh, **k): fh.write("{"); raise KeyboardInterrupt
    try:
        P.json.dump = half
        try: P.scan([d3], cp)
        except KeyboardInterrupt: pass
    finally: P.json.dump = jd
    chk("(y3) 保存の途中で中断しても一時ファイルを残さない", not [f for f in os.listdir(d) if f.endswith(".tmp")])
    # (v) 途中保存：失敗しても走査を続けて一時ファイルを残さず，途中で止まっても読んだ分が残る
    d2 = os.path.join(d, "r"); os.makedirs(d2)
    for i in range(3): wr(os.path.join(d2, f"{i}.jsonl"), [row(f"x{i}", f"y{i}", [], 0)])
    cp = os.path.join(d, "c2.json"); rt, rr, rs_ = P.time.time, P.os.replace, P.scan_file; clk = [0]
    def tick(): clk[0] += 1000; return clk[0]
    def deny(a, b): raise PermissionError("使用中")
    try:
        P.time.time = tick; P.os.replace = deny
        try: n_ok = len(P.scan([d2], cp)) == 3
        except Exception as e: n_ok = False
        P.os.replace = rr; chk("(v) 保存先が使用中でも走査を終え，一時ファイルを残さない", n_ok and not [f for f in os.listdir(d) if f.endswith(".tmp")])
        cnt = [0]
        def third(p):
            cnt[0] += 1
            if cnt[0] == 3: raise KeyboardInterrupt
            return rs_(p)
        P.scan_file = third
        try: P.scan([d2], cp)
        except KeyboardInterrupt: pass
        saved = json.load(open(cp, encoding="utf-8")) if os.path.exists(cp) else {}
        chk("(v2) 途中で止まっても，それまでに読んだ記録がキャッシュに残る", len([k for k in saved if k != "_v"]) == 2)
    finally: P.time.time, P.os.replace, P.scan_file = rt, rr, rs_
v0 = P.cache_ver(); keep = P.SHELL_W; P.SHELL_W = re.compile(keep.pattern); v1 = P.cache_ver(); P.SHELL_W = keep
chk("(s3) 規則の旗（大文字小文字）を変えても古いキャッシュを使わない", v0 != v1)
for nm in ("ASSIGN", "KEEP_MARK", "GREP"):
    keep = getattr(P, nm, None); v0 = P.cache_ver(); setattr(P, nm, re.compile("x")); v1 = P.cache_ver(); setattr(P, nm, keep); chk(f"(s4) 印・検索の見分けの規則（{nm}）を変えても古いキャッシュを使わない", v0 != v1)

print("全て合格" if ok else "不合格あり"); raise SystemExit(0 if ok else 1)
