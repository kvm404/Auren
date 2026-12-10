# Daemon contract

How the daemon, `auren-ctl`, the mascot and the bar plugin talk. The UIs only read files and send
socket commands, so any of them can crash or restart without affecting the others. Change this page
together with the code.

## Runtime files (`$XDG_RUNTIME_DIR/auren/`)

Without `XDG_RUNTIME_DIR`, a private `/tmp/auren-runtime-<uid>/auren/` is used. All paths come from
`src/auren/config.py` and follow `XDG_CONFIG_HOME`, `XDG_STATE_HOME`, `XDG_CACHE_HOME` and
`XDG_DATA_HOME`; the UIs compute the same paths. On macOS the runtime folder is
`~/Library/Application Support/auren-runtime/auren/` (not `$TMPDIR`, which macOS empties of files unused
for 3 days), unless `XDG_RUNTIME_DIR` is set, and `brain/` is `$TMPDIR/auren-brain/`.

| File | Writer | Content |
|---|---|---|
| `auren.sock` | daemon | Command socket (one line in, one line out; mode 600) |
| `state.json` | daemon | Current state, below (written whole, then renamed) |
| `level` | daemon | Loudness 0..1 of the mic or the voice, ~20 times a second |
| `tools.sock` | daemon | The tool runtime, for the brains' MCP adapter: one JSON line in (`session`, `tool`, `args`), one out (`content`). `auren chat` serves its own `tools-<pid>.sock` |
| `phone.json` | daemon | The phone server: `on`, `port`, `addrs` (each `ip`, `via`, `ok`, `why`), `fp`, `why` ([phone.md](phone.md)) |
| `mascot.pid` | mascot (macOS) | The mascot host's pid, so screen tools leave its windows out |
| `setup.request` | `auren open` (macOS) | Opening Auren.app asks the mascot's process to show the setup window; it removes the file, and ignores one over a minute old |
| `daemon.lock` | daemon | Held (flock) while a daemon runs, so a second one exits; holds its pid |
| `brain/` | brain | The brain's working folder (outside `$HOME` on purpose) |

### `state.json`

Always present:

| Field | Meaning |
|---|---|
| `state` | `starting`, `idle`, `listening`, `thinking`, `working`, `speaking`, `error` or `off` |
| `detail` | Text for the state: the live transcript, what Auren is doing, the sentence being spoken, an error |
| `since` | Unix time the state was written |
| `pid` | The daemon's process id (UIs check `/proc/<pid>` to tell a crashed daemon from a running one) |
| `brain` | Who answers right now: `claude` or `codex` |
| `mode` | Brain mode: `auto`, `claude` or `codex` |
| `effort` | Claude's effort |
| `codexModel` | Codex's model (`brain.codex_model`), for the panel's labels |
| `codexEffort` | Codex's effort (`brain.codex_effort`) |
| `voice` | Spoken replies on |
| `voiceName` | The Phonon voice: `Everly` (the default), `Juniper`, `Hugh` or `Trevor`. Set by `voice-name`, the panel or a phone's `voice.set` ([phone.md](phone.md#protocol-api-v1)); the phone gets it in its `state` too |
| `voices` | Voices available |
| `tts` | `{speed, volume, pause}` |
| `safety` | Approval level: `ask`, `task`, `free` or `never` ([safety.md](safety.md#approval-levels)); the saved one, even while Blindfold forces `never` |
| `autosend`, `autosendAfter` | Auto-send on, and its delay in seconds ([daemon.md](daemon.md)) |
| `origin` | Who owns the turn now: `desk`, `phone`, or `null` when nobody does ([phone.md](phone.md#how-a-phone-turn-works)) |
| `herdr` | Where new coding agents and commands go: `auto`, `app` (the Herdr app) or `cli` (herdr) ([hands.md](hands.md#the-herdr-app)) |
| `herdrs` | Which of them are installed: `app`, `cli`, both or neither. The panel offers the `herdr` choice only when both are |
| `blindfold` | Blindfold mode on ([blindfold.md](blindfold.md)) |
| `blindfoldResult`, `blindfoldReason` | Blindfold: `"ok"`, `"failed"` (why in `blindfoldReason`, also the `detail`) or `null` (none yet, or a request is running) |
| `proactivePaused` | `null`, or "proactive paused: <probe> failing" while a quiet check has failed without a break for 30 minutes ([daemon.md](daemon.md)) |
| `sessionId` | Random id for the current conversation session (changes on Fresh, memory switch or wipe) |
| `memoryEnabled` | Whether memory is active on this machine |

Sometimes present:

| Field | When |
|---|---|
| `transcript` | thinking/working: what the user said |
| `tool`, `mouse` | working: the tool being run; `mouse` true for screen control |
| `fresh` | listening: a fresh conversation was asked for |
| `remind` | listening: quiet for 3 s with auto-send off; the bubble says "Press Super+A to send" |
| `reply`, `silent` | speaking: the whole reply; `silent` when the voice is off (bubble only) |
| `proactive` | speaking: Auren is saying something unprompted. The list of what it is: `reminder`, `job`, `battery`, `update`, `briefing`, `heartbeat` |
| `awaiting`, `question`, `until` | idle: yes/no question(s) are open until `until`. `question` is the text of every question one answer covers (several: a first line "N things, one answer:", then one line each starting with `• `; at most 6) |

## Socket commands

Sent with `auren-ctl <command>` (`~/.local/share/auren/bin/auren-ctl`, also linked into `~/.local/bin`);
the reply is one line. It exits 1 when the daemon isn't running. While the phone owns the turn, `talk`,
`start`, `stop`, `ask` and `yes`/`no` are refused ("Auren is busy with your phone"), except that `talk`
while Auren thinks or works stops the answer as always; `cancel` stops it at any time.

| Command | Does |
|---|---|
| `talk` / `talk-fresh` | Start listening; again to send (fresh: a new conversation). Within 2 s after a send by itself (of something heard) it does nothing and replies `already sent` |
| `start` / `stop` | Push to talk (press, release) |
| `cancel` | Stop listening, the answer in progress (brain and tools) or speaking |
| `ask <text>` | A typed request through the same pipeline |
| `say <text>` | Speak a sentence |
| `forget` | Fresh conversation |
| `memory on\|off` | Turn memory on or off (`memory.enabled`): writes `config.toml`, restarts Claude, clears the Codex backup. Replies what Auren would say (`auren memory on\|off` sends it). With an answer in progress (perhaps the one that ran it) it doesn't wait: it replies `Memory turns on\|off after the current answer.` and is done before any request waiting for it. A reply starting `error` or `I couldn't` is a failure |
| `voice on\|off\|toggle` | Spoken replies |
| `voice-name <name> [sample]` | Voice: `Everly`, `Juniper`, `Hugh` or `Trevor`, any case (says the sample when idle). The same setting as a phone's `voice.set` |
| `tts speed X volume X pause X` / `tts reset` | Voice tuning |
| `voice-load` | Speak now if the voice wasn't there at start (it keeps retrying the download until then): `auren voice-model` sends it after a download |
| `brain auto\|claude\|codex` | Brain mode |
| `effort low\|medium\|high\|xhigh\|max` | Claude's effort (fresh conversation) |
| `codex-effort minimal\|low\|medium\|high\|xhigh` | Codex's effort (from its next answer) |
| `safety ask\|task\|free\|never` | How much Auren asks before risky actions (saved in `config.toml`) |
| `herdr auto\|app\|cli` | Where new coding agents and commands go, when both the Herdr app and herdr are installed (saved in `config.toml`) |
| `autosend on\|off\|toggle` / `autosend after N` | Send by itself when you stop talking, and after how many seconds (1 to 15; saved in `config.toml`) |
| `blindfold on\|off\|toggle` | Blindfold mode, only for the blindfold test: silent, nothing asks, only the focused window ([blindfold.md](blindfold.md); saved in `config.toml`) |
| `yes` / `no` | Answer the question(s) it is waiting on (the bubble's and the panel's buttons send these; bind them to keys if you like). The reply says how many were approved or dropped, or that nothing is waiting |
| `status` | JSON: state, brain, mode, effort, voice, safety, blindfold, proactivePaused |
| `memory status` | The Memory page: JSON `{"available", "enabled", "folder", "toggles": {"memory.extract", "proactive.briefing", "proactive.interrupts", "proactive.heartbeat"}}`, plus `facts`, `secrets` and `auto` (how many extraction saved or changed) with memory on. With memory off the folder is neither read nor made |
| `memory recent [n]` | JSON list of the latest `n` (20) facts extraction saved or changed, newest first: `{"id", "text", "file", "saved", "used", "pinned", "auto"}`. Secrets and any fact holding a secret's value are left out |
| `memory core` | JSON list of `core.md`'s facts, pinned first, each with `in_prompt` (it goes in the prompt now) and `aged` (unused for 90 days: out of the prompt, still searchable) |
| `memory pin <id>` / `memory unpin <id>` | Pin a fact (kept in the core, never aged; one in another file moves to `core.md`) or unpin it. Replies `pinned <id>` / `unpinned <id>` |
| `memory delete <id>` | Forget one fact (every copy of its id). Replies `deleted <id>` |
| `memory folder` / `memory open` | The memory folder's path / open it with `xdg-open` (refused with memory off or unavailable, and while it isn't there: nothing is made) |
| `memory set <toggle> on\|off` | Write one of the toggles in `memory status` to `config.toml` (a bare name is under `memory.`: `memory set extract off`). Replies `<key> on\|off`, or `error: couldn't write <key> to config.toml`. `extract off` stops a running round; `extract on` starts after what was said while it was off |
| `reload` | Re-read `config.toml` and the vocabulary and apply what changed (`auren config` and `auren vocab` send it). With no answer in progress it is applied before it replies (`no changes`, `Auren picked it up`, `Auren picked up the new words`); with one, it replies `Auren picks it up after the current answer` at once and is applied, with the file as it is then, before any request waiting. Any change to `memory.enabled` is a switch (Claude restarts); `error: memory couldn't be switched (...)` if `memory.gen` can't be written |
| `permissions` / `permissions microphone\|accessibility\|screen` / `permissions status` | macOS only: ask for all the permissions, or one, or just report them, as JSON with `program` (Auren.app, or the Python macOS asks about without it), `talk_keys` (the key listener is running), `keys_waiting` (it starts by itself once Accessibility is allowed), `waiting` (allowed, as a new process sees it, but this one can use it only from its next start), `restarting` (what the daemon restarts itself for once it's idle, exiting with 75 so its launch agent starts it again) and `restart` (what that restart was already tried for and didn't turn on: the user's Restart). The setup window, `auren doctor` and `auren permissions` send it |
| `quit` | Stop the daemon |

For every `memory` command but `on|off`, a reply starting `error:` is a failure (memory off, macOS, an id no fact has, or one that more than one fact has after copying by hand); any other form replies the usage line.

## Files

| Path | Writer | Content |
|---|---|---|
| `~/.config/auren/config.toml` | user, `auren config`, daemon | Settings: `[voice]` (on, name, tuning), `[listen]` (auto-send), `[brain]` (mode, effort), `[safety]` (level), `[blindfold]` (enabled), `[herdr]` (use), `[phone]` (enabled, port, lan). The daemon rewrites only the values it changes, keeping comments. Replaces `settings.json`, which is moved in once and kept as `settings.json.bak` |
| `~/.config/auren/mascot.json` | bar plugin, the Mac's Auren window and menu (read by the mascot) | Mascot preferences |
| `~/.config/auren/secrets.env` | user | API keys (mode 600) |
| `~/.config/auren/routines/*.md` | user | Saved workflows for the brain |
| `~/.config/auren/instructions.md` | user | Extra instructions for the brain (after the laptop facts) |
| `~/.config/auren/vocab.txt` | user | Extra words for speech recognition, one per line, most important first (`auren vocab`, the panel's Vocabulary page) |
| `~/.local/state/auren/mascot.json` | mascot | Its place and size |
| `~/.local/state/auren/history.jsonl` | daemon | Every exchange (read by the bar plugin). Something said unprompted has `source: "proactive"`, an empty `transcript` and `proactive`, the list of what it was. A briefing asked for ("what's up") keeps its own `source` and has `proactive: ["briefing"]`. One had with memory on and `memory.extract` true also has `memory`: the generation it was had in, which extraction goes by |
| `~/.local/state/auren/memory/.proactive.json` | daemon | Only with memory on (Linux). What makes each unprompted thing said once: reminders fired (id and due time), job states last seen and when herdr was last polled, the battery warning and update already told, the last briefing, when the user was last seen, how many heartbeat remarks were said today (`heartbeat`: `day`, `said`), and what is waiting to be said. Mode 0600, written whole. A wipe removes it; deleting it is safe |
| `~/.local/state/auren/memory.extracted` | daemon (extraction) | `{"inode", "offset", "start", "hash"}`: how far `history.jsonl` has been read for memories (the sha256 of the last line read, from `start` to `offset`; another inode or hash reads from 0). Written after every round, whether or not anything was saved |
| `~/.local/state/auren/memory.imported` | `auren memory import history` | `{"history": {"at", "head", "before"}}`: how far the history import got (a byte offset into `history.jsonl`, and 16-hex sha256 prefixes of its first line and of the line ending at `at`; either one differing starts from 0). Kept apart from `memory.extracted`. Written under the memory lock only after a batch the user said yes to, with memory on in the generation the import began in; never moved back. A wipe removes it |
| `~/.local/state/auren/daemon.log` | daemon | Log |
| `~/.local/state/auren/phone/` | daemon, `auren phone` | Paired phones (token hashes), the open pairing, the phone's inbox ([phone.md](phone.md#files)) |
| `~/.local/state/auren/herdr-jobs.json` | tools | herdr tabs Auren created |
| `~/.local/state/auren/jobs/*.log` | tools | Output of commands run without herdr |
| `~/.cache/auren/profile-static.json` | profile | Cached machine facts |
| `~/.cache/huggingface/hub/` (`models--gradium--phonon-*`) | `auren voice-model` | The voice model (Phonon 31m) and its voices, at the revisions `ptts` pins |
| `~/.local/share/auren/{venv,mascot,bar-plugin,bin}/` | `install.sh` | The installed program (for the package, `auren setup` links `bin/`, `mascot/` and `bar-plugin/` to `/usr`) |
| `~/.local/share/auren/install.json` | `install.sh`, `auren setup` | What's installed: version, commit, branch, tag (if HEAD has an exact tag), remote, source, mode (`install`, `dev`, or `package`), dirty, committed, installed_at |
| `~/.local/share/auren/setup.json` | `auren setup` | That setup finished: mode (`install` or `package`), version, at |
| `~/.config/systemd/user/auren{,-mascot}.service.d/auren-xdg.conf` | `auren setup` | Custom XDG folders, for the package's services |
| `~/.local/state/auren/package-suggested` | `auren update` | That the Arch package was suggested once, after an `install.sh` install updated itself |
| `~/.cache/auren/source/` | `auren update` | Auren's own clone of the repo, what updates install from |
| `$XDG_RUNTIME_DIR/auren/update.json` | `auren update` | The last check or update: `state` (current, available, updating, done, failed, error, unknown), `channel` (`releases`), `installed`, `step`, `message`, `latest` (commit, short, date, subject, release tag, name, url), `commits`, `count`, `checked_at`, `started_at`, `finished_at`, `note`, `log` (read by the bar plugin) |
| `~/.local/state/auren/update.log` | `auren update` | The last update's steps and install output |
| `~/.config/auren/panel.json` | bar plugin, the Mac's Auren window | The panel's own settings (`notifyUpdates`) |
| `~/.local/state/auren/permissions-restart.json` | daemon (macOS) | What it last restarted itself for, to turn on a permission: `{"for": [names], "at": time}`. One restart per permission allowed; removed once it's on |

## Phone remote

The phone talks to the daemon over HTTPS and a secure WebSocket on the Tailscale address or a private
LAN address, pinned to the PC's self-signed certificate, with a device token; the protocol is in
[phone.md](phone.md#protocol-api-v1). A phone sets the PC's voice with `{"type":"voice.set","id":…,"name":"Hugh"}`
(ack `ok` or `error: …`), the same setting as `voice-name`, and reads it back as `voiceName` in the state.

## English-only replies

Auren always replies and synthesizes speech in English. The language selector, CLI flags
`--language` and `--male`, socket command `language`, and state/status field `language` have been
removed. Loading or saving settings removes the old top-level `language` key from `config.toml`,
keeping the other settings and their comments. Legacy `settings.json` migration ignores that key
and keeps the original file as `settings.json.bak`.
