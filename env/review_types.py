"""監査の指摘の型ごとの採用率（票 11 の後半．R09）．
使い方：python -X utf8 env/review_types.py [台帳.json] [--out knowledge/baseline/review_types_<日付>.json]
- 型は 2 軸：性質（具体的な不具合・試験の不足・文書と台帳の不一致・機能と評価の不足の提案）と，総合報告の分類記号（V042-<記号>）．
- 採用＝decision が「採用」「部分採用」「一部採用」で始まるもの（「重大 2・中 4 を…修正」のような修正の記録も採用）．却下＝「不採用」「問題なし」で始まるもの．
  それ以外（保留・次版）は未決で，採用率の分母に入れない（監査 V21-1：保留は却下ではない）．
- 決着（採用＋却下）が MIN_N 件以上で採用 0 の性質の型だけを drop に出す（総合報告の分類名は査読者が知らないので出さない．監査 V21-2）．
  review_codex.py はこの drop を「出さない型」として依頼に足す．"""
import collections, datetime, json, os, re, sys

HOME = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MIN_N = 10  # 10 件未満の 0 は偶然と区別できないので削らない
V042_NAMES = {"A": "自律継続・状態機械", "B": "外部ベンチマークでの評価", "C": "文脈の容量の管理", "D": "資料作成の品質評価",
              "E": "自己改善の閉ループ", "I": "基盤の堅牢性", "K": "知識・記憶の管理", "M": "消費量の計測", "P": "優先順位・計画",
              "Q": "検証の独立性", "S": "安全・隔離", "T": "トークン最適化の設計", "X": "補助機構（ARC・メモリ）"}


def adopted(x):
    d = x.get("decision", "")
    return d.startswith(("採用", "部分採用", "一部採用")) or bool(re.match(r"(重大|中|軽微?|低|高)\s*\d", d) and "修正" in d)


def rejected(x):
    return x.get("decision", "").startswith(("不採用", "問題なし"))


def nature(x):
    f = x.get("finding", "").strip("．。 ")
    if f.startswith("試験") or re.search(r"試験(が|の)?(無い|ない|不足)|試験不足", f): return "試験の不足"
    if re.search(r"(文書|台帳|README|記述).{0,12}(不一致|食い違|古い|誤記)|不一致", f): return "文書と台帳の不一致"
    if re.search(r"(不足|がない|が無い|していない|ていない|未実装|未評価|未確認|未実証|に依存|混同)$", f): return "機能と評価の不足の提案"
    return "具体的な不具合"


def table(items, key):
    st = collections.defaultdict(lambda: [0, 0, 0])
    for x in items:
        k = key(x)
        if k is None: continue
        st[k][0] += 1; st[k][1] += adopted(x); st[k][2] += rejected(x)
    return {k: {"n": n, "adopted": a, "rejected": j, "pending": n - a - j, "rate": round(a / (a + j), 3) if a + j else None}
            for k, (n, a, j) in sorted(st.items(), key=lambda t: -t[1][0])}


def analyze(items):
    def v042(x):
        m = re.match(r"V042-([A-Z])", x.get("id", ""))
        return f"V042-{m.group(1)} {V042_NAMES.get(m.group(1), '')}".strip() if m else None
    by_nature, by_v042 = table(items, nature), table(items, v042)
    drop = [k for k, v in by_nature.items() if v["adopted"] + v["rejected"] >= MIN_N and v["adopted"] == 0]
    return {"n": len(items), "adopted": sum(map(adopted, items)), "rejected": sum(map(rejected, items)), "by_nature": by_nature, "by_v042_category": by_v042,
            "min_n": MIN_N, "drop": drop}


def latest_drop(home=HOME):
    """最新の集計の drop（出さない型の名前）．集計が無ければ空．"""
    import glob
    f = sorted(glob.glob(os.path.join(home, "knowledge", "baseline", "review_types_*.json")))
    if not f: return []
    try: return json.load(open(f[-1], encoding="utf-8")).get("drop", [])
    except (OSError, ValueError): return []


def main(argv):
    src = os.path.join(HOME, "management", "REVIEW_REGISTER.json")
    out = os.path.join(HOME, "knowledge", "baseline", f"review_types_{datetime.date.today():%Y%m%d}.json")
    args = list(argv)
    if "--out" in args: i = args.index("--out"); out = args[i + 1]; del args[i:i + 2]
    if args: src = args[0]
    items = json.load(open(src, encoding="utf-8")).get("reviews", [])
    if not items: print("台帳に指摘が無い"); return 5
    r = analyze(items); r["source"] = os.path.relpath(src, HOME); r["date"] = datetime.datetime.now().isoformat(timespec="seconds")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp = out + ".tmp"; json.dump(r, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1); os.replace(tmp, out)
    print(f"指摘 {r['n']} 件・採用 {r['adopted']} 件 → {out}")
    for t in ("by_nature", "by_v042_category"):
        for k, v in r[t].items(): print(f"  {k}: 採用 {v['adopted']}・却下 {v['rejected']}・未決 {v['pending']}（決着の採用率 {'—' if v['rate'] is None else format(v['rate'], '.0%')}）")
    print("  出さない型（決着 %d 件以上で採用 0）：%s" % (MIN_N, "，".join(r["drop"]) or "なし"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
