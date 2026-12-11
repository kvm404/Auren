# 0002: Speech recognition uses AssemblyAI streaming

Date: 2026-10-10 · Status: accepted · Model changed 2026-12-11

Auren uses AssemblyAI streaming with `speech_model=assemblyai-stt-3-7-realtime-agent` and a custom
vocabulary. The original evaluation favored AssemblyAI for recognizing application and project names
and returning the final transcript promptly after input ends. Streaming avoids a separate upload of
an entire recording after the user finishes speaking.

## Model

The first choice, `universal-3-5-pro`, is deprecated. AssemblyAI
[plans to retire it](https://www.assemblyai.com/docs/getting-started/model-versions-and-deprecations)
on 1 February 2027 and names `assemblyai-stt-3-7-realtime-agent` as its replacement, at the same price.

On 20 recorded commands (208 words, 2026-12-11) the new model got 7 words wrong against the old one's 2,
mostly names (herdr and Claude Code, which the brain already maps back, and Hyprland), and did better on
some ordinary words in free speech. Final text took about 0.4 s against 0.3 s. None of this, nor an evening
of daily use, came back in Hindi script (3.6 Pro had, which ruled it out earlier).

No `prompt` (a description of the audio, charged extra): with one it got 5 words wrong, and the same name
came out right in one run and wrong in the next.

## Connection behavior

- PipeWire supplies 16 kHz, mono, signed 16-bit PCM audio.
- The connection uses `wss://streaming.assemblyai.com/v3/ws` with the API key in the authorization header.
- Both turn-silence parameters are set to 10,000 ms so pauses do not split a request.
- Sending the request ends microphone capture and sends `ForceEndpoint` and `Terminate`.
- Up to 100 vocabulary terms are sent through `keyterms_prompt` in the connection URL.
- Microphone reads are regrouped into messages of 50 to 1,000 ms; the final short message is padded.
- The connection is open only during a listening session. The daemon limits each session to two minutes,
  and ends it sooner when no new words arrive: 12 s by default, or the auto-send delay
  ([daemon.md](../daemon.md)). That timer is the daemon's own; the turn-silence parameters above stay as they are.

## Consequences

Speech input requires an AssemblyAI key and network access. The request includes `language_codes=["en"]`,
but that only biases the model: the earlier one returned non-English scripts in testing. English-only
replies are enforced by the brain and voice, not guaranteed by speech recognition.

ElevenLabs, Deepgram, and Groq were evaluated as alternatives. There is no speech-recognition fallback
wired into the runtime. Provider pricing and limits depend on the account and are not fixed by Auren.

Implementation: `src/auren/ears.py`. Data handling: [Privacy](../privacy.md).
