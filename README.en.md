# dial-by-name

[中文](README.md) | **English**

**"Hello, please say the department or name you're looking for."**
*(the prompt audio itself is in Chinese, `sounds/zh/`)*

A Chinese-language "say a name / department → extension" layer for [FreePBX](https://osslab.tw/books/asterisk/chapter/freepbx) / [Asterisk](https://osslab.tw/books/asterisk): it narrows candidates locally by pinyin matching, asks at most one clarifying question when needed, then hands the decision to dialplan to route to the right extension. **The phone book never leaves the machine**, and it never speaks names or numbers aloud.

![Cover: four layers (telephony / AGI service / decision core / roster) × five stages (capture · transcribe · narrow · decide · dispatch)](assets/cover-en.png)

> Linked documentation under `docs/` is currently written in Chinese.

## Who it's for

| Scenario | Support |
|---|---|
| Speaking a Chinese name / department → extension on FreePBX | ✅ That's exactly this |
| Works right after cloning | ❌ Reference implementation; you must wire userman / dialplan / the 19 sound files yourself |
| English names, multiple languages | ❌ Chinese only for now |
| Fully off-device voice | ⚠️ Only speech-to-text (STT) goes off-device (ElevenLabs; `.env` can switch to OpenRouter); decisions are 100% local |
| High concurrency | ❌ Concurrency gate 4, session TTL 20 s |

## Call flow

```
1. dialplan plays welcome, Record() captures audio; AGI start registers the session and returns immediately
2. dialplan plays processing, AGI result receives the WAV tail
3. AGI sends the WAV to STT → transcript (the only outbound hop; ElevenLabs Realtime, or a batch provider via `.env`)
4. core normalizes, converts to pinyin and fuzzy sounds locally → narrows candidates (top-k, default 20; milliseconds)
5. decide() returns route / route_dept / ask / hangup
6. dialplan routes on DBN_*, plays the next prompt, or sends to the operator
```

- **AGI (Asterisk Gateway Interface) only does STT + decisions**: capturing audio, playback, transfers and turn counting all live in dialplan — cross-turn state exists in exactly one place, and when AGI breaks dialplan still has the `AGISTATUS` safety net.
- **Zero external calls in the decision layer**: `decide()` takes no delegation parameter; a 500-person candidate list never reaches a model, and homophones are resolved by pronunciation and string matching in 3 ms.
- **Refuses to guess**: homophone siblings in different departments trigger a department question first, same-department homophones fall back, and if the second round is still a toss-up the call goes to the operator.

## Quick start

Operate on the PBX as `root`; full commands and failure troubleshooting are in [`docs/deploy.md`](docs/deploy.md).
All six steps run inside the deployment tree `/opt/dial-by-name`.

**1. Get the code** (~1 min)

```bash
mkdir -p /opt/dial-by-name
git clone <repo-url> /opt/dial-by-name
cd /opt/dial-by-name
```

Do not put it under `/var/lib/asterisk`: FreePBX boots with a chmod to 0644 on the files there
(see [`deploy.md#account`](docs/deploy.md#account)).
Expect: both `pyproject.toml` and `uv.lock` show up in `ls`.

**2. Create `.venv`** (~2 min)

```bash
uv sync
```

Expect: `.venv/bin/python -V` → `Python 3.11.x`.

**3. Create writable directories** (10 s)

```bash
mkdir -p recordings out/calls
chown asterisk:asterisk recordings   # the one exception: the Asterisk daemon writes here
chmod 0770 recordings
chmod -R 0770 out
sudo -u asterisk touch recordings/.probe   # probe recordings as the asterisk user (daemon writes here)
touch out/calls/.probe                      # probe out/ as root (the AGI service writes here)
rm -f recordings/.probe out/calls/.probe
```

Expect: both `touch` commands succeed; an error means the corresponding writer cannot write.
`recordings/` stays writable by the Asterisk daemon (`asterisk`), everything else is root —
ownership matrix in [`deploy.md#account`](docs/deploy.md#account).

**4. Write `.env`** (~1 min)

```bash
tee .env >/dev/null <<'EOF'
ELEVENLABS_API_KEY=
AGI_PBX_DB=1
AGI_SOURCE_DIRECTORY="Test Directory"
EOF
chmod 600 .env
```

Fill `ELEVENLABS_API_KEY` with an editor, never on the command line; the full template with the
`DBN_MYSQL_*` keys and the STT provider switch (`AGI_STT_PROVIDER`) is in
[`deploy.md#env`](docs/deploy.md#env).
Expect: `ls -l .env` shows mode `-rw-------`.

**5. Install the 19 prompt sounds** (~5 min)

The repo ships no audio: **record them yourself or synthesize them with TTS** (what each clip says
and when it plays is in [`sounds.md`](docs/sounds.md)). The steps below only upload files you already have.
Create the target directory on the PBX:

```bash
mkdir -p /var/lib/asterisk/sounds/dbn/zh
```

On the dev machine, validate the format first, then upload:

```bash
uv run scripts/check_sounds.py <dir>
scp <dir>/*.wav asterisk@<pbx>:/var/lib/asterisk/sounds/dbn/zh/
```

Expect: `OK: 19 個音檔齊全且格式正確`; on the PBX `ls /var/lib/asterisk/sounds/dbn/zh/*.wav | wc -l` prints `19`.

**6. Start and watch the canary** (10 s)

```bash
scripts/agi.sh start
tail -n 5 out/agi.log
```

Expect: `started pid <pid>  listen 127.0.0.1:4573` and
`roster: source='…' people=N aliases=M departments=D`.

In userman mode, `data/aliases.json`, pasting the dialplan and a smoke-test call are steps 5, 7 and 9 of [`deploy.md`](docs/deploy.md).

## Requirements

| Requirement | Notes |
|---|---|
| FreePBX / Asterisk 22+ | Paste the dialplan into `extensions_custom.conf`; the roster comes from FreePBX userman |
| `uv` + Python 3.11 | The deployment tree's `.venv` is created by `uv sync` |
| Outbound 443 (WSS to `api.elevenlabs.io`; OpenRouter mode uses HTTPS to `openrouter.ai`) | The only external dependency; if it can't connect, every call goes `fallback` → operator (not hangup) |
| `ELEVENLABS_API_KEY` | Only in the deployment tree's `.env`: mode 600, never committed |
| `OPENROUTER_API_KEY` | Only when `AGI_STT_PROVIDER=openrouter`; same `.env` rules (mode 600, never committed) |
| Read-only DB access | `/etc/freepbx.conf` readable, or the four `DBN_MYSQL_*` keys in `.env`; if neither works the server refuses to start |
| Writable `recordings/` | `Record()` / `MixMonitor()` does not create directories; missing = recording fails |

## Measured results

| Metric | Value |
|---|---|
| Misroute rate (no clarification and wrong answer, `silent_wrong`) | 0.000 |
| recall@3 on hard queries (homophone, surname only, given name only, department + surname) | 1.000 |
| Homophone + department stated top-1 (`homophone_dept_top1`) | 1.000 |

> **The 342 questions are synthetic data**: they simulate STT homophone errors from a lookup table, are not real recordings, and are **not an accuracy rate**.
> They serve one purpose — to drop when a rule breaks. Metric definitions, ablations and performance are in [`docs/evaluation.md`](docs/evaluation.md).

## STT model comparison (OpenRouter batch)

Live calls on 2026-12-16: 8 kHz telephony band, the 20-call script ([`docs/calls.md`](docs/calls.md)),
on the `language=zh` baseline (built into the code, not a `.env` option — without it, the model's
language auto-detection hallucinates short utterances into cross-language homophones; see the
2026-12-16 section of [`CHANGELOG.md`](CHANGELOG.md)).

| Model | Smoke | Live calls | Short "A-ming" | Latency p50/p95 | Cost | Verdict |
|---|---|---|---|---|---|---|
| `cohere/transcribe-2` | exact, punctuated | 6/8 screen | `阿姨` → hangup | 843/1956ms | ~$0.000025/s | Rejected: weak short-utterance fidelity |
| `microsoft/mai-transcribe-2.5` | exact, punctuated | 18/18 matched script, 9/9 routes correct | `阿门` → 0.95 → route 3102 | 680/1490ms | ~$0.000028/s | Adopted (observation period) |

Three criteria:

1. **Short utterances are the failure hot spot** (a bare surname, a bare alias, short clarify
   answers); every model handles full sentences fine.
2. **Mishearing into a Chinese homophone is acceptable** — the decision layer's pinyin matching
   catches it (the `阿门`→0.95 correct route is exactly this); **drifting into a foreign language
   or returning empty is disqualifying**.
3. Latency and cost are both under $0.001 per call — not decision factors; **acoustic fidelity** is.

### SOP for testing a new model

1. Offline smoke: `uv run python stt_batch.py --audio sounds/zh/test_8k.wav --stt-provider openrouter --stt-model <id>`
2. 8-call screen: #11 #5 #6 #15 (hot spots) + #1 #3 #9 #17 (controls), dedicated log via
   `AGI_LOGS=out/calls/<run> scripts/agi.sh restart`, lines per [`docs/calls.md`](docs/calls.md) §3
3. Only if all pass: full 19-call acceptance, judged with `scripts/calls.py compare`
4. Update this table and [`CHANGELOG.md`](CHANGELOG.md)

## Known limitations

- **Real STT error rate is unmeasured**: WER / CER for 8 kHz narrowband + Taiwanese Mandarin + names depends on your own recordings.
- **keyterms not enabled**: the ElevenLabs keyterms A/B has not been done (the model emits Simplified Chinese, so Traditional keyterms may be wasted).
- **Concurrency gate 4 (default; not exposed in production)**: four sessions that never reach `result` fill the gate for the 20-second TTL, and all new traffic falls to the operator meanwhile.
- **TTL 20 s = privacy window**: leftover wav files are deleted by the sweeper within 20 seconds; after `kill -9` there is no external cleaner.
- **`disclose_names=True` incomplete**: the four fixed prompts needed to speak names and the `agi_server.py` flag are not implemented.

Full list and failure observability in [`docs/evaluation.md#limits`](docs/evaluation.md#limits).

## Documentation map

- **Deploy**: prerequisites and the 10-step main line [`docs/deploy.md`](docs/deploy.md) →
  dialplan snippet [`docs/dialplan.md#snippet`](docs/dialplan.md#snippet) → the 19 prompts [`docs/sounds.md`](docs/sounds.md).
- **Operate**: start/stop and health [`docs/operations.md`](docs/operations.md) →
  roster changes [`operations.md#roster`](docs/operations.md#roster) → 20-call scripts [`docs/calls.md`](docs/calls.md).
- **Understand and change rules**: architecture and privacy [`docs/architecture.md`](docs/architecture.md) →
  decision order and thresholds [`docs/decision-logic.md`](docs/decision-logic.md) →
  AGI contract [`docs/agi-protocol.md`](docs/agi-protocol.md); dev environment and regression discipline in
  [`CONTRIBUTING.md`](CONTRIBUTING.md).
- **Look up terms**: fields, enums, constants and abbreviations [`docs/glossary.md#abbreviations`](docs/glossary.md#abbreviations).

## License & provenance

AGPL-3.0-or-later (see [`LICENSE`](LICENSE)). This repo is a public extraction of an internal PoC;
the roster and test data are synthetic. Third-party dependencies: `pypinyin` / `rapidfuzz` (MIT),
`opencc-python-reimplemented` (Apache-2.0), `httpx` (BSD-3-Clause), `pymysql` (MIT).
Security reports in [`SECURITY.md`](SECURITY.md), changelog in
[`CHANGELOG.md`](CHANGELOG.md), next steps in [`ROADMAP.md`](ROADMAP.md).
