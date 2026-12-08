# Auren — State
> Voice assistant for Omarchy/macOS (ears, brain, hands, voice), Raja's personal "local-run" build · Last checkpoint: 2026-12-07

## 🚧 In progress / next
- Nothing open. Agent-job announcements now fire only for work Auren gave (`af73121`); watch real use.
- Known gap: Claude Code resuming on its own after a background task looks like a hand-typed follow-up,
  so that real finish is silent; a turn that ends early (waiting on a background job) is told as "finished".
- Scrolling while typing in a herdr agent pane: Raja says not an issue; cause unconfirmed (likely Claude
  Code redraws, not Auren — Auren only polls `herdr agent list` every 45 s).

## Status
- Branch `local/run-blindfold-plus-fixes` = upstream v0.1.11 + Blindfold + memory/proactive stack + mobile
  app/Live mode work. Pushed to `fork` (Anuraj-dev/Auren). Not on `main`.
- The running service uses this worktree: `~/.config/systemd/user/auren.service.d/local-run.conf` sets
  `PYTHONPATH=…/auren-wt/local-run/src`. Restart: `systemctl --user restart auren` (herdr agents survive).

## Architecture map
- herdr agents/jobs (start, prompt, read; `herdr-jobs.json`) -> `src/auren/hands/herdr.py`
- Proactive speech (job/battery/update events, briefing, heartbeat, quiet rules) -> `src/auren/proactive/`
- Job finish detection -> `src/auren/proactive/events.py` (`asked` on the job vs `jobs_told` in the record)
- Daemon -> `src/auren/daemon.py` · tools -> `src/auren/tools.py` · docs index -> `docs/README.md`

## Stack & run
- Stack: Python (uv), Claude Code brain, herdr · Test: `uv run --offline pytest -q` · Lint: `uv run ruff check src tests`
- Logs: `journalctl --user -u auren`; herdr: `~/.config/herdr/herdr-server.log` (UTC, logs only UI-changing calls)

## Key decisions (top 3–5)
- A finished agent job is announced once per prompt Auren sent (`prompt_agent` marks `asked`); a reply
  `prompt_agent` already returned (wait=True, idle) isn't marked. See `docs/decisions.md`.

## Gotchas
- 41 `tests/test_update.py` failures are pre-existing on this branch (brew/git updater), unrelated.
- Tests must not touch the real `~/.local/state/auren/herdr-jobs.json` (autouse fixture in `tests/conftest.py`).
- `fluxd` (separate Flux app) also drives herdr (`request_id="flux"` in its log) — not Auren.
- Code review uses `gpt-6.2-sol` via agent-flow's `codex-run.sh` (CLAUDE.local.md).
