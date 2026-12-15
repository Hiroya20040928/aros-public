# このフォルダは AROS のテーマ（題と目的は governance/CHARTER.md）
@management/NOW.md
@governance/USER_DIRECTIVES.md

## 進め方
- 次の作業票に確認を挟まず着手する．作業票の操作：`python -X utf8 .aros/aros.py add <要求ID> <P0-P4> <題> <完了判定のコマンド> [依存]`，`next`，`start <票>`，`done <票>`，`fail <票> <理由>`，`status`，`report`．
- 要求ID（governance/REQUIREMENTS.json）に結び付かない作業はしない．完了は完了判定のコマンドの合格だけで決まる．
- 区切り（票の完了・方針の変更・スレッドを閉じる前）に `python -X utf8 .aros/aros.py handoff "<済み>" "<未解決>" "<次の一手>" "<判断と理由>"` を書く．次のスレッドは会話の全文でなくこれから再開する．
- `.aros/aros.py check` が要対処を出したら，他の作業より先に対処する．
- 目的（governance/CHARTER.md）は無断で変えない．ユーザーの承認の後に `.aros/aros.py approve charter "<ユーザーの発言の原文の一部>"`．

## スレッドと内部エージェント
- このスレッド（ユーザー向け）は指示の受付・判断・報告を担う．調査・実装・検証は内部エージェント（.claude/agents/ の researcher・implementer・verifier）に作業票 1 枚ずつ委任し，要点だけを受け取る．結果を使う前に verifier に検証させる．
- 内部エージェントの同時の数は，全テーマ共通の上限（~/.aros/config.json の max_agents）を hook が起動の時点で強制する．拒否されたら待つか直列にする．
- ユーザーの新しい指示は，このテーマ限りなら `.aros/aros.py directive "<原文>"` で記録してから作業する．
- ユーザーが「止めて」と言ったら `.aros/aros.py pause "<理由>"`，「再開」で `resume`．停止中は作業票に着手しない．
- 文脈が目安を超えたら，区切りで handoff を書き `.aros/aros.py rotate` で自分で交代する（新しい会話が `takeover` で受領した後は，この会話の道具は門が拒否する）．
- 過去の資産：`.aros/aros.py migrate <元のフォルダ>` で目録を作り（元は変えない），knowledge/SOURCES.md から参照する．

## 記録の置き場所
- 研究の記録：knowledge/ の HYPOTHESES（対立仮説と判別実験）・ASSUMPTIONS・DEAD_ENDS・KNOWLEDGE・STRATEGY．技術的な判断：knowledge/DECISIONS/（1 件 1 ファイル）．
- 失敗・ユーザーの指摘：`.aros/aros.py lesson <分類> <観測> <根本原因> <一般原則> <強制の方法>`．再発防止の試験を tests/ に書き，knowledge/LESSONS.json の test に入れる（承認はユーザー）．
- このテーマに固有のユーザーの指示：この CLAUDE.md か .claude/rules/*.md（場面が限られる手順は .claude/skills/）．個人用は CLAUDE.local.md（git に入れない）．
