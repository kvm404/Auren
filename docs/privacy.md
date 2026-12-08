# Privacy

Auren controls your signed-in desktop session. The microphone service and selected model provider
receive data as described below. Auren has no separate telemetry or analytics service.

## What leaves the laptop

| Destination | Data |
|---|---|
| AssemblyAI | Microphone audio while listening, plus up to 100 vocabulary terms drawn from built-ins, your custom words, bookmarks, app names, and project names |
| Claude Code or Codex's model provider | Your transcript or typed request, conversation context, a compact machine profile, personal instructions, routines, and results of tools the model calls |
| Claude Code or Codex's model provider, with memory on | The core of what Auren remembers (`core.md`, up to about 500 tokens) in every conversation, and what `memory_search` returns when the model looks something up (saved facts and redacted past exchanges). A saved secret's value is sent only when the model fetches it with `memory_secret` for a task, such as typing a Wi-Fi password into a page |
| Claude Haiku, for the briefing, with memory and `proactive.briefing` on | One separate request per briefing, outside the conversation, with no tools or MCP servers: the greeting, `core.md`, reminders and open loops due today, herdr job news, and machine problems (a low battery, an update ready, user services that failed). Nothing goes to Codex: when Claude fails or is at its limit, or the brain is on Codex, Auren builds a plain briefing itself and sends nothing. Anything holding a saved secret's value is left out, a job or failed service's name included. Spoken reminders and alerts are written by Auren itself and send nothing |
| Claude Haiku, for the heartbeat, with memory and `proactive.heartbeat` on (off by default) | One separate request every `proactive.heartbeat_minutes` (30) while Auren is free to speak, outside the conversation: the time, `core.md`, the open loops in `loops.md`, the recent job, battery and update events, and the remarks already made today. Nothing goes to Codex: when Claude fails or is at its limit, or the brain is on Codex, that beat is skipped and nothing is said. Anything holding a saved secret's value is left out. No call is made once `proactive.daily_cap` remarks were heard that day |
| Claude Code's model provider (Haiku) only, with memory on and `memory.extract` true | Extraction: after 5 quiet minutes and before a fresh conversation, a separate one-off call with no tools, no MCP servers and none of your Claude settings gets the new exchanges since the last one (what you said and what Auren replied, up to 30 at a time; a whole exchange is left out if any of it holds or speaks of a secret or holds a credential such as a token) and up to 200 of the facts saved now (secrets never). It is never sent to Codex: on a Claude usage limit extraction waits for the next time |
| Selected model provider, when screen tools are used | Requested screenshots, including visible app and browser content |
| Claude Code's model provider, for the full-access send judge | The last six conversation lines, the proposed message and destination, and a screenshot for a screen-based send |
| GitHub | Release checks and source downloads; authentication uses `GH_TOKEN`, `GITHUB_TOKEN`, or an existing `gh` login when available. Browser setup downloads the Open Browser Use release from github.com/iFurySt/open-browser-use. The phone app asks api.github.com for the latest release when it opens (at most every 6 hours) and downloads its APK from there when you tap Update; these requests carry no account or pairing data |
| Voice model host (Hugging Face) | The Phonon model and voices download during setup or `auren voice-model`; the daemon then loads them from the cache without going online |
| Your paired phone, over Tailscale or the local Wi-Fi (TLS pinned to the PC's certificate) | Auren's state (transcripts, replies, questions), phone turns' replies, and what `send_to_phone` sends (text, links, images, files). Phone audio goes from the phone through the PC to AssemblyAI, like the PC's microphone |

Browser actions use your real logged-in browser through Open Browser Use. Normal site requests,
downloads, and actions therefore use that browser's session. Coding tasks handed to herdr agents
follow those agents' own provider and permission settings.

Speech synthesis runs locally. Audio is streamed from PipeWire to AssemblyAI; the main runtime does
not save microphone recordings.

The machine profile can contain your username, hostname, project paths, installed applications,
aliases, key bindings, open-window titles, and coding-agent context. Common secret patterns are
redacted from profile output. Redaction is not a guarantee that arbitrary tool output, screenshots,
page content, or personal instructions contain no sensitive information.

Provider retention and training policies depend on your accounts and their terms. Auren does not
set a provider-side retention policy.

## Local storage and removal

Paths follow the XDG base directories. These defaults apply unless you override them:

| Path | Stored data |
|---|---|
| `~/.config/auren/` | API key file, settings, vocabulary, instructions, routines, and UI preferences |
| `~/.local/state/auren/history.jsonl` | Transcripts, replies, tool names, timings, and brain used |
| `~/.local/state/auren/memory/` | What Auren remembers about you, as Markdown you can read and edit: `core.md`, `prefs.md`, `loops.md`, `people/`, `projects/`, `secrets.md` (mode 0600), and `index.sqlite`, a search index over those files and `history.jsonl` that can be deleted at any time and is rebuilt. Next to the folder: `memory.tombstones` (salted hashes of every secret value saved, 0600), `memory.lock`, `memory.gen` (a counter moved on when memory is turned on or off or wiped), `memory.extracted` (how far extraction has read `history.jsonl`: an offset with the file's inode and a hash of the last line read, so a new or rewritten history is read from the start) and `memory.imported` (how far `auren memory import history` got, kept apart from extraction's: a byte offset into `history.jsonl` and hashes of its first line and of the line before that offset) |
| `~/.local/state/auren/daemon.log` | Activity, failures, questions, and diagnostic details |
| `~/.local/state/auren/jobs/` | Shell job output |
| `~/.local/state/auren/herdr-jobs.json` | Jobs Auren created in herdr |
| `~/.local/state/auren/update.log` | The most recent update's installation output |
| `~/.local/state/auren/phone/` | Paired phones (names, token hashes), the phone inbox, copies of files sent to the phone (newest 200), and the phone server's self-signed certificate and private key |
| `~/.cache/auren/profile-static.json` | Cached machine profile |
| `~/.cache/auren/source/` | The updater's source checkout |
| `$XDG_RUNTIME_DIR/auren/` | Current state, captions, confirmations in process memory, sockets, and brain working files |

### Memory

Memory is on by default on Linux and not available on macOS yet. Auren saves a fact when you ask it to
("remember that I use Zen for work") and looks things up when it needs them. With `memory.extract` on
(the default) it also picks things up on its own: after 5 quiet minutes, and before a fresh conversation
(a long one restarting, or "forget everything"), a one-off Haiku call (Claude only, never Codex) reads the
exchanges had since the last time and answers with changes (add, update, replace, close, mentioned) that
code checks and applies; the model writes no file. It never saves a secret, nothing that holds or looks
like one, and nothing the model labels sensitive (health, money and the like) unless you said "remember"
in the exchange it came from; it never changes or closes a pinned fact. Every change must name the
exchanges it came from. Only exchanges had with memory on and `memory.extract` true, since memory was last
turned on or wiped, are read (their `memory` field in `history.jsonl`): what is said while `memory.extract`
is off is never looked over, even after it is turned back on. Turning it off doesn't stop ageing. How far
it got is `memory.extracted`. The log never holds what the model answered or printed, only lengths and
the kind of error. A wipe also stops a running extraction and drops what it hadn't read yet. Each fact it saves is marked
`auto` and listed on the panel's Memory page with a delete button. A fact in `core.md` unused for 90 days
leaves the prompt and stays in the file and in search; using it again (search returning it, or extraction
seeing it mentioned) brings it back. Pinned facts never age. `secrets.md` is never indexed, never searched and never put in the
prompt, and a secret is saved exactly as given (spaces, quotes and all). Past exchanges that mention
passwords, PINs, keys, codes or tokens are left out of the index. Nothing that holds a secret's value,
whatever its case, is indexed, searched, put in the prompt or said back when a fact is saved: not a past
exchange, not a fact (copied into `core.md`, say) and not a file's name (a project named after a
password). A secret saved now is found as it is anywhere, inside a longer word too, whatever its length
(`!@#`, `739` in `7390`); as words, runs of letters and digits with anything else a boundary, so
`entry=739`, `739/740` and `sticker=purple-otter-42` hold 739 and purple-otter-42; and in its file-name
form (`Café Door` is `caf-door`), cut to 60 characters as a long name's file is. That includes the values of secrets since forgotten or changed: each
value saved (one written into `secrets.md` by hand too, before any change to the files, a search or a
wipe) is kept as salted SHA-256 hashes, of its words and of the value as it is, in `memory.tombstones`,
next to the memory folder (mode 0600), so the conversation where you said an old password stays out of
search.

**Limitation:** a forgotten or changed secret is found again only as whole words or whole pieces (with up
to two characters more on either end, such as punctuation): inside a longer word, `xxxpurple-otter-42xxx`,
it isn't, since a hash can't be looked for inside a word. While the secret is saved, it is. The
arguments of memory tools, their errors and what `memory_secret` returns are not written to `daemon.log`,
`auren chat` doesn't show a secret's arguments, and `history.jsonl` records only the tools' names.

**Limitation:** a memory tool call is matched to its request by the conversation it comes from, not by
the request itself. A call the model sent before a wipe or a switch, delayed so long that it reaches Auren
only after the next request has begun, goes by that request's memory state: a fact it saves can come back
after the wipe. Auren's MCP server doesn't carry the generation its brain was started with yet.

**Limitation:** what you say and what Auren replies is written as it is, as before memory, to
`daemon.log` and `history.jsonl`. If you dictate a password ("remember my door code is 739"), it is in
those two files, even though memory keeps it out of search and the prompt.

- **Imports:** `auren memory import history` reads `history.jsonl`, and `auren memory import obsidian
  [vault]` reads the notes you pick from an Obsidian vault (by folder or tag; with no vault named, the
  one Obsidian has open, from its `obsidian.json`). They use the same one-off Haiku call as extraction
  (Claude only, never Codex), so the exchanges and notes you import are sent to it, with the facts saved
  now; past exchanges that hold or speak of a secret are never sent, and neither is a note line that
  holds a saved secret's value or looks like a password, PIN, key or token. They work in batches, and
  show each batch's new facts before saving any: only "yes" (or "y") saves that batch, and anything else
  stops with nothing of it saved. `--preview` shows them all and writes nothing (it still makes the
  call). An import only adds facts: it never changes, replaces or closes one saved since, and what
  extraction leaves out (secrets, health and money without "remember") it leaves out too. Nothing that
  holds a saved secret's value (a forgotten one's too) or looks like a secret is saved or shown, nothing
  is ever saved to `secrets.md`, and a fact already saved isn't saved twice. Notes whose name, or tags
  that, say they hold secrets (`passwords.md`) or hold a secret's value are skipped and not listed. The
  history import can be stopped and run again: `memory.imported` records how far it got, and is written
  only after a batch you said yes to; extraction's `memory.extracted` is never moved. A wipe deletes it, and
  a wipe or turning memory off while an import asks saves nothing. With memory off, both commands say
  so and read, send and write nothing.

- **Off:** say "turn off your memory" (or `auren memory off`, or `memory.enabled = false`). Nothing is read
  or written in the memory folder or next to it, and the prompt and tools are what they were without
  memory; with no memory saved yet (no fact, `memory.lock` alone doesn't count), turning it off writes `config.toml`
  alone. A `config.toml` that can't
  be read, isn't valid TOML, has a `memory` that isn't a table, or a `memory.enabled` that isn't `true` or
  `false` (`1` and `"true"` included) is memory off too, until it's fixed (logged once). `auren memory
  on|off` during an answer writes `config.toml` at once, as `auren config set` does, and the last write
  wins; Claude restarts after that answer. The files
  stay; "turn your memory back on" uses them again. Either way Claude restarts with a fresh conversation,
  after the answer in progress and before anything asked after it. The switch holds for every Auren
  process: an `auren chat` already open, or the daemon after `memory.enabled` was changed by hand, starts
  its Claude again before its next answer, and a memory tool call already on its way finds memory off and
  does nothing.
- **Wipe:** say "wipe your memory". Auren asks first, at every approval level, and only your "yes" as the
  next thing you say deletes the `~/.local/state/auren/memory/` folder (the index too); anything else
  cancels it. It keeps `memory.tombstones` (so old secrets stay out of search) and does not delete
  `history.jsonl`. A wipe you confirm while memory is off may write `memory.lock`, `memory.gen` and
  `memory.tombstones` (the hashes of secrets written into `secrets.md` by hand) next to the folder. The index is kept with SQLite's
  secure delete, so what is taken out of it (an exchange found to hold a secret later) is overwritten on
  disk, not only unlisted. You can also delete the folder yourself, or edit or delete any of its files; the index follows the files.

With memory on, Auren can also speak first (Linux only): a reminder you set, a finished agent job, a low
battery, an update, a short briefing, and, if you turn on `proactive.heartbeat`, a remark of its own now
and then (at most `proactive.daily_cap` a day). To do that it checks every 45 seconds whether the screen is
locked, whether notifications are muted, whether a window is fullscreen and whether another app is using
the microphone. Those checks stay on the PC. What it has already said is kept in `.proactive.json` in the
memory folder, with how many heartbeat remarks were heard today; job names in its keys are hashed, and a
job name that holds a saved secret's value isn't written there at all. A reminder, alert or briefing that
would say a saved secret's value is said plainly instead, and a heartbeat remark that would is dropped.
What Auren says first joins the conversation: it is kept in `history.jsonl`, and the brain is told it with
your next message, as it is told its own replies. Turn it off with `proactive.briefing = false` and
`proactive.interrupts = false` (the heartbeat is off unless you set `proactive.heartbeat = true`); with
memory off, none of it runs and nothing is sent.

History and daemon/job logs have **no automatic expiry or rotation**. The panel reads recent history
to show the last exchange and daily counts. `auren-ctl forget` resets model conversation and pending
confirmations; it does not delete history, logs, routines, settings, or text already typed into an app.

To remove Auren's retained conversation and machine data, stop Auren and its mascot first, then delete
`~/.local/state/auren/` and `~/.cache/auren/`. Removing `~/.config/auren/` also deletes your API key,
routines, and settings. Stop any active update before removing its cache or runtime files. Delete the
runtime folder only after Auren, its mascot, and any updater have stopped.

The phone app keeps the PC's addresses and certificate fingerprint, its token, the inbox it has synced and downloaded files in its own
private storage; uninstalling the app or `auren phone revoke` removes its access.

Claude requests use `--no-session-persistence`; Codex requests use `--ephemeral`. These flags do not
remove Auren's own history files or control provider-side retention. Browser history, downloads,
clipboard-manager history, herdr sessions, and logs kept by other software are outside these folders.
