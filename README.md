<h1 align="center">Auren</h1>

<p align="center">
  A voice assistant for Omarchy and macOS.<br>
  Talk to it, and it opens apps, plays music, messages friends and runs coding agents in herdr.<br>
  Talk to it from your Android phone too, at home or anywhere over Tailscale.
</p>

<p align="center">
  <a href="#whats-new">What's new</a> ·
  <a href="#install">Install</a> ·
  <a href="#using-it">Using it</a> ·
  <a href="#from-your-phone">Phone</a> ·
  <a href="docs/README.md">Docs</a> ·
  <a href="CONTRIBUTING.md">Contributing</a>
</p>

<p align="center">
  <img src="docs/images/demo.gif" alt="Auren opening apps, playing music, sending a message, drawing in Excalidraw and starting Codex" width="800">
</p>

Press **Super+A** and say what you want. A tiny robot on your desktop shows what it's doing and
answers out loud. When an app has no command for something, Auren looks at the screen and uses the
mouse and keyboard.

## What's new

**The mascot came alive.** Say "dance" and it does. On Omarchy you can throw it across the screen, or drag it
to another monitor. Its lips follow the words it says, and Neri can have a little voice of her own (off until
you choose one).

**Choose your microphone** on the panel's Voice page.

**Meet Neri, a third mascot.** She's a little jellyfish who types on a keyboard of light and stretches when you
drag her. Pick her on the panel's Mascot page.

**The phone remote works over NetBird too.** Tailscale stays the way to reach your PC from anywhere; if you use
NetBird, Auren finds it by itself. When the app can't reach the PC, it offers to open Tailscale (or NetBird).

**Auren talks while it works.** On a longer request you hear what it's doing ("Opening WhatsApp.") instead of
silence. Hold to talk is there too, for a key of your own.

**Its own browser extension** (Linux). New installs set up Auren Browser Use: you click Add once. If you use Open
Browser Use, the panel's Home page offers the switch when you want it.

**Easier setup.** The voice download shows its progress and picks up where it stopped, and setup ends with only
what needs fixing.

**On 0.1.11 or earlier, update before 1 February 2027.** AssemblyAI is retiring the speech model those
versions use.

Everything else is in the [changelog](CHANGELOG.md).

## Install

Auren runs on [Omarchy](https://omarchy.org) and on Apple Silicon Macs. On both you
need Claude Code or Codex, signed in, and an [AssemblyAI](https://www.assemblyai.com/) API key for
speech to text.

**Omarchy** (AUR):

```bash
yay -S auren
auren
```

**macOS** — Apple Silicon on macOS 14 or newer, with [Homebrew](https://brew.sh):

```bash
brew install kvm404/auren/auren-macos && auren setup
```

### Omarchy

The first `auren` sets it up for you. It asks which keys start Auren (it adds them to
`~/.config/hypr/bindings.lua` after a backup), whether to set up the browser tools so Auren can work
in your own logged-in browser, and for your AssemblyAI key. Then it adds the bar plugin, downloads
the voice model, starts Auren and runs `auren doctor`. Run `auren setup` again any time.

Updates come with your system updates (`yay`), or from the bar panel.

Installed Auren before it was a package, with `./install.sh`? Run `yay -S auren`, then
`/usr/bin/auren setup` once. It moves your install over and keeps your settings, keys and voice model.

The [install guide](docs/install.md) covers optional extras, troubleshooting, removal, and installing
from a checkout.

### macOS

`auren setup` installs Auren.app and opens its setup window, which walks through the permissions, the
AssemblyAI key and the brain. Then press **Control+Option+A** to talk. `auren update` installs new
versions. [Auren on macOS](docs/macos.md) has the details, installing from a clone, and what doesn't
work yet.

## Using it

| | |
|---|---|
| **Super+A** (Mac: Control+Option+A) | Start talking. Press again to send, or while it works to stop it. |
| **Super+Shift+A** (Mac: Control+Option+Shift+A) | Start a fresh conversation. |
| **Mascot** | Click to talk. Drag to move it or throw it (Linux), scroll to resize it. |
| **Bar icon** (Mac: menu bar icon → **Open Auren…**) | Change the mascot, voice, brain and vocabulary, pair a phone, and install updates. |

Choose a physical or virtual microphone under **Voice → Listening → Microphone**. The choice
takes effect on your next recording. If you disconnect it, Auren uses the system default until
the microphone returns. Select **System Default** to follow your computer’s input setting.

Things to try:

- "Open Obsidian on workspace 2."
- "Play some lofi on Spotify."
- "Draw how login works in Excalidraw."
- "Find the cheapest flight to Goa next Friday." (with the browser tools)
- "Ask Codex to fix the failing tests in my project."

If something doesn't work, run `auren doctor`.

## From your phone

<img src="docs/images/bar-panel-phone.png" alt="The bar panel's Phone page showing a pairing QR code and two paired phones" width="380" align="right">

The Auren app for Android talks to the Auren on your PC. Your phone is the microphone and the screen;
the PC does the work, with the same brain, tools and safety level as at the desk.

1. On the PC, open the bar panel's **Phone** page (on a Mac: the menu bar icon → **Phone…**, the Auren window's Phone page), click
   **Get the app** and scan the QR code with your phone's camera. Open the download. Android asks once to allow installs from your browser. (Or get
   `auren-phone-X.Y.Z.apk` from the [latest release](https://github.com/kvm404/Auren/releases/latest).)
2. On the same page (or window), click **Pair a phone**.
3. In the app, tap **Pair** and scan the QR code.

The phone reaches the PC on the same Wi-Fi. To use it away from home, install
[Tailscale](https://tailscale.com) on both ([NetBird](https://netbird.io) works too). The app moves between
Wi-Fi and the VPN by itself, and you never need to pair again when the VPN comes or goes.

In the app:

- **Hold to talk**, or tap **Hands-free** for a live conversation that keeps listening after each reply.
  It keeps going with the screen off, and turns off when you tap it again or go quiet for a while.
- **Type** a request instead, and **Stop** Auren from either side.
- Answer Auren's **Yes / No** questions, by tapping or by voice.
- **Fresh** (the circular arrow) starts a new conversation and clears the chat.
- **Settings** picks who answers (Auto, Claude or Codex), the effort, the voice, and whether the phone
  reads replies aloud. The phone speaks in the same voice as the PC, on its own CPU.
- The **inbox** keeps what Auren sends you: links, text, images and files.

Auren handles one request at a time, from the desk or the phone. [Phone remote](docs/phone.md) has the
details, including the firewall (ufw on Omarchy, the macOS firewall on a Mac), the commands and the
protocol.

<br clear="right">

## Under the hood

| | |
|---|---|
| **Brain** | Your signed-in Claude Code on Claude Haiku, with Codex as backup. No extra API key. |
| **Ears** (speech to text) | AssemblyAI, only while you're talking. |
| **Voice** (text to speech) | Gradium's Phonon, running on your own CPU, in four voices. |
| **Coding agents** | herdr or the Herdr app (optional) |
| **Browser** | [abu](https://github.com/kvm404/auren-browser-use); Open Browser Use on macOS and where it was already set up (optional) |
| **Phone** | The Auren Android app, over your Wi-Fi or Tailscale (or NetBird), with TLS pinned to your PC's own certificate (optional) |

Haiku is quick because Auren's tools do the heavy lifting. A simple answer comes back in about two
seconds.

## Safety and privacy

Auren asks before anything risky, and always asks before publishing, buying or changing the system, except at Full access (`never`), which asks about nothing.
These checks catch mistakes, but they are not a sandbox.

Your voice goes to AssemblyAI, and your request goes to Claude or Codex. The voice, your history and
logs stay on your machine. Read [Safety](docs/safety.md) and [Privacy](docs/privacy.md) for the details.

## Contributing

Auren is free and open source. Bug reports, ideas and pull requests are welcome. Start with
[Contributing](CONTRIBUTING.md) and the [roadmap](docs/roadmap.md). Releases are listed in the
[changelog](CHANGELOG.md).

---

<p align="center">MIT licensed</p>
