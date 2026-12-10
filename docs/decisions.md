# Decisions

## 2026-12-07 — Tell an agent job's finish only for work Auren gave it
**Why:** Raja's hand-typed follow-ups were re-announced. `prompt_agent` now stamps the job's `asked`; events tell a finish once per stamp. Rejected: parsing each agent TUI's screen for user-prompt echoes (fragile, per-agent). Cost: an agent resuming on its own after a background task finishes silently.
