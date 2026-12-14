# 文献の記録（2026-12-14．「確認」＝この日に検索で実在と要旨を確かめた．本文の精読は未了の物は明記）

## Your Agents Are Aging Too: Agent Lifespan Engineering（arXiv 2605.26302，NeurIPS 2026 poster，UT Austin）
- 確認：実在．劣化を compression・interference・revision・maintenance の 4 種に分類．14 モデル，7 シナリオ，約 400 回，8–200 セッション．
- 採用：「振る舞いの試験は合格のまま事実の精度が落ちる」が主要な所見 → AROS の回帰は振る舞い（規則の存在）だけでなく，事実の値（場所・数値・ID）の照合も持つ（未実装→票）．
- 対応：revision aging → 指示は上書きせず取り消し線で残し新しい方を正とする（rules の追記規則）．maintenance aging → テーマごとに版を固定（.aros/aros.py）．

## Are Self-Evolving Agents Continual Learners?（arXiv 2610.25858，NeurIPS 2026）
- 確認：実在．ReasoningBank・GEPA・Meta-Harness を連続の課題で評価し，「現状の自己進化は不完全な継続学習者」と結論．上書きしない更新を求める．
- 採用：規則・skill を AI が自由に書き換えない．追記と取り消し線，教訓は候補→ユーザー承認，変更は回帰（欠落照合）の後．

## EvoMemBench（arXiv 2605.18421，NeurIPS 2026，HKUST(GZ) ほか）
- 確認：実在．15 の記憶方式と長文脈の基準を比較し，「長文脈の基準は依然として強い」「記憶は文脈が足りない・難しい課題で効く」「全ての設定で一貫して効く記憶の形は無い」．
- 採用：凝った記憶の仕組み（ベクトル検索など）を先に作らない．原文を保持し，必要な話題を丸ごと読む（規則 skill）方式を基本にし，効果は実測で判断する．

## Evo-Memory（arXiv 2511.20857）
- 確認：実在（EvoMemBench とは別の先行のベンチマーク）．本文は未読．

## Anthropic：Effective Harnesses for Long-Running Agents（2025-11-26）
- 確認：初期化の担当が環境・進捗の記録・初期の git commit・機能の一覧（JSON）を作り，以後の担当が少しずつ進めて構造化した記録を残す．本文は二次の要約で確認（原文の精読は未了）．
- 採用：AROS の init（雛形・state・git），HANDOFF，要求の台帳を JSON にする（モデルが勝手に書き換えにくい）．

## Anthropic：Harness Design for Long-Running Application Development（2026）
- 確認：計画・生成・評価の 3 者の分離（検索結果の題と二次の記事で確認．本文は未読）．
- 採用：完了の判定を実装の担当から外す（作業票の完了判定のコマンド，独立監査）．

## 既知の文献（この日の再確認なし．原典の精読は未了）
- Lost in the Middle（TACL 2024）：長文脈の中ほどの情報が使われにくい → CLAUDE.md を核だけにした根拠．
- Why Do Multi-Agent LLM Systems Fail?（MAST，arXiv 2503.13657）：仕様・連携・検証と終了判定の失敗 → 分業は既定にしない．
- FrugalGPT（arXiv 2305.05176）：安い順に試して上げる → 軽いモデル（分類）→ 上位のモデルの段階．
