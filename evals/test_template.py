"""雛形のファイル一覧が設計どおりか（12/14：シェルの語の分割で壊れた名前のファイルができた再発の防止）．"""
import os, sys
B = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "templates", "project")
got = sorted(os.path.relpath(os.path.join(r, f), B).replace("\\", "/") for r, _, fs in os.walk(B) for f in fs)
want = sorted(["CLAUDE.md", ".gitignore", "archive/.keep", "reports/.keep", "src/.keep", "governance/CHARTER.md", "governance/REQUIREMENTS.json",
  "governance/USER_DIRECTIVES.md", "governance/RISKS.md", "knowledge/LESSONS.json", "knowledge/HYPOTHESES.md", "knowledge/ASSUMPTIONS.md",
  "knowledge/DEAD_ENDS.md", "knowledge/KNOWLEDGE.md", "knowledge/STRATEGY.md", "knowledge/DECISIONS/README.md",
  "management/HANDOFF.md", "management/REVIEW_REGISTER.json",
  ".claude/agents/researcher.md", ".claude/agents/implementer.md", ".claude/agents/verifier.md", ".claude/agents/research-director.md"])
print("余分:", set(got) - set(want), "不足:", set(want) - set(got)); sys.exit(0 if got == want else 1)
