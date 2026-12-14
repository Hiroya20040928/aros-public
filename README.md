# AROS（汎用版）：Claude Code で研究・開発のテーマを自律進行させる土台

テーマごとにフォルダを作り，その中で Claude Code のスレッドを開くだけで，目的・要求・作業票・教訓・判断・引継ぎがフォルダに残り，
スレッドが替わっても確認を挟まずに次の作業へ進める．導入先の PC を調べて，使える機能だけで最良の構成を選ぶ．
LLM を使わない部分（帳簿・検査・資源の貸出）は Python の標準ライブラリだけで動く．

*English summary: AROS is a per-theme scaffold for Claude Code. `aros.py setup` detects your OS, memory, Claude Code / Codex versions and
ChatGPT plan, then picks the best configuration available on that machine. Each research theme gets its own folder, permanent ID,
requirement ledger, task queue with machine-checked completion, lessons with regression tests, and hand-offs.*

## 1. 必要なもの
| 必須 | 任意（あれば自動で使う） |
|---|---|
| Python 3.9 以上，git，Claude Code | Codex CLI（ChatGPT の契約で動く．別系統のモデルによる独立査読），gh，OneCompression ARC（長い出力の圧縮） |

OS は Windows・Linux・macOS（macOS はメモリの見張りが働かないだけ）．試験の実機確認は Windows 10 だけで，Linux・macOS は未確認（不具合は Issue へ）．追加の課金が発生する機能は使わない．

## 2. 導入（1 回）
```
git clone -b generic https://github.com/<所有者>/aros-public.git aros
cd aros
python -X utf8 aros.py setup --chatgpt none|free|plus|pro|team   # 自分の契約を指定（不明なら省略）
python -X utf8 aros.py setup --apply-hooks                        # 任意：メモリの見張りを ~/.claude/settings.json に足す（先に複製を取る）
```
`setup` は `~/.aros/config.json` に検出結果と推奨の構成を保存する（例）：
- 同時に動かす内部エージェントの上限：空きメモリから算出（1 つ約 2.5 GB）．
- 査読の経路：常に Claude Code の内部エージェント（経緯を渡さない独立監査）．Codex があれば `env/review_codex.py` で別系統の査読を足す．
  ChatGPT の Web 画面は自動操作しない（ブラウザの接続口からは個人のタブ全てが見えるため）．
- ARC：Claude Code 2.1.121 以上なら `python env/arc_setup.py install` で導入できる（任意）．

置き場所を変えるときは `~/.aros/config.json` の `home`（本体）・`shared`（全テーマ共通の台帳）・`arc_root` を書き換える．環境変数 `AROS_HOME`・`AROS_SHARED` が最優先．

## 3. テーマを始める
```
python -X utf8 <本体>/aros.py init <テーマのフォルダ> --title "<題>"
```
そのフォルダを開いて Claude Code のスレッドを始める．テーマの `CLAUDE.md` が `management/NOW.md`（現在の状況）を読み込み，
最初に目的（`governance/CHARTER.md`）と要求（`governance/REQUIREMENTS.json`）をユーザーの言葉で書いて承認を求める．
承認はユーザーの発言の原文の引用でだけ記録できる（`aros.py approve charter "<原文>"`）．引用は対象の文書を最後に変えた後の発言に限り，否定の語（しません・保留など）を含む発言は証拠にしない．承認までも作業票は進めてよい．

## 4. 主な命令（テーマのフォルダで `python -X utf8 .aros/aros.py <命令>`）
| 命令 | 働き |
|---|---|
| `add <要求ID> <P0-4> <題> <完了判定のコマンド>` | 作業票を足す（要求の無い票・自明な完了判定は拒否） |
| `next --claim <所有者>` / `done <票>` / `fail <票> <理由>` | 票を原子的に取る／判定のコマンドが合格した時だけ完了／失敗（2 回で停滞） |
| `check` | 目的・要求の無断変更，停滞，阻まれた票，古い doing，教訓の回帰試験 |
| `handoff <済み> <未解決> <次の一手> [理由]` | 引継ぎ（スレッドを替えても続く） |
| `lesson ...` / `promote <skill>` | 教訓の記録／試験に合格した skill を共通の library へ |
| `list`（本体で） | 全テーマの恒久 ID・状態・次の票 |
| `lease agents <上限>` / `release` | 全テーマ共通の資源の貸出（メモリの余裕が足りなければ拒否） |
| `pause` / `resume` / `directive` / `migrate` | 停止・再開／テーマ限りの指示の記録／過去資産の目録 |
| `dashboard`（本体で） | 全テーマの状態と性能を 1 枚の HTML に（`~/.aros/shared/dashboard.html`．状態が変わるたびに作り直す） |
| `perf [--days N]`（本体で） | 会話の記録から性能を実測（主管・内部エージェント別のトークン，文脈の推移，キャッシュ，重複読み込み，同時実行）．LLM を使わない・増分で数秒 |
| `rotate`（テーマで） / `rotate-file <引継ぎ>` | 文脈が大きくなった会話が，自分で新しい会話を開いて続きを渡す（成立を記録で確かめ，未成立なら元の会話で続ける） |
| `doctor [--fix]` | 自己修復：DB の整合・雛形の欠け・放置の作業中・版の遅れ・台帳の破損を検査し，安全なものを直す |
| `python <本体>/aros.py -p <テーマ> upgrade`（本体から） | 本体の新しい版をテーマへ写す（テーマは版を固定して使う） |

## 5. 自動で働くもの
- 最新版の配布：テーマに写した aros.py は，本体の新しい版を見つけると自分で入れ替え（構文の検査・旧版の .bak），同じ命令をやり直す．
- 文脈の見張り（`setup --apply-hooks`）：発言のたびに会話の文脈の大きさを測り，目安（既定 150,000．`~/.aros/config.json` の `rotate_tokens`）を超えたら交代を指示する．1 応答の消費は文脈の大きさに比例するため，最も効く節約である．
- メモリの見張り（同）：空きが少ないと内部エージェントの起動を止める．

## 6. 運用の原則（既定）
- LLM の作業はユーザーが開いたスレッドの中だけで行う．裏で別のセッションや headless を起動しない．
- 完了は機械の判定（コマンドの終了コード）だけ．自己申告の完了は数えない．
- コードに差分を入れたら，経緯を渡さない内部エージェント（`.claude/agents/verifier.md`）に関係する全てを走査させる．
- 個人の好み・全プロジェクト共通の作法は `~/.claude/CLAUDE.md`，テーマ固有はテーマの `CLAUDE.md`，場面限りの手順は skill に（Claude Code 公式の推奨）．

## 7. 試験
```
python -X utf8 evals/test_package.py && python -X utf8 evals/test_ops.py && python -X utf8 evals/test_env.py && python -X utf8 evals/test_template.py
```
試験は一時フォルダだけを使い，実際の設定・台帳には触れない（ARC の試験は未導入なら省略）．

## 8. 元に戻す
`python env/arc_setup.py uninstall`（ARC を外す），`~/.aros/backup/` の settings の複製を `~/.claude/settings.json` に戻す，`~/.aros/` を消す．テーマのフォルダは独立しているので残る．

## ライセンス
MIT
