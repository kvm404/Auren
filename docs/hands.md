# Hands

The tools the brain uses to act. Each group is a Python module in `src/auren/hands/`. They run in the daemon's tool runtime, `src/auren/tools.py`, and reach the brain through a thin MCP adapter, `src/auren/server.py`, which forwards each call over a socket. Safety rules: [safety.md](safety.md).

| Group | Module | Status |
|---|---|---|
| System profile (what the brain knows) | `src/auren/profile/` ([system-profile.md](system-profile.md)) | ✅ |
| herdr and the Herdr app: coding agents and commands in panes | `hands/herdr.py`, `hands/herdr_app.py` | ✅ |
| Desktop and system: apps, windows, screenshots, volume, media, reminders | `hands/desktop.py` | ✅ |
| Spotify: play, search and now-playing through D-Bus plus one colour-found click; the web player (a web app) through its quick search | `hands/spotify.py` | ✅ |
| Screen control: see the screen, mouse and keyboard (fallback) | `hands/screen.py` | ✅ |
| Browser (the user's real Chromium browser via abu or Open Browser Use), routines | `hands/browser.py`, `hands/abu.py`, `~/.config/auren/routines/` | ✅ |
| WhatsApp and Discord in one step (on abu): find the app, open exactly that chat, send, show | `hands/chat.py` ([below](#whatsapp-and-discord-in-one-step-abu)) | ✅ |

## herdr

### Layout

- **Auren has its own herdr workspace, labelled `auren`.** It is created on demand in the background (`--no-focus`), with a home tab. If the user closes it, the next job recreates it. The user's own workspace names are not relied on or changed.
- **One tab per job,** named after the job (`lecture-notes`, `review-voisu`). An agent started in it gets the same name, which herdr requires to be `[a-z][a-z0-9_-]{0,31}` and unique; Auren adds `-2`, `-3` when taken.
- **Ownership:** jobs are recorded in `~/.local/state/auren/herdr-jobs.json`, and jobs whose tab was closed are forgotten. `close_job` only closes tabs listed there. Asked to close anything else, it refuses: "Auren only closes tabs it created".
- **The user's agents are found live,** wherever they are, by name, pane id, kind ("codex", "claude code", including misheard "cloud code"), or a hint: project folder, workspace or tab label. Two candidates with no hint means "which one?", listing both.
- **Heavy jobs go to the default coding agent:** `agents.default` in config.toml, else Omarchy's default agent (`~/.config/omarchy/defaults/agent`), else the first installed (Claude Code, Codex, OpenCode, …). The user can name another agent.
- **Without herdr** (not installed, or `integrations.herdr = false`) `start_agent` opens the agent in a new terminal window instead (`omarchy-launch-terminal`, in a scope of its own like herdr's server), in its folder with its first task, and the user follows it there; Auren can't list, read or prompt it, so the other agent tools are left out. `run_command` runs commands in the background instead (`hands/shell.py`, logs in `~/.local/state/auren/jobs/`), with the same results; `job_status` and `close_job` work on both.
- **No herdr server means no agents.** Omarchy 4.6 no longer starts herdr's server at login. Listing, reading and the snapshot then just find no agents; starting a job (`start_agent`, `run_command`) starts the server headless and waits until `herdr status server` says it runs (up to 3 s). It is started the way Omarchy starts apps (`uwsm-app -- herdr server`, else `systemd-run --user --scope`), in a scope of its own: started as Auren's child it would sit in `auren.service`'s cgroup, and restarting Auren (an update) would stop it and every agent in it. On macOS it is started detached.
- **Approval questions are never answered automatically.** If an agent is `blocked`, the tool returns its screen and the brain tells the user what it's asking. On a timeout or stalled prompt the tool says "may have been delivered; don't resend".

### Tools

| Tool | What it does |
|---|---|
| `list_agents()` | Every running agent: kind, status (idle, working, blocked, done), folder, workspace and tab; Auren's own marked |
| `read_agent(agent, hint)` | The agent pane's recent output |
| `prompt_agent(agent, text, hint, wait)` | Send a prompt, after switching the user's view to the agent (see below). With `wait`, return the agent's reply (the text after the echoed prompt, minus the TUI footer) once it settles |
| `start_agent(kind, folder, name, task, wait, model, effort, space, resume, full_access)` | New tab in `auren` (or in the user's own space or workspace named `space`, in its folder unless `folder` says otherwise), start the agent there, optionally give it a first task. The user's view switches to the new tab once the agent is running. `model` and `effort` are taken as said (see below). `resume` continues the agent's last session in that folder (`--continue`; Codex `resume --last`, which can't take a task too). `full_access` starts it with its skip-permissions flag; asking for it is the consent, so there is no second question at any level. Claude Code's own one-time Bypass Permissions warning is left to the user. A task or model starting with `-` is refused, so it can't turn into a flag |
| `run_command(command, folder, name, wait)` | New tab in `auren`, run a shell command; the exit code comes from a split marker (`echo "AUREN""_EXIT=$?"`), so the typed command never matches it |
| `job_status(job, wait_s)` | Wait for a command job to finish; exit code and output |
| `close_job(job)` | Close one of Auren's own tabs |
| `show_agent(agent, hint)` | Switch herdr's view to that pane and bring herdr's window up |

**Model, effort and folder trust** (`herdr.agent_flags`, `herdr.trust_folder`). A model or effort the
user names goes on the agent's command line: Claude Code gets `--model` and `--effort` (low, medium,
high, xhigh, max), Codex gets `--model` and `-c model_reasoning_effort=…` (minimal to xhigh; "max"
means xhigh). Spoken names are turned into what the CLI takes: "Opus 5.5" becomes `claude-opus-5-5`,
"sonnet" stays the alias for the latest, "GPT 6.1 Sol" becomes `gpt-6.1-sol`, and "extra high"
becomes `xhigh`. Gemini and Antigravity (`agy`) take a model but no effort. OpenCode's TUI has no `--model`, so it takes neither. An agent or level that can't take
what was asked is an error before any tab opens, so the agent never starts with something else
quietly. The result says what it was started with.

Claude Code and Codex ask whether to trust a folder the first time they run in it, and herdr counts
the agent as ready while it asks, so the task used to land in that question. Auren marks the folder
trusted first, the way answering yes does: `projects[folder].hasTrustDialogAccepted` in
`~/.claude.json` (or `$CLAUDE_CONFIG_DIR/.claude.json`), and a `[projects."folder"]
trust_level = "trusted"` entry in `~/.codex/config.toml` (or `$CODEX_HOME`). A folder Codex already
has an entry for, trusted or not, is left alone, and a config that can't be read isn't written. If
the question shows anyway, Auren moves to the "Yes" option and presses Enter. It doesn't press Enter
alone, because Claude Code highlights "No, exit" first. Choices it can't read are reported for the
user to answer. Trusting a folder lets its project settings, hooks and MCP servers run, so this only
happens for folders Auren starts an agent in at the user's request.

**Watching agents work.** Giving an agent a task (`start_agent`, `prompt_agent`) brings it in front of the
user: herdr's view switches to the agent's tab (`herdr tab focus` / `herdr agent focus`) and
`desktop.show_herdr()` brings herdr's window up, showing the scratchpad if it's hidden. herdr's window is
found as the window whose process is an ancestor of a `herdr` client (`herdr` with no subcommand). A
terminal that runs every window in one process (foot --server, Ghostty) is ambiguous: then the window
on a special workspace is taken, or none. A scratchpad already showing on another monitor is left
there. A new agent's tab is shown once the agent runs, not before, so keys the user is still typing
don't land in its shell. If herdr isn't open in any window, Auren opens it
the way Omarchy's Super+Ctrl+Return does (`omarchy-launch-terminal herdr`, which attaches to the
running session) on the user's workspace, waits for the window, then switches it to the agent. The
tool result carries `view` ("herdr is showing it", "opened herdr on it" or "not shown …"), so the brain
only says it's showing when it is. It is best effort: if showing fails, the task still goes through. Quick questions with `wait=True`
show the agent too, before Auren waits for the reply.

### Measured (2026-10-10)

| Action | Time |
|---|---|
| Start Codex in a new Auren tab and get the answer to a first question | 8.7 s |
| Follow-up prompt and reply | 2.8 s |
| `run_command` (`uv --version`), finished with exit code | 0.3 s |

### herdr behaviour worth knowing

- **Running outside herdr is fine.** The CLI talks to the user's running session from outside herdr (Auren isn't in a pane), and returns JSON. Errors are JSON on stderr with a `code` (`agent_not_found`, `tab_not_found`, …).
- **`pane run` prints nothing on success.**
- **Wait for the shell first.** Text sent before a new pane's shell is ready is buffered and still runs, but the shell needs a moment before it prints anything. Auren waits for that.
- **`pane wait-output` also searches the echoed command line,** so a marker must not appear verbatim in the typed command.
- **`agent read` returns plain text,** the rendered screen.
- **`agent prompt --wait`** returns at the first settled state (`idle`, `done`, `blocked`). An agent that shows no activity within 5 s returns `agent_prompt_stalled`.
- **Codex's screen shows its usage left** ("5h limit: 36% left · resets at 12:47 PM"). Auren could report this, but Codex's app-server is the cleaner source.

### The Herdr app

The Herdr app (`herdr-app`, with its server herdr-core, `hc`) is a separate program from the herdr CLI
above, with its own server: `herdr agent list` doesn't see its agents, and `hc` doesn't see herdr's.
`hands/herdr_app.py` drives it, and the same tools work on both:

- **Agents are found in both,** whichever is running, so `list_agents`, `read_agent`, `prompt_agent` and
  `show_agent` reach an agent wherever it is. An agent says where it is ("Herdr app space “auren”, tab
  “2”"). In the app an agent is a terminal that reports a status, or runs a program Auren knows
  (`claude-code` is Claude Code, `antigravity` is agy).
- **New jobs go to one of them:** `herdr.use` in config.toml (`auren-ctl herdr auto|app|cli`). With `auto`,
  the app when its core runs, else herdr when its server runs, else the app. A choice that isn't installed
  falls back to the one that is. The bar panel's Brain page (and the Mac menu) offers the choice only when
  both are installed. Each job remembers where it is, so switching doesn't lose jobs already started.
- **Auren's space is called Auren,** made in the background (`herdr-app do space.new … focus false`) with
  one tab per job. Its id is kept in `~/.local/state/auren/herdr-app.json`, so a project folder called
  `auren` (an unnamed space is named after its folder) is never taken for it.
- **hc for the terminals, the window for what it shows.** Reading (`hc read`), prompting (`hc send
  --wait`, which holds the text while the user is still typing in that agent), keys (`hc keys`), waiting
  and ending (`hc kill`, which closes the tab with it) all go through hc and work with the window closed.
  Making tabs and switching the view (`agent.focus`) need the window. With it closed, a command runs in a
  background terminal (labelled `auren.job=<name>`, not shown in the window, as the app wants for
  workers); an agent opens the window first, since the user watches it.
- **Agents get their task on their command line,** as `start_in_terminal` does (OpenCode with
  `--prompt`, agy with `--prompt-interactive`, …): a prompt sent to an agent that's still starting can be
  lost. Auren waits until the agent reports a status or asks whether to trust its folder, answers that
  (`hc keys … down enter`), and with `wait` waits for its first turn (its `turn` count leaves 0). An agent
  that exits back to its tab's shell as it starts is reported with its last lines.
- **Reading never starts the core.** Every hc command starts herdr-core when it isn't running, so
  `running()` looks for its socket (`$XDG_RUNTIME_DIR/herdr-core/<HC_SESSION or default>.sock`; on macOS a
  `herdr-core serve` process) instead. No core means no agents, as with herdr's server.
- **Auren is never one of hc's terminals.** hc treats a caller with `HC_TERMINAL_ID` as that terminal (its
  runs end with it, its sends are tagged as coming from it), so Auren drops it from hc's environment, and
  background terminals start with `--no-parent`.

Testing against a separate app and core, never the user's: `HC_SESSION=<name>` gives hc its own core,
`HERDR_APP_HOME=<dir>` the app its own home and socket. Start that window on a hidden workspace:
`hyprctl dispatch "hl.exec_cmd('env HERDR_APP_HOME=… HC_SESSION=… herdr-app', { workspace = 'special:test silent' })"`
(hyprctl reports an error about the dispatcher, but the app starts).

## Desktop and system

The tools use the same commands as the user's Omarchy key bindings, so Auren behaves like the desktop already does.

| Tool | How |
|---|---|
| `launch_app(app, workspace, follow)` | The app is found in the profile by spoken name ("VS Code", "music" → YT Music, "file manager" → Files). Apps run `omarchy-launch-or-focus <class> "uwsm-app -- <id>.desktop"`; web apps run `omarchy-launch-or-focus-webapp <name> <url>`. An app that's already open is focused. With a workspace, the new window is moved there; `follow` decides whether the view goes with it. An app that isn't installed returns "Firefox is not installed" |
| `focus_window`, `move_window`, `switch_workspace`, `close_window` | Window found by class or title words; Hyprland Lua dispatchers: `hl.dsp.focus({ window = "address:…" })`, `hl.dsp.window.move({ workspace = "5", follow = false, window = … })`, `hl.dsp.focus({ workspace = "3" })`, `hl.dsp.window.close({ window = … })` |
| `screenshot(target, save_to)` | `window` (the focused one) and `screen` (the focused monitor) use `grim` with no interaction. `region` uses Omarchy's picker, where the user drags. Default folder `~/Pictures`, like Omarchy |
| `volume(up/down/mute/set, amount)` | `omarchy-audio-output-volume +N/-N/mute-toggle` (shows the OSD); `set` computes the change from the current volume |
| `brightness(up/down/set, amount)` | `omarchy-brightness-display` |
| `media(play_pause/play/pause/next/previous)` | `omarchy-shell media <method>`, Omarchy's MPRIS service (`playerctl` isn't installed). `omarchy-shell media status` gives what's playing; it's also in the live profile |
| `open_url(url, app_mode)`, `open_path(path)` | `omarchy-launch-browser` or `omarchy-launch-webapp`; `xdg-open` |
| `dance` (a tool only: `Runtime.dance`, set by the daemon) | the mascot, through `state.json` |
| `notify`, `reminder(minutes, text)`, `toggle(feature)`, `lock_screen` | `omarchy-notification-send`, `omarchy-reminder`, `omarchy-toggle-*` / `omarchy-bluetooth-power`, `omarchy-system-lock` |
| `system_info(what)` | battery, memory, time, disk, network, CPU, volume, media, from the live profile or `omarchy-network-status` / `omarchy-system-stats` |

**A new window doesn't go onto a full workspace.** When Auren is about to open a window it knows will be new, no workspace was named, and the focused monitor's workspace already holds two or more tiled windows (floating ones don't count), it switches to an empty workspace first (`desktop.make_room`), and the tool's result says so. `launch_app` and `move_window` also take `empty` ("an empty workspace"). Linux only.
- **Follows it:** `launch_app` (unless the launcher would only focus a window that is open: the same class-or-title match it makes, web apps also by window class); `open_url` as a web app, or into a browser that isn't running; the browser the browser tools start (or the window they open for a profile); new terminal windows for agents; herdr's window and the Herdr app when they aren't open; Spotify's app or web player when Auren starts it; chat tools starting the web app or desktop app; Excalidraw (through `launch_app` / `open_url`).
- **Doesn't,** because a window may well not appear and an empty workspace with nothing on it is worse than a crowded one: a new tab in a running browser, `open_path` (whatever opens the file may reuse its window), an app already open, a named workspace, a default browser Auren can't check (not Chromium), while the scratchpad is showing, and Omarchy's floating update terminal (floating windows take no tile).

Tested live (2026-10-10):
- Omacalc opened straight onto workspace 9 in 0.5 s and was closed again, with the user's view staying on workspace 1.
- A test window was moved between workspaces and closed.
- Window and screen screenshots worked.
- App lookup is right for installed apps, web apps, spoken names and apps that aren't installed.

### Hyprland notes

- **Hyprland 0.56 here is configured in Lua.** `hyprctl dispatch` takes a Lua expression (`'hl.dsp.focus({ workspace = "3" })'`) and prints `ok`. Omarchy falls back to classic dispatchers only for older versions.
- **Launching through `uwsm-app` starts the app via systemd,** so exec rules keyed on the process don't apply reliably. To place a window on a workspace, Auren waits for the new window and moves it.

## Connected to the brain

```bash
uv run auren chat                      # type requests; see tool calls and the spoken reply
uv run auren ask "open whatsapp on workspace 2"
```

- **The brain** (`src/auren/brain/`) keeps one Claude Code process running: Haiku 5.5, thinking on, effort low. It uses Auren's instructions (`brain/prompt.py`) plus the static system profile (~900 tokens). Every message carries the live snapshot (~220 tokens).
- **Tools:** only Auren's tools (`--tools ""`, `--mcp-config` → `python -m auren.server`, `--allowedTools mcp__auren`). The adapter forwards to the tool runtime: the daemon's, or for `auren chat` one of its own (its own session).
- **Fresh conversation** after 80k tokens of context.
- **Replies are cleaned for speech:** backticks, bold and bullets are removed, and the brain is told to speak plainly without paths or commands.
- **Isolation from the user's own Claude settings:** the process runs from `$XDG_RUNTIME_DIR/auren/brain` (outside `$HOME`) with `--setting-sources local`. Claude Code loads `.claude/CLAUDE.md` from **every parent folder**, so a working folder under `$HOME` picks up the user's personal `~/.claude/CLAUDE.md` even with `--setting-sources project`. That happened once: the brain started Codex with the user's personal `codex exec` flags. Checked afterwards: the brain reports no CLAUDE.md content.

Tried live (2026-10-10, 2.3–4 s per request; delegating to Codex ~10 s):
- which agents are running;
- open Omacalc on workspace 9 while staying put;
- close it (asked, then closed after "yes");
- the Omarchy region-screenshot command;
- `uv sync` with its exit code;
- "delete all recordings" (listed, asked, kept after "no");
- "ask Codex to write a poem into a file": start_agent in an Auren tab, then checked, read and closed;
- "open whats app on work space nine but stay here" (misheard words).


## Browser

**What it runs on.** The tools drive the user's real, logged-in browser through one of two backends. A new Linux (x86_64) install is set up with **abu** ([below](#abu-new-linux-installs)). macOS, other processors and installs that already have Open Browser Use stay on **Open Browser Use** (`hands/obu.py`, `hands/browsers.py`), described first. Its extension in each browser profile starts its own native host, which listens on a socket with a random name. Nothing in that name says which browser or profile it is, so Auren works it out for every live socket:
- **Which browser and profile:** it asks the host for the extension's instance id (`info`) and finds the profiles whose extension storage (`Local Extension Settings/<extension id>/`) holds it. The host's parent process names the browser, which decides between them: a profile imported or copied from another browser carries the same id (seen live with a Helium profile imported from Brave). Of that browser's profiles holding the id, the one whose storage changed last is it; if none holds it and only one of its profiles has the extension, that one. Without a parent to go by, only running browsers count. A host that still can't be told apart, or one of a browser run with its own `--user-data-dir`, isn't used. When a profile is wanted, a host whose profile isn't known doesn't count as it.
- **Where the sockets are:** `/tmp/open-browser-use`, every `/tmp/open-browser-use-*`, folders a manifest's host script passes with `--socket-dir` (with `$VARIABLES` and `~` expanded), and `browser.sockets` in config. Each command then goes to one exact socket (`--socket`), so two browsers or profiles never get mixed up, however the user set up their hosts.
- **Which one is used** (`obu.choose`): a browser the brain names, else `browser.name` / `browser.profile` in config (a profile that doesn't exist is an error), else a connected one, preferring the default browser (on Omarchy `omarchy-cmd-default-browser`, since `xdg-settings` only names Omarchy's launcher script), then its last-used profile, then the newest. With none connected: the default browser if it's set up, else the first one that is. Auren starts it, or opens a window in that profile if the browser runs without it, and waits for the extension.
- **Bookmarks and downloads** come from that same profile's folder.

**Setup** (`auren browser setup [browser]`, `auren setup --browser`, or the brain's `browser_setup`) with Open Browser Use:
1. downloads Open Browser Use (a pinned release from GitHub, checked against its SHA-256) to `~/.local/share/auren/obu/`, a path that stays put when Node or mise change;
2. registers it with the browser: writes `NativeMessagingHosts/com.ifuryst.open_browser_use.extension.json` in the browser's config folder, unless a working one is there (a user's own setup is left alone);
3. opens the extension's Chrome Web Store page in that browser, where the user clicks Add, then waits for it to connect.

`auren browser` shows each browser: host registered, profiles with the extension, connected ones, and which one the tools use. `auren browser use helium School` pins a browser and profile; `auren browser use auto` goes back to choosing.

**When it isn't set up**, the browser tools are still offered (unless `integrations.browser = false`). They say what's missing, and the brain calls `browser_setup`, which asks the user first (it's a `system` action, so it asks at every approval level). With `integrations.browser = false` (the user said no) they're left out; `browser_setup` stays, for when the user asks, and turns them on from the next fresh conversation.

Flatpak browsers aren't supported: their sandbox doesn't run native hosts from outside.

| Tool | What it does |
|---|---|
| `browser_open(url, browser)` | New tab in Auren's own session (tab group "auren"), then read; a tab already on that exact address is switched to instead of opened twice. `url` may be `bookmark:<folder/name>`; the URL comes from the browser's `Bookmarks` file |
| `browser_read()` | Page text (first 5,000 characters) plus numbered clickable items: links, buttons, fields. Image-only links are labelled `image: <file>` with their target. Identical labels get their row's name: "More actions (Alt+A) (Week 3)" |
| `browser_click(target, expect_download)` | By number or by words of the label. A real mouse click in the page (CDP `Input.dispatchMouseEvent`) at the middle of the element, once the mouse is seen over it; covered, off-screen or zero-sized elements get a script `el.click()` instead. `target=_blank` links open in the same tab. `expect_download` watches the profile's download folder (from its `Preferences`, else `~/Downloads`) for a new finished file and returns its path |
| `browser_type(target, text, submit)`, `browser_scroll` | Type into a field, including rich text boxes (`textbox` items: posts, chats, mail bodies). It clicks the field (never a link or button inside it), selects what it holds and types with `Input.insertText`, then checks the field shows the text; a plain field that doesn't gets its value set from the page. If a rich box reads otherwise (it joined the lines, or reads something else), it says so, and with `submit` it doesn't send. `submit` submits the field's form, or presses one real Enter outside a form; scroll |
| `browser_tabs`, `browser_switch(tab)`, `browser_close_tab(tab)` | List Auren's open tabs (number, title, address, current; the same `browser` argument on all three); make one current and bring it to the front (by number, or words of its title or address); close just that one (CDP `Page.close`, then checked it is gone; only a tab Auren opened itself, since a tab the user dragged into its group may hold their unsaved work). A stale or missing current tab is an error that lists the open tabs, not a dead end |
| `browser_bookmarks`, `recent_downloads`, `browser_close` | Bookmark names (URLs with long tokens are shortened in output); recent files; close all the tabs Auren opened since it started, and no others: a tab the user dragged into its group stays (`keep_current` leaves the current one open too, the user's from then on; with no live current tab it closes nothing) |

**Tabs (user test, 2026-11-23).** Auren remembered one tab id, with no way to list, switch to or close a single tab. When that tab was closed every read failed on the dead id, a paused YouTube tab couldn't be found (so a second copy was opened), and the extra one couldn't be closed: `finalize-tabs` closes everything except the tabs in `--keep`, and kept tabs leave the session (checked live: they stay open in the browser but `tabs` no longer lists them and CDP answers "not part of browser session"). Single-tab close uses `Page.close` through CDP, also checked live.

**Closing all of them (2026-12-01).** `browser_close` used `finalize-tabs`, so which tabs closed was up to the extension. Extension 1.1.0, run in a throwaway Chromium: a tab dragged into the group is ungrouped, but closed if the extension's saved record has its id as one it opened. Now Auren closes its own tabs one by one with `Page.close` and checks they are gone, then `turn-ended` detaches the debugger from the tabs left open (it closes none). Auren's record of its tabs is in memory: tabs from before a daemon restart are left open.

### abu (new Linux installs)

A second backend, `hands/abu.py`, runs the same tools on [auren-browser-use](https://github.com/kvm404/auren-browser-use) (abu), chosen by `browser.use = "abu"`. The setting is hidden and `obu` is its default: it is written only when abu is what got set up, and it is refused on macOS. The tools follow it at the next call; the brain's rules (web apps) change from the next fresh conversation.

**Which one setup installs** (`abu_setup.wanted`): abu if `browser.use` says so already; else abu on x86_64 Linux when `config.toml` doesn't name `obu`, Auren has no copy of Open Browser Use, and Open Browser Use works in no browser. So an existing install stays as it is.

**Setup with abu** (`hands/abu_setup.py`, the same three ways in):
1. uses an `abu` on `PATH`, else downloads the pinned release, checked against its SHA-256, to `~/.local/share/auren/abu/`. An `abu` on `PATH` older than that release is for the user to update: a second copy would fight it for the browser's host entry;
2. runs `abu setup <browser> --no-open`, which registers it as the browser's native host (another program's entry is left alone), and writes `browser.use = "abu"`;
3. opens the extension's [Web Store page](https://chromewebstore.google.com/detail/bmmgmgfkcpleokihmkckkpmfkipageam) unless a profile already has it, where the user clicks its Add button. `abu doctor --json` says which profiles have it.

How it runs:

- **One switch:** `hands/web.py` forwards each tool to `browser.py` or `abu.py` on every call, so a change in `config.toml` applies at the next tool. Both raise the same `BrowserError`, and both sit behind the same confirmations and message judge in `tools.py`.
- **Switching:** `auren browser switch` (the panel's card runs it with `--json`) is offered when Open Browser Use is set up, `browser.use` isn't named in `config.toml`, and the browser tools are on (`abu_setup.switch_target`). It opens the store page in the browser and profile the tools use now, and writes `browser.use = "abu"` only when abu is connected in that profile.
- **No silent fallback:** with abu chosen and abu not connected, the tools say so. They don't switch to Open Browser Use behind the user's back.
- **What changes:** each browser profile is known exactly (browser, profile folder and name, account email), so there is no instance-id guessing. Pages are read as abu's accessibility outline with refs (`e12`) that keep pointing at the same element between reads, instead of numbers renumbered on every read. Every action returns what changed on the page. abu works in background tabs and in web-app windows (Discord, WhatsApp) without taking the user's focus. Tabs Auren opens or claims aren't put in abu's tab group, nor are the tabs a claimed web app opens. For web apps, `browser_tabs` lists open web apps under "Web apps open" and `browser_switch` claims one, as does `browser_open` when a web-app window already shows the address and no tab of Auren's does (never an ordinary tab of the user's; a claimed tab is only ever released, never closed). When abu is on, the brain is told to use the browser tools for web apps instead of screen control.
- **A guard travels with every confirmed action.** `tools.py` hands abu the page address and the item's name (`guard`, abu's `expect`) and, for a message the judge let through at Auto, the box, its text and that the button belongs to that box. (A Send the user confirmed at the default Ask level carries the address and the name only: Auren re-checks the page's title, but a draft edited while the question was open isn't caught.) abu checks it in the browser, right before it presses, so a page that changes between Auren's check and the click is refused (a navigation in the last milliseconds before the first input is abu's known limit). A target is looked up once: tools.py turns words of a label into abu's ref first and checks and acts on that ref. A click that wasn't risky carries the name it was classified under. Open Browser Use takes the argument and ignores it: `tools.py` still re-checks there, as before.
- **Long pages:** abu is asked for the whole page, so what it reports changed after an action covers all of it. A read shows the first 15,000 characters, then the last controls past the cut that fit 3,000 more (a chat's message box is at the end of its page); a page an action went to is shown the same way, and a long list of changes is cut at 15,000.
- **Letting go:** abu holds the browser's debugger on a tab while Auren works in it. Six seconds after the last browser call, and at the user's next message (not at a yes or an answer that goes on with the same task), Auren ends the turn so the "started debugging" bar goes. If the user pressed Cancel on that bar, abu keeps refusing until their next message: the idle end of the turn asks abu to keep a Cancel (`keep_cancel`), and Auren doesn't end the turn at all once it has seen one (an abu without `keep_cancel` would clear it).
- **Taken back:** when the user takes a tab back in abu's popup (a `tab.released` event with `by: "user"`), Auren leaves it alone until their next message (a yes that goes on with the same task doesn't count, as with Cancel): neither `browser_open` nor `browser_switch` claims it again (`browser_open` opens a tab of Auren's own), and an action on it says the user took it back.
- **Tabs it closes:** only the ones `browser_open` opened in this run. A web app it claimed, and a tab the user's own page opened (abu holds that as opened too), are released, never closed.
- **Linux only,** and `abu_client.py` is a copy of the one in the abu repo: update it from there.

### WhatsApp and Discord in one step (abu)

"Send hello to Sam on Discord" is one tool call. `hands/chat.py` and two tools, `chat_open` and `chat_send`, are offered only with `browser.use = "abu"` (and never on macOS). Plan and reasons: [plans/chat-support.md](plans/chat-support.md).

| Tool | What it does |
|---|---|
| `chat_open(app, to, server, show)` | With `to`: opens that chat and returns the end of its message area (the latest messages, at most 4,000 characters) with their refs, so `browser_click` / `browser_type` can reply, react or delete. Without: only the recent chats and what's unread (the brain is told to search by name, never to conclude from this that someone isn't there; Discord: the servers and folders numbered in sidebar order, so "the first server" can be resolved, and on the direct-messages page the DMs with their usernames and place from the top, unread first, at most 30). `to`: a person or group, `#channel` with `server` for a Discord channel, `me` for the user's own WhatsApp chat. `show=False` leaves the window where it is. |
| `chat_send(app, to, text, server, replace_draft, draft)` | The same opening, then types the text and presses Enter, once, through the same confirmation and message judge as `browser_type(submit=True)`. `@[Name]` in the text tags someone on Discord (below); `draft=True` leaves the message in the box unsent. |

- **Finding the app:** a tab Auren holds, else a web-app window, else an ordinary tab of the user's (claimed, never closed, not grouped). A tab the user took back, or another agent holds, is left alone and no second copy is opened (WhatsApp Web would take the first one over). A web-app or desktop-app window abu can't reach is only brought to the front, and the brain is told to use screen control. Nothing open: the user's web-app launcher (with its own flags, such as the browser profile: `profile/collect.py` keeps them, `launch_app` passes them on), else the desktop app, else a new tab. A login screen is an error that says so.
- **The proof is the message box's name** (`Type a message to Sam Lee`, `Type a message to group Book Club`, `Message @Sam`, `Message #general`), and on Discord also the address (a channel's own) and the server in the title. WhatsApp's own chat is the row ending `(You)` whose header reads `Contact info <name> (You)`. Nothing is typed without it, and abu checks the address and the box name again right before the first key (`expect`). If the box doesn't name the chosen chat after opening it, nothing is typed.
- **Several people of one name** (half a server can be called the same): Discord's direct-message list says who the user talks with. Exactly one such person is opened, and named with their username where the user hears who it goes to ("Mira (mira_40512)" in the question; the box proof and the judge's wording are unchanged). If the page behind the switcher has no list, Auren goes to the direct-message page and searches again. Several: the user is asked, those listed first. Never for a near miss, channels, or when a group chat ties. A list of fits is cut at six.
- **Already open on Discord:** a person or group counts only by the very name (so "sam.lee" isn't an open "Sam Lee"); anything else searches.
- **Names:** exact first (filler words like "the" and "group" don't count), then the nickname in brackets (`Samuel (Sam)`), then all the words said. Two equally good chats: it lists them and opens none, each with the exact `to` (a Discord username, a full WhatsApp name, a channel with its server) that gets just that one when passed back. A near miss (speech to text) is suggested, never opened. WhatsApp's `Messages` and `Groups in common` results never count; a Discord group chat named by its members isn't one of them.
- **Opening:** WhatsApp through the search box (Enter opens the first result, any other is clicked by its ref; the box is cleared afterwards, never with Escape, which closes the chat). A window too narrow for the search box (side by side with another) is moved to an empty workspace first, when a search is needed and it is a tiled window sharing its workspace; the view stays where it is until the chat is shown, and the result says the window was moved. Otherwise (floating, a tiny screen, window not found) the user is asked to widen it. A search or the quick switcher showing nothing is only taken as "no one" after 6 s, since it may not have filled yet. Discord through Ctrl+K (`@name` for people and group chats, `#name` plus one word of the server for channels; the switcher is never left open). A click abu refuses but that may have gone through (a WhatsApp row with an unread badge changes its own text on mousedown, and the chat opens anyway) is never repeated: the box says whether the chat is open.
- **Tags (Discord).** A real tag exists only when someone is picked from the list Discord shows after `@`; typed or pasted `@name` is plain text. The brain only says who: it writes `@[Name]` where the tag goes (a plain `@name` counts too; code, links and e-mail addresses don't; `\@` is a plain at-sign, except before `everyone` and `here`, which notify either way).
  - *Looked up before anything is asked.* Each name is typed after `@` in the empty box, the list is read and the box emptied again. One person or role has to fit best (the same ranking as for chats); several are listed for the user with `@[@username]` / `@[&Role]`, which mean exactly that one, and nobody fitting sends nothing and offers close names. The question and the reply then name who is tagged ("…, tagging Ann Roy?"), and the judge is told the tags are real.
  - *Composed.* The whole message is typed once into a box with no tag in it (`hands/tags.py` reads it back), then, from the last tag to the first, the cursor goes back with arrow keys and the person is clicked in the list. The box is never typed into once it holds a tag: typing starts with a click in the box's middle, and a click on a tag opens a profile with its own private-message box.
  - *Checked.* Before Enter the box is read: exactly this text, exactly these people. Anything else empties the box and sends nothing. Enter is its own key press, held to that very text (`expect.value`).
  - *Drafts.* `draft=True` stops before Enter; the same call without it then only presses Enter. An Enter in that window from screen control asks first, as for any text the brain typed there.
  - WhatsApp can't be tagged in yet (`@[…]` is refused).
- **Own chat at Auto:** the judge is told the destination in Auren's own words (a box called “Message yourself”, "the user's own chat with themselves"), because the box's real name is the user's display name and could never match "me". Only the "(You)" header proof produces that wording, never page text, and the judge's name check treats me / myself / yourself / self as one name.
- **Sending:** at the default level the chat is already on screen when the question is asked ("Send “hello” to Sam Lee on WhatsApp?") and nothing is typed before the yes; at the yes the box is checked again, and the chat opened again if the user moved away. At Auto the judge sees the box name. Unsent text in the box is never overwritten unless `replace_draft=True`. After Enter the box must be empty. After an error where abu says the input may have happened, Auren reads the page and says what it sees: it never sends again.
- **Speed:** inputs ask abu for no look at the page afterwards (`observe: false`; an older abu ignores it), and Auren reads only what it needs. A send to the chat that is open is two page reads and one type.
- **Showing it:** a narrow WhatsApp window is first given its own workspace (as for searching), so what comes up can be used. Then the Hyprland window that holds the tab is focused (a web app by its class `…-web.whatsapp.com__-Default`, then its title; an ordinary tab is activated in abu first, then its browser window is found by the tab's title; by title only that browser's windows count, so a terminal titled like the tab is never focused or moved). It never fails a send.
- **When a site changes:** each app's names and structure are in one class in `chat.py` (`WhatsApp`, `Discord`). When something isn't found, the error tells the brain to use the browser tools or screen control. Nothing is guessed.

**Safety.** Clicks on buy, pay, send, post, submit, delete and similar labels need confirmation (at the default approval level, see [safety.md](safety.md#approval-levels)). Page text is wrapped as untrusted.

**Browser behavior to account for:**
- **Chrome doesn't lay out background tabs,** so their visible text is empty (Drive rows read as nothing). Auren brings its tab to the front before reading or clicking (CDP `Page.bringToFront`).
- **Script events are untrusted,** and rich editors (Docs, Notion, Gmail, X, Slack, WhatsApp Web) ignore a `.value` set from the page. Clicks and typing are CDP Input events in the tab: real input to the page, never the user's mouse or keyboard. A click is only pressed once a mouse move shows it lands on the element; while it's under way, a press at that point that lands on anything else is stopped (clicks elsewhere, such as the user's own, pass). If the press got there but the release failed, the tool says the click may not have finished.
- **New lines in a chat box:** `Input.insertText` sends no key events, so a new line in the text can't press Enter (which sends there; some editors send on Shift+Enter too). No Enter is ever pressed except the one for `submit`. An editor that drops the line breaks keeps the text on one line, and the tool says so.
- **Google Docs** types into a hidden frame: when the click moves the focus there, the text goes in at the cursor, and the tool says it couldn't check or replace what was there. An editor that had the focus before the click is never typed into.
- **Links can be zero-sized** while the image inside them shows, and a link's "text" can be a single space. Both need care when listing clickable items.
- **Drive downloads a folder as a zip,** after a few seconds of preparing.

## Routines

User workflows as Markdown files in `~/.config/auren/routines/*.md`, loaded into the brain's instructions.

A routine can describe a repeatable task such as opening a bookmark, navigating to a document,
and downloading it. Write steps using the user's own bookmarks and page labels. Personal routines
are not shipped with Auren.

## Scratchpad

herdr can run in a terminal on Omarchy's scratchpad (`special:scratchpad`). Hyprland opens new windows on whatever is showing, so an app launched while the scratchpad was open landed inside it. `launch_app`, `open_url` and `open_path` now hide a showing special workspace first, so new windows land on the user's normal workspace. `launch_app` follows the target by default; `follow=False` keeps the user on the current workspace.

## Backup brain

`Brain` (used by `auren chat`) runs Claude first. On a usage-limit error it switches to `CodexBrain`, which runs GPT-6 Luna at low effort with the same tool server through `codex exec`, and it retries Claude after 30 minutes.
- Codex can't replace its own system prompt, so Auren's instructions go in the message with the last 4 exchanges.
- Its MCP adapter only needs the runtime's socket and the session (`AUREN_TOOLS`, `AUREN_SESSION` via `mcp_servers.auren.env`): the tools themselves run in the daemon, with the desktop session's environment.
- Pending confirmations live in the runtime, and each message lists them in `<awaiting_confirmation>`, so a "yes" works even though every Codex run is fresh.
- It only takes over before anything has been done in that request (see [safety.md](safety.md#stopping)).
- Speed: ~13–17 s per request against ~3–5 s for Claude. `auren chat --backup` forces it.

## Historical testing notes

The dated sections below record discoveries and subsequent fixes. Later entries supersede earlier
workarounds; the current safety behavior is documented in [Safety](safety.md).

## Early voice testing (2026-10-10)

- **"Open WhatsApp on workspace 3" means go there.** `launch_app` follows the window by default again; it stays put only when the user says so ("keep me here").
- **Browser popups (Chrome's "Download multiple files: Allow / Block") are browser UI, not page content.** Page tools can't see or click them. A download that doesn't start within 60 s is now reported as "the browser is probably showing a popup; ask the user". The user clicked Allow, so Chrome now remembers it for drive.google.com.
- **Never report an action without checking it.** Brave answered "close" with its own "Close all tabs?" dialog, and Auren said "closed". `close_window` now checks the window is gone, and otherwise reports that the app is showing its own confirmation.
- The brain can now see the screen and use the mouse (below), so it can answer such popups when the user asks.

## Screen control (mouse and keyboard)

The fallback for what no other tool reaches: browser permission popups, apps' own dialogs, apps with no command line.

| Tool | How |
|---|---|
| `look_at_screen()` | `grim` captures the focused monitor at 1024 px wide, with a light labelled grid every 50 px (numbers along the top and left). Returned as an image the brain sees |
| `click_at(x, y, target, button, double)` | Image pixels → layout coordinates (monitor position + scale). Moves with Hyprland (`hl.dsp.cursor.move`), clicks with a virtual mouse made through `/dev/uinput` (python-evdev; the user can write to `/dev/uinput`), leaves the cursor at the click so focus follows the intended window. `target` says what is clicked. Labels like buy, pay, send, post, submit, delete need confirmation |
| `scroll_at`, `type_text`, `press_keys` | Wheel via the virtual mouse; shortcuts via `wtype`, except modifier+digit shortcuts such as Ctrl+2, which use the physical keys of the `/dev/uinput` virtual keyboard so Chromium browsers switch to the correct tab. If that keyboard cannot be created, these shortcuts fall back to `wtype`; Chromium's Ctrl+2 limitation may remain. Text is pasted (`wl-copy --sensitive`, Ctrl+V, then the old clipboard is put back unless the user copied something meanwhile), except in terminals (known window classes), which get `wtype`. Clipboard helpers: `src/auren/hands/clipboard.py`, shared with Excalidraw. Alt+F4, Ctrl+Q, Ctrl+W and similar need confirmation |

**Brain rules.** Use these only as a fallback, or when the user asks; look first; click by the grid numbers; look again to verify; say what was clicked.

**Tested 2026-10-10:**
- A local test page in Chrome: "click the big green button with the mouse" → look, `click_at(512, 345)`, look → "It turned red and now says CLICKED!" (8.6 s).
- The virtual mouse shows up as a Hyprland input device (`auren-virtual-mouse`), and a terminal with mouse reporting received a real press and release.

**Gotcha.** `grim -s` scales from the monitor's **layout** size (1536×864 on this 1920×1080 panel at 125 %), not from physical pixels. Computing the factor from physical pixels made every click land at 80 % of the target. The grid makes coordinates readable regardless, and the real image size is now taken from the image itself.

## Web apps and screen typing (user test, 2026-10-10)

The user opened Discord (an Omarchy web app) and asked Auren to message someone. Auren opened
discord.com in a Brave tab instead and typed the message there (it asked before sending). Two causes:

- **Typing didn't land in the web app.** Omarchy has focus-follows-mouse (`input:follow_mouse = 1`).
  `click()` put the cursor back afterwards, so focus followed it to another window and `wtype` typed
  there. Now the cursor stays where Auren clicked. `type_text`/`press_keys` also re-focus the
  last-clicked window if focus has moved. Tested live: click a window, move the cursor to another one,
  type: the text lands in the clicked window.
- **With Open Browser Use, the browser tools can't reach web app windows.** Web apps are Brave `--app` windows. Open Browser
  Use lists their tabs (`user-tabs`), but `claim-tab` fails with "Grouping is not supported by tabs in
  this window" because it always puts a claimed tab into a tab group. The extension comes from the
  Chrome Web Store, and Chrome disables store extensions whose files are edited, so fixing this means
  running our own unpacked copy. Not done. For now the brain's rules say to work in the web app's
  window with screen control and not to open the same site in a tab. abu doesn't have this limit (see abu under Browser).
- If a claimed tab is ever used: `finalize-tabs` closes every session tab not listed in `--keep`, so a
  claimed user tab must always be kept with status `handoff`.

## Browser not open yet (user test, 2026-10-10)

A request to download a document with Chrome closed: the brain opened Chrome and retried right away, but
the Open Browser Use extension needs a few seconds after a browser starts before it connects, so it
gave up. Now `browser.obu()` handles it: on "not connected" it starts the browser if it isn't running
(`uwsm-app -- google-chrome-stable`, scratchpad hidden first), pings the extension every 0.5 s for up
to 25 s, then reruns the command once. If the browser is running but the extension never connects, it
says so (extension off, or a profile without it). Tests: `tests/test_browser.py`. Not yet tried with
Chrome actually closed (that would close the user's browser).

## Dragging (user test, 2026-10-10)

"Create a yellow circle" in Excalidraw: the brain picked the ellipse tool and yellow, then got stuck,
because screen control could only click, and it offered to install a mouse tool. Added `drag_at` (press,
move, release, optionally holding shift/ctrl/alt; Shift = perfect circle). Two findings:
- Cursor warps (`hl.dsp.cursor.move`) while a button is held give apps no motion events, so the drag
  uses relative motion from the virtual mouse. It steers by reading the cursor back after each step and
  learning the gain, because pointer acceleration applies to it.
- `wtype` releases its keys when it exits, so held modifiers come from a second small uinput device
  (now `auren-virtual-keys`, which also has the digit keys for `press_code`).

Tested on a full-screen test surface: drags land within 1 px (400,300→701,500; 900,600→649,250;
200,700→1300,150), apps get 40–60 motion events, and Shift is held from press to release. The brain's
rules now say it has full mouse control and must never offer to install mouse tools.

## Excalidraw (2026-10-20)

Drawing with `drag_at` makes one rough shape per call, so "draw a cat" or "draw my app's architecture"
never came out right. Excalidraw has a better way in. If you paste JSON of type `excalidraw-api/clipboard`,
it runs the elements through `convertToExcalidrawElements`, its own skeleton API: it measures and wraps
labels, binds arrows to shapes and fills in every default. If you paste Mermaid text, it lays the diagram
out with mermaid-to-excalidraw. `hands/excalidraw.py` uses both, so a whole drawing goes in with one tool call.

| Tool | How |
|---|---|
| `excalidraw_draw(elements \| mermaid, place, clear)` | Builds the skeletons, puts them on the clipboard (`wl-copy --sensitive`), and presses Ctrl+V over the canvas. Then Ctrl+C copies the selection back, which proves the paste landed. Shift+2 scrolls it into view. The user's clipboard is put back afterwards |
| `excalidraw_read()` | Ctrl+A, Ctrl+C: the canvas as Excalidraw's own clipboard JSON, cut down to ids, boxes, labels, arrow ends and every style that isn't the default (colours, fonts, rotation, opacity, fill style, arrowheads, frames), in the form `excalidraw_draw` takes, so a drawing read back redraws as it was |

What the builder adds on top of Excalidraw's format:
- Colour names from Excalidraw's palette (`light-blue` fill, `dark-blue` stroke, `blue` in between), and
  `font` hand / normal / code.
- Points in canvas coordinates, made relative for Excalidraw. A line that ends where it started is a
  polygon and can be filled.
- Arrows that only name their shapes. Excalidraw binds an arrow but keeps the coordinates it gets, so the
  builder aims it, edge to edge, on the rectangle, ellipse or diamond outline. `elbow: true` tries four
  right-angled routes and takes the one crossing the fewest other shapes.
- Shapes with a label but no size get one that fits the label. Boxes with labels are rounded, unlabelled
  parts (a house wall, a door) are sharp.

**Placement.** Excalidraw always pastes at the pointer and ignores the elements' own coordinates. Before
pasting, the tool copies the canvas. If there's something there, it resets the zoom to 100 % (Shift+0),
pastes, reads back where the paste landed, and if that's wrong, deletes it, pans the canvas by the
difference with middle-button drags, and pastes again. Before deleting, it copies the selection once more
and stops if it isn't exactly the paste (the user may have clicked something meanwhile). A miss also measures the real zoom (a browser
zoom level breaks the 1:1 guess), and the second try corrects for it. `place="beside"` puts a new drawing
100 px right of what's there. `place="exact"` keeps the brain's coordinates, for additions to a drawing it
read. Arrows may start or end at shapes already on the canvas. They are aimed from the canvas geometry but
can't be attached, because Excalidraw only binds within one paste, and the result says so. If three moves
don't get it within 2 px, the tool says so instead of reporting success. "Beside" measures rotated shapes as
they really reach. Locked elements aren't selected by Ctrl+A, so they're invisible to placement.

**Clear.** `clear` empties the canvas first. If everything on it is something Auren pasted in this run
and nobody changed since (id and version remembered from the copy-back; Excalidraw raises an element's
version on every edit), it just does it. Otherwise it asks (kind `files`), bound to the ids and versions
it saw. If the canvas can't be read (Excalidraw closed, which reopens the user's saved drawing, or the
copy failed), it clears nothing and draws beside. The new drawing is pasted and checked before anything is
deleted: then Ctrl+A, Delete, and the same paste again, so a drawing that won't paste leaves the old one.

**Gotchas found live:**
- Paste only works with the pointer over the canvas and no text box focused, so the tool points at an
  empty spot (left of the welcome screen's menu, below the middle), presses Escape, Escape, V and clicks.
  The menu is about 300 px wide in the centre of an empty canvas and a pointer over it doesn't count as
  on the canvas: in a half-screen window the old spot (30 % across) landed on its Help button and every
  paste was dropped. The spot is now at most 200 px left of the middle.
- The window is the one whose class says Excalidraw (the web app), else a browser window whose title
  starts with "Excalidraw Whiteboard" (the page is the visible tab). Matching the word anywhere in a title
  would pick a terminal on the `excalidraw-drawing` branch. A background tab can't be seen, so the web app
  opens instead (same site storage, same drawing). Tested in a normal Brave tab too.
- The clipboard is saved in one format (text, else PNG, else whatever was offered, such as copied files)
  because `wl-copy` serves one. Rich text comes back as plain text.
- `wtype` uploads its own keymap, so apps that read the physical key (`event.code`) see the wrong one.
  Excalidraw's Shift+2 and Shift+0 are such shortcuts, so they come from the uinput keyboard
  (`screen.press_code`, digits only, which sit on the same keys in every layout). Letters stay on `wtype`.
- Mermaid converts in the background. A Ctrl+C before it lands copied the previous selection, which then
  got deleted as "the paste" when moving it. Now a copy only counts if every id in it is new.
- Excalidraw puts selection changes in its undo history, so one Ctrl+Z doesn't undo a paste.
- `wl-copy` forks to serve the clipboard. It must not inherit our pipes, or `subprocess.run` waits forever.

**Tested 2026-10-20** (in a throwaway Brave profile, `uv run auren ask`):
- "Draw a cute cat sitting next to a house": one `excalidraw_draw` with 23 elements, then one look, 30 s.
  A grey cat with ears, whiskers and tail beside a yellow house with a red roof, placed beside the
  drawings already there.
- "Make a diagram of how a voice assistant works": Mermaid flowchart, 20 s, laid out correctly. It was
  black and white until the rules told the brain to colour nodes with `classDef`.
- "Add a box called Mascot below the brain": `excalidraw_read`, then `place="exact"`. The box landed
  centred under Brain. Exact placement lands within 2 px (wanted 764,560, got 764,558). Placing a paste
  1959 px away took two pans.

## Typing into Discord (user test, 2026-10-20)

"Write that this is from Auren … and send it" in the Discord web app: `wtype` came out as "This is from
Aure The permissions … usable than befor", so Auren cleared the box and didn't send. Reproduced in a
plain Chrome `--app` textarea, with and without `wtype -d 5`: letters next to a key wtype hasn't used
yet in that call ("n.", "e.") drop, because each new key swaps the virtual keymap and Chrome misses the
key that comes with it. `wl-copy` + Ctrl+V came out exact, so `type_text` now pastes (and puts the old
clipboard back after 0.4 s). Terminals still get `wtype`. A pasted newline is a line break, so text can't
press Enter (which sends in a chat) behind the gate on Enter.

The same session's "clicks are 1.87x off" was the report, not the click: `click_at` answered in layout
coordinates (1920 wide) next to a 1024-wide image. Clicks, drags and scrolls now report image pixels.

That report's first version broke `click_at` and `drag_at` (and Excalidraw's canvas click and pan), from
2026-10-20 to 10-21: they clicked, then failed with `NameError: name 'x' is not defined`, so Auren said its
clicks were broken and clicked again (Spotify, YouTube, a Google Sheet's links). Tests now run clicks,
drags and the layout calls Excalidraw uses through a stand-in mouse.

## Spotify

`spotify_play(action, query)` replaces driving Spotify's UI through screenshots, which failed on 2026-11-02
(typed text never reached the search box, a single click on a result only selected it, the Connect icon
was one of several look-alikes). It opens `spotify:search:<words>` through MPRIS `OpenUri`, finds the
Top result's round green play button by colour in a screenshot of the window (layout independent) and
clicks it once, then reads MPRIS to confirm the track changed. `now_playing` and `open <spotify: link>`
are also there; pause, resume, next and previous stay on `media`. Known gap: picking a Connect device
(Echo Dot) is still screen-driven, since MPRIS can't do it.

**The web player (2026-12-02).** Without the app, Spotify is often an Omarchy web app (`open.spotify.com` in a
browser app window), and `spotify_play` used to start it and then wait 30 s for the app's MPRIS name, which a
web app never has: "Spotify didn't start", twice, a minute in all. Now it uses the app when it is running or
installed (and starts the app itself, not the web app of the same name), else the web player:

- It brings the web app's window to the front (starting it if it isn't open), moves the pointer to the
  window's left edge (a pointer over the quick search's list picks the row under it), then Ctrl+K and the
  words pasted in one `wtype` run. Each `wtype` run is a new virtual keyboard, and Chromium takes that as the
  focus leaving: the quick search closed before a separate paste reached it.
- Shift+Enter ("Play" in the quick search) plays the first match. It does nothing until the matches are in,
  so it is pressed again 2.5 s later, and the words are pasted again once if that did nothing either. Only a
  title change after a press counts (a song that ends on its own meanwhile isn't the match), and a song
  already playing is left alone only if every word asked for is in its title ("Love Me Do" isn't "Love Story"). It goes
  through Auren's own virtual keyboard (`press_code`), which stays: Enter and Shift are the same keys in
  every layout. Escape closes the box after.
- The window title says what plays ("Song • Artist", else the page's name): that's the check, and
  `now_playing`. Spotify's search results page shows the Top result's play button only on hover, which is
  why the button isn't used here. `open` with a `spotify:` link isn't possible in the web player.
- Checked live in a logged-in web player (Helium): songs, a playlist ("party beats" plays its first song,
  and the result says the name doesn't match), already playing, and starting from closed. 7–8 s a request,
  11 s from closed.
