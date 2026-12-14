# Voice pipeline comparison

Pythagoras ships opt-in environment flags so you can run a second portal
instance alongside your main portal and benchmark the default **parallel**
streaming voice pipeline against a **sequential** baseline — enabling one
stage at a time while keeping the same model, Whisper/Breeze runtimes, and
browser profiler.

## Pipeline modes and flags

Normal deployments leave these variables unset and run the default parallel
streaming pipeline described in [Voice control](/guide/voice).

| Variable | Default | Effect |
| --- | --- | --- |
| `VOICE_PIPELINE_MODE` | `parallel` | Set to `sequential` to wait for speech end before transcription, wait for the complete model turn before TTS, buffer all audio completely, and start playback only after synthesis finishes. Also switches the login cookie to `pi_portal_sequential_auth` so a second instance on another port does not overwrite your main session cookie. |
| `VOICE_COMPARISON` | `false` | Set to `true` to keep the isolated comparison cookie (`pi_portal_sequential_auth`) and comparison badge even when `VOICE_PIPELINE_MODE=parallel`. |
| `VOICE_SENTENCE_CHUNKS` | `false` | In sequential mode, submit completed sentences to TTS as the model streams rather than waiting for the full turn. Each sentence still plays completely before the next is synthesized. |
| `VOICE_TTS_PREFETCH` | `false` | In sequential mode, overlap one TTS synthesis request ahead of active playback (queueing up to two prepared phrases) while keeping whole-sentence buffered playback. |
| `VOICE_STATUS_SPEECH` | `true` | Set to `false` to disable thinking and compaction filler announcements so they cannot overlap measured turn latency. |

## Incremental benchmark stages

To isolate how much latency each optimization removes, measure stages in order
using the built-in [Voice latency profiling](/guide/voice-profiling) panel:

1. **Sequential baseline** (`VOICE_PIPELINE_MODE=sequential`, `VOICE_STATUS_SPEECH=false`):
   waits for speech end, full model turn, and full TTS buffering before playing.
2. **Stage 1 — Sentence chunks** (add `VOICE_SENTENCE_CHUNKS=true`): submits
   sentences incrementally during LLM generation with buffered audio per
   sentence.
3. **Stage 2 — TTS prefetch** (add `VOICE_TTS_PREFETCH=true`): synthesizes the
   next sentence while the current sentence plays (up to two prepared phrases
   ahead).
4. **Full parallel streaming** (`VOICE_PIPELINE_MODE=parallel`,
   `VOICE_COMPARISON=true`, `VOICE_SENTENCE_CHUNKS=true`,
   `VOICE_TTS_PREFETCH=true`): combines progressive speculative Whisper
   transcription, incremental sentence submission, TTS prefetch, and streaming
   24 kHz PCM playback.

Progressive STT often finishes before endpoint detection, but a final request
still runs whenever the cached transcript does not cover the latest speech.
Streaming playback retains its startup buffer cushion to avoid underruns.

## Recording a fair comparison

- Run the comparison portal on a separate port (for example `PORT=4101`) with
  its own `DATA_DIR` and `WORKSPACE_ROOT` so primary sessions, channels, and
  credentials stay isolated.
- Record one instance at a time when both share `llama-server` and the managed
  Whisper/Breeze services; end voice mode on the other instance before
  switching.
- Keep prompt, model, voice preset, guidance mode, VAD silence timeout, and
  starting context identical across takes, and start each take in a fresh
  session.
- Record warm-up turns separately from measured turns, enable the
  [latency profiler](/guide/voice-profiling), and export the JSON trace after
  each take. Label the headline metric as **last detected speech to estimated
  first reply audio** (browser output timing is a software estimate, not an
  acoustic loopback measurement).
- If the comparison instance also needs browser tools without owning container
  lifecycle, point it at a dedicated browser container using
  `BROWSER_EXTERNAL=true`, `BROWSER_CDP_URL`, and `BROWSER_STREAM_PORT` — see
  [Configuration](/reference/configuration#browser-add-on-variables).
