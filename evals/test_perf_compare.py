"""票 20 の回帰試験：旧方式と AROS の実測の比較（env/perf_compare.py）と GitHub への逐次 push．
(a) 人の発言を数え，交代票・監視の自動送信は「自動の送信」に分ける．(b) 同じ応答の分割行は 1 応答とし最後の値の重みを採る．
(c) 日本時間の日付で期間（旧方式 ～12/13，移行 12/14～15，AROS 12/16～）に振り分ける．(d) Sonnet は 0.6 倍．
(e) 内部エージェントの応答は主管と分け，重みは期間の合計に入る．(f) 書き込み（Write・Edit）を数える．
(g) 2 回目は（大きさ，時刻）が同じ記録を読み直さず同じ結果を返す．(h) release-check の合格で env/publish.py --push を呼ぶ（逐次 push）．"""
import importlib.util, json, os, re, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sp = importlib.util.spec_from_file_location("pc", os.path.join(ROOT, "env", "perf_compare.py")); P = importlib.util.module_from_spec(sp); sp.loader.exec_module(P)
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
    txt = P.render(res); chk("(g2) 報告の表を作る", "| 人の介入 |" in txt and "旧方式" in txt)
with tempfile.TemporaryDirectory() as d:  # (i)(j) 監査 V-21-1・V-21-3
    u1 = dict(user("2026-12-16T05:00:00Z", "常駐の監視が止まっている．交代票も見て"), uuid="U1")
    a1 = asst("2026-12-16T05:00:05Z", "m9", "claude-opus-5-5", 100, ["Edit"])
    for fn in ("x.jsonl", "x_fork.jsonl"):  # 会話の複製で同じ履歴が 2 つの記録に写った
        with open(os.path.join(d, fn), "w", encoding="utf-8") as f: f.write(json.dumps(u1, ensure_ascii=False) + "\n" + json.dumps(a1) + "\n")
    r = P.compare(P.scan([d], None), {})[P.PERIODS[2][0]]
    chk("(i) 記録をまたぐ同じ発言・応答は 1 回だけ数える", r["人の介入"] == 1 and r["応答（主管）"] == 1 and r["道具の呼び出し"] == 1 and r["ファイルの書き込み"] == 1)
    chk("(j) 本文に監視・交代の語を含む人の発言は人の介入に数える", r["人の介入"] == 1 and r["自動の送信"] == 0)
src = open(os.path.join(ROOT, "aros.py"), encoding="utf-8").read()
chk("(h) release-check の合格で publish.py --push を呼ぶ", re.search(r"publish\.py.{0,200}--push", src, re.S) is not None and "AROS_NO_PUSH" in src)
print("全て合格" if ok else "不合格あり"); raise SystemExit(0 if ok else 1)
