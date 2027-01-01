"""実行環境（ARC の門）の回帰試験．python -X utf8 evals/test_env.py
確かめること：短い出力は素通しで速い／長い出力は置き換わり，取り戻しが一字一句一致／壊れた入力でも素通し／
settings.json に門が 1 つだけ入っている／Read・Grep は対象外．"""
import json, os, re, subprocess, sys, tempfile, time

HOME = os.path.expanduser("~")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "env")); import arc_setup as S
VPY = S.base_python()  # 本番の hook と同じ Python
GATE = os.path.join(HOME, ".claude", "hooks", "arc_gate.py")
ok = fail = 0


def check(name, cond, info=""):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("不合格:", name, info)


def run(payload, root):
    env = dict(os.environ, ONECOMP_ARC_HOOK_ROOT=root)
    t = time.perf_counter()
    r = subprocess.run([VPY, "-I", "-S", GATE, "--platform", "claude"], input=payload, capture_output=True,
                       text=True, encoding="utf-8", env=env)
    return r, time.perf_counter() - t


def main():
    if not (os.path.exists(GATE) and os.path.exists(S.VPY)):  # 汎用版：ARC を入れていない PC では対象外
        print("ARC は未導入のため省略（入れるには python env/arc_setup.py install）"); return
    import filecmp
    check("導入先の門が env/arc_gate.py と同じ（導入し忘れた旧版を試験しない．監査 V17-3）", filecmp.cmp(S.GATE_SRC, GATE, shallow=False))
    root = tempfile.mkdtemp(prefix="arc_test_")
    base = {"session_id": "regress", "transcript_path": "", "cwd": root, "hook_event_name": "PostToolUse",
            "tool_name": "Bash", "tool_input": {"command": "x"}}
    small = dict(base, tool_use_id="s", tool_response={"stdout": "短い\n", "stderr": "", "interrupted": False})
    ts, bare = [], []
    empty = os.path.join(root, "empty_gate.py"); open(empty, "w").close()  # 比較は空のスクリプトの実行（ファイルの実行の固定費 0.19 s を門の時間に数えない．12/15 実測）
    for _ in range(5):  # 門と素の起動を交互に測る（別々の時間帯に測ると負荷の揺れを差として拾った．12/15）
        r, dt = run(json.dumps(small), root)
        ts.append(dt)
        t0 = time.perf_counter(); subprocess.run([VPY, "-I", "-S", empty], input="", capture_output=True, text=True, encoding="utf-8"); bare.append(time.perf_counter() - t0)
    check("短い出力は素通し", r.returncode == 0 and r.stdout == "", r.stdout[:200])
    imp = subprocess.run([VPY, "-I", "-S", "-X", "importtime", GATE, "--platform", "claude"], input=json.dumps(small), capture_output=True,
                         text=True, encoding="utf-8", env=dict(os.environ, ONECOMP_ARC_HOOK_ROOT=root)).stderr
    heavy = [m for m in ("json", "subprocess", "re", "tempfile") if re.search(rf"\|\s*{m}$", imp, re.M)]
    check("短い出力の門は json・subprocess などを読み込まない（速度の余裕では拾えない import の回帰を直接見る．監査 V17-1）", not heavy, heavy)
    ts.sort(); bare.sort()
    # 余裕 0.2 s は素の起動が約 0.2 s の時の値．負荷で素の起動が延びれば門の分も同じ割合で延びる（12/31 の並走：門 1.875・起動 1.323）ので，起動の 0.6 倍まで許す（実測は 0.42 倍）
    check("短い出力の門は空のスクリプトの実行 + 0.2 s（起動が 0.2 s を超える時は起動の 0.6 倍）以内（中央値．交互に測る）", ts[2] <= bare[2] + max(0.2, 0.6 * bare[2]), f"門 {ts[2]:.3f} 起動 {bare[2]:.3f}")
    body = "\n".join(f"行 {i} 値={i * 7 % 13} 日本語の混じった行" for i in range(1500))
    big = dict(base, tool_use_id="b", tool_response={"stdout": body, "stderr": "警告：末尾", "interrupted": False})
    r, _ = run(json.dumps(big), root)
    out = json.loads(r.stdout)["hookSpecificOutput"]["updatedToolOutput"]["stdout"]
    check("長い出力は置き換わる", len(out) < 3000 and "[onecomp ARC]" in out, len(out))
    m = re.search(r"(\S+onecomp-arc-recall\S*) (--hook-root=\S+) (--session-id=\S+) (--obs-id=\S+)", out)
    check("取り戻しのコマンドが示される", m is not None)
    if m:
        full = []
        n = len((body + "\n警告：末尾").split("\n"))
        for a in range(1, n + 1, 100):
            rr = subprocess.run([m.group(1), m.group(2), m.group(3), m.group(4), f"--lines={a}:{min(a + 99, n)}"],
                                capture_output=True, text=True, encoding="utf-8")
            full.append(rr.stdout.rstrip("\n"))
        check("取り戻しが一字一句一致", "\n".join(full) == body + "\n警告：末尾",
              f"{len(''.join(full))} vs {len(body)}")
    r, _ = run("壊れた入力" * 3000, root)
    check("壊れた入力でも素通し（終了コード 0・出力なし）", r.returncode == 0 and r.stdout == "")
    mid = dict(base, tool_use_id="m", tool_input={"command": "y" * 9000},
               tool_response={"stdout": "短い", "stderr": "", "interrupted": False})
    r, _ = run(json.dumps(mid), root)
    check("入力だけ長い場合も素通し", r.stdout == "")
    s = json.load(open(os.path.join(HOME, ".claude", "settings.json"), encoding="utf-8"))
    ours = [e for e in s.get("hooks", {}).get("PostToolUse", [])
            if any("arc_gate.py" in h.get("command", "") or "onecomp-arc-hook" in h.get("command", "") for h in e["hooks"])]
    check("settings.json に門が 1 つだけ", len(ours) == 1, len(ours))
    check("対象は Bash と PowerShell だけ", ours and ours[0]["matcher"] == "^(Bash|PowerShell)$")
    # arc_setup の strip は ARC の項目だけを外す（監査 14）
    d = {"hooks": {"PostToolUse": [{"matcher": "x", "hooks": [{"type": "command", "command": "node mine.js"}, {"type": "command", "command": S.COMMAND}]}]},
         "permissions": {"allow": S.ALLOW + ["Bash(my-onecomp-arc-recall-wrapper:*)"]}}
    S.strip(d)
    check("strip は同じエントリの他の hook を残す", d["hooks"]["PostToolUse"][0]["hooks"] == [{"type": "command", "command": "node mine.js"}], d)
    check("strip は利用者自身の許可を残す", d["permissions"]["allow"] == ["Bash(my-onecomp-arc-recall-wrapper:*)"], d)
    print(f"合格 {ok}/{ok + fail}")
    sys.exit(1 if fail else 0)


if __name__ == "__main__":
    main()
