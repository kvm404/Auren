#!/usr/bin/env bash
# Render the bar panel's pages to PNGs, without touching the running bar or Auren:
#
#   tests/panel/preview.sh [out-dir] [shots]
#
# shots: a comma list of page[:state], pages 0-6 (Home, Mascot, Voice, Brain, Vocabulary, Phone, Updates), states:
# available, confirm, updating, failed (Updates page), refused (Vocabulary page), pairing (a QR code up),
# firewall (ufw keeps phones out: the firewall step, before the QR code), tsoff (Tailscale off on the PC), nophone (none paired, not listening), both (Tailscale and NetBird on), nbonly (Tailscale off, NetBird on), bothoff (both off), nbpair (pairing with both), app (Get the app's QR code) (Phone page), cursor, nav, down (the keyboard cursor; down goes to the page's last row),
# awaiting (Auren is asking two yes/no questions: every page of that run shows it), autosend (auto-send is on,
# after 5 s: every page of that run too), herdr (both the Herdr app and herdr are installed: the Brain page offers
# the choice; every page of that run too).
# switch, switchkeys, switch_getting, switch_waiting, switch_done, switch_timeout, switch_error (Home's card for
# people on Open Browser Use, and where the switch is), switchlive (the card asks a stand-in for auren browser
# switch, and Switch runs it).
# PANEL_MAX_HEIGHT=500 caps the panel's height like a short screen does. PANEL_PACKAGED=1 shows an install
# made with the Arch package. PANEL_GPU=1 opens a window on your screen and draws with the graphics card: Neri
# is made of shaders, which the off-screen drawing leaves out. PANEL_MASCOT=neri picks the mascot (auren without it).
#
# It runs a separate Quickshell off-screen with Omarchy's own UI parts, except the popup window and the
# bar button, which are drawn in place (tests/panel/Ui). Every XDG folder points to a temp dir with a
# sample state and history, so nothing it does (like checking for updates) reaches the real install.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
out="$(realpath -m "${1:-$repo/.panel-preview}")"
shots="${2:-0,1,2,3,4,4:refused,5,5:pairing,5:firewall,5:app,5:tsoff,5:nophone,6,6:available,6:confirm,6:updating,6:failed,1:cursor}"
omarchy=/usr/share/omarchy/shell
[[ -d $omarchy/Ui ]] || { echo "needs the Omarchy shell ($omarchy)" >&2; exit 1; }

# The preview gets its own XDG_RUNTIME_DIR, so the way to your screen has to be a full path.
display="${WAYLAND_DISPLAY:-wayland-1}"
[[ $display == /* ]] || display="${XDG_RUNTIME_DIR:-}/$display"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cfg="$tmp/shell"
mkdir -p "$cfg/Ui" "$tmp/data/auren" "$tmp/run/auren" "$tmp/state/auren" "$tmp/config/auren" "$out"
chmod 700 "$tmp/run"
ln -s "$omarchy/Commons" "$cfg/Commons"
ln -s "$omarchy/services" "$cfg/services"
for f in "$omarchy"/Ui/*; do
  [[ -e $here/Ui/$(basename "$f") ]] || ln -s "$f" "$cfg/Ui/"
done
cp "$here"/Ui/*.qml "$cfg/Ui/"
cp "$here/shell.qml" "$cfg/"
ln -s "$repo/omarchy-plugin" "$cfg/plugin"
ln -s "$repo/mascot" "$tmp/data/auren/mascot"
# Your Omarchy theme (read only), so the pages look as they will in your bar.
theme="${XDG_CONFIG_HOME:-$HOME/.config}/omarchy"
[[ ! -d $theme ]] || ln -s "$theme" "$tmp/config/omarchy"
[[ ! -d ${XDG_RUNTIME_DIR:-}/hypr ]] || ln -s "$XDG_RUNTIME_DIR/hypr" "$tmp/run/hypr"   # corner rounding

[[ -z ${PANEL_MASCOT:-} ]] || printf '{ "mascot": "%s" }' "$PANEL_MASCOT" >"$tmp/config/auren/mascot.json"

# A sample Auren: idle, and alive (the panel checks the pid's command line for "auren").
bash -c 'exec -a auren-preview sleep 600' & keeper=$!
trap 'kill $keeper 2>/dev/null; rm -rf "$tmp"' EXIT
now=$(date +%s)
asking=''
[[ ,$shots, != *:awaiting,* ]] || asking=",\"awaiting\":true,\"question\":\"• Close Calculator “Calc”?\\n• Run \`rm -r old-notes\`? It can change your system or data (rm).\",\"until\":$((now + 300))"
autosend=false
[[ ,$shots, != *:autosend,* ]] || autosend=true
herdrs='["cli"]'
[[ ,$shots, != *:herdr,* ]] || herdrs='["app","cli"]'
printf '{"state":"idle","detail":"","since":%s,"pid":%s,"voice":true,"voiceName":"Everly","microphone":"usb","mode":"auto","effort":"low","codexModel":"gpt-6-luna","codexEffort":"low","safety":"ask","tts":{"speed":1.0,"volume":1.0,"pause":0.1},"autosend":%s,"autosendAfter":5,"herdr":"auto","herdrs":%s%s}' \
  "$now" "$keeper" "$autosend" "$herdrs" "$asking" >"$tmp/run/auren/state.json"
# The phone server, listening on both paths with one of the two paired phones connected, and a sample QR code.
printf '{"on":true,"idle":false,"port":8735,"addrs":[{"ip":"100.101.102.103","via":"tailscale","ok":true},{"ip":"192.168.1.20","via":"lan","ok":true}],"fp":"ab","why":"","missing":{},"connected":[{"id":"a1b2c3","name":"Pixel 9","via":"tailscale"}],"pid":%s,"at":%s}' \
  "$keeper" "$now" >"$tmp/run/auren/phone.json"
uv run --quiet --project "$repo" python -c 'import segno, sys; segno.make("auren://pair?v=1&hosts=192.168.1.20&port=8735&code=sample&fp=ab", error="m").save(sys.argv[1], kind="png", scale=10, border=2)' \
  "$tmp/run/auren/phone-pair.png"
uv run --quiet --project "$repo" python -c 'import segno, sys; segno.make(sys.argv[2], error="m").save(sys.argv[1], kind="png", scale=10, border=2)' \
  "$tmp/run/auren/phone-app.png" "https://github.com/kvm404/Auren/releases/download/v0.1.7/auren-phone-0.1.7.apk"
# A stand-in for `auren vocab` (a few words of the user's own) and `auren phone devices`.
mkdir -p "$tmp/data/auren/bin"
live=false
[[ ,$shots, != *:switchlive,* ]] || live=true
cat >"$tmp/data/auren/bin/auren" <<SH
#!/bin/sh
if [ "\$1 \$2" = "phone devices" ]; then
  echo '[{"id":"a1b2c3","name":"Pixel 9","created":$((now - 86400 * 3)),"lastSeen":$now},{"id":"d4e5f6","name":"Galaxy Tab","created":$((now - 86400 * 20)),"lastSeen":$((now - 7200))}]'
  exit 0
fi
if [ "\$1 \$2" = "browser switch" ]; then
  case "\$*" in
    *--check*) echo '{"offer": $live, "browser": "Helium"}' ;;
    *) echo '{"step": "getting", "browser": "Helium"}'; sleep 0.3
       echo '{"step": "waiting", "opened": true, "browser": "Helium", "url": "https://chromewebstore.google.com/detail/sample"}'; sleep 0.4
       echo '{"step": "done", "browser": "Helium"}' ;;
  esac
  exit 0
fi
echo '{"ok": true, "message": "", "limit": 80, "mine": ["Zorblax", "Kaushal", "pull request", "Tensaku"], "defaults": ["herdr", "Codex", "Claude", "OpenCode", "Antigravity", "Grok", "Omarchy", "Hyprland", "systemctl", "subagent", "window", "tab", "browser", "Quickshell", "Auren", "Veyra", "npm", "bun", "PR", "plugin"]}'
SH
cat >"$tmp/data/auren/bin/auren-ctl" <<'SH'
#!/bin/sh
[ "$1" = microphones ] && echo '[{"value":"usb","label":"USB Microphone"},{"value":"virtual","label":"Virtual Mic"}]'
SH
chmod +x "$tmp/data/auren/bin/auren" "$tmp/data/auren/bin/auren-ctl"
printf '{"at":%s,"source":"voice","transcript":"Open Excalidraw.","reply":"Excalidraw is open now.","tools":["launch_app"],"think_s":3.2,"brain":"claude"}\n' \
  "$now" >"$tmp/state/auren/history.jsonl"
if [[ -n ${PANEL_PACKAGED:-} ]]; then        # installed with the Arch package: updates run yay in a terminal
  printf '{"version":"0.1.0","mode":"package","package":"auren","installed_at":%s}' "$now" >"$tmp/data/auren/install.json"
else
  printf '{"version":"0.1.0","commit":"54ebe81000000000000000000000000000000000","committed":%s,"mode":"install"}' \
    "$((now - 86400))" >"$tmp/data/auren/install.json"
fi

cd "$cfg"
screen=(QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software)
[[ -z ${PANEL_GPU:-} ]] || screen=(QT_QPA_PLATFORM=wayland WAYLAND_DISPLAY="$display")
env SHOTS="$shots" OUT="$out" PANEL_MAX_HEIGHT="${PANEL_MAX_HEIGHT:-}" XDG_DATA_HOME="$tmp/data" XDG_RUNTIME_DIR="$tmp/run" XDG_STATE_HOME="$tmp/state" \
  XDG_CONFIG_HOME="$tmp/config" XDG_CACHE_HOME="$tmp/cache" "${screen[@]}" \
  timeout 120 qs -p "$cfg" 2>&1 | grep -E "ERROR|WARN.*qml|TypeError|ReferenceError" || true
echo "pages in $out:"
ls "$out"
