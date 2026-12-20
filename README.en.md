# dial-by-name

[中文](README.md) | **English**

**"Hello, please say the department or name you're looking for."**
*(the prompt audio itself is in Chinese, `sounds/zh/`)*

A Chinese-language "say a name / department → extension" layer for [FreePBX](https://osslab.tw/books/asterisk/chapter/freepbx) / [Asterisk](https://osslab.tw/books/asterisk): it narrows candidates locally by pinyin matching, asks at most one clarifying question when needed, then hands the decision to dialplan to route to the right extension. What Asterisk's built-in `Directory()` cannot do is exactly the core difficulty of this project — fuzzy pinyin matching and clarifying questions for homophonous Chinese names. **The roster and the decisions stay entirely on this machine**; names and numbers are never announced before the transfer.

![Cover: four layers (telephony / AGI service / decision core / roster) × five stages (capture · transcribe · narrow · decide · dispatch)](assets/cover-en.png)

> Linked documentation under `docs/` is currently written in Chinese.

## Who it's for

| Scenario | Support |
|---|---|
| Speaking a Chinese name / department → extension on FreePBX | ✅ This project's target scenario |
| Works right after cloning | ❌ Reference implementation; you must wire userman (FreePBX's user directory) / dialplan / the 19 sound files yourself |
| English names, multiple languages | ❌ Chinese only for now |
| Fully off-device voice | ⚠️ Only speech-to-text (STT) goes off-device (ElevenLabs; `.env` can switch to OpenRouter / Gemini); decisions are 100% local |
| High concurrency | ❌ At most 4 concurrent calls; sessions time out and are swept after 20 s (see Known limitations) |
| Commercial integration | ⚠️ AGPL-3.0-or-later — a copyleft (viral) license; read [`LICENSE`](LICENSE) first before integrating |

## Requirements

| Requirement | Notes |
|---|---|
| FreePBX / Asterisk 22+ | Paste the dialplan into `extensions_custom.conf`; the roster comes from FreePBX userman |
| `uv` + Python 3.11 | The deployment tree's `.venv` is created by `uv sync` |
| Outbound 443 (`elevenlabs-realtime` uses WSS to `api.elevenlabs.io`; batch providers use HTTPS only: `elevenlabs-batch` to `api.elevenlabs.io`, `openrouter` to `openrouter.ai`, `gemini` to `generativelanguage.googleapis.com`) | The only external dependency; if it can't connect, every call goes `fallback` → operator. Batch providers also probe model/key/network at startup and refuse to start on failure; calls during that time go to the operator via the dialplan `AGISTATUS` safety net (see [`deploy.md`](docs/deploy.md#start-canary) §8) |
| `ELEVENLABS_API_KEY` | Only in the deployment tree's `.env`: mode 600, never committed |
| `OPENROUTER_API_KEY` | Only when `AGI_STT_PROVIDER=openrouter`; same `.env` rules (mode 600, never committed) |
| `GEMINI_API_KEY` | Only when `AGI_STT_PROVIDER=gemini`; same `.env` rules (mode 600, never committed) |
| Read-only DB access | `/etc/freepbx.conf` readable, or the four `DBN_MYSQL_*` keys in `.env`; if neither works the server refuses to start |
| Writable `recordings/` | `Record()` / `MixMonitor()` does not create directories; missing = recording fails |

## Call flow

```
1. dialplan plays welcome, Record() captures audio; AGI start registers the session and returns immediately
2. dialplan plays processing; AGI result transcribes: `elevenlabs-realtime` (streaming) reads the tail of the bypass wav (the MixMonitor side recording), while batch providers (`elevenlabs-batch` / `openrouter` / `gemini`) read the whole `Record()` main file
3. AGI sends the WAV to STT → transcript (the only outbound hop; ElevenLabs Realtime, or a batch provider via `.env`)
4. core normalizes, converts to pinyin and fuzzy sounds locally → narrows the roster to a few candidates (at most 20 enter the decision)
5. decide() returns one of six actions: route / route_dept / ask / retry / fallback / hangup
6. dialplan routes on DBN_*, plays the next prompt, or sends to the operator
```

- **AGI (Asterisk Gateway Interface) only does STT + decisions**: capturing audio, playback, transfers and turn counting all live in dialplan — cross-turn state exists in exactly one place, and when AGI breaks dialplan still has the `AGISTATUS` safety net.
- **No language model in the decision layer**: `decide()` takes no delegation parameter; the candidate list never leaves the machine, and matching is pure pinyin and string comparison, done locally in an instant.
- **Refuses to guess**: when candidates cannot be told apart by pronunciation, the first round asks for the department or the full name; if the second round is still unresolved, the call goes to the operator (decision order in [`docs/decision-logic.md`](docs/decision-logic.md), Chinese).

## Try it locally, no PBX needed

You can watch the decision layer work before deploying anything (no PBX, no API key; runs on
the 40-person synthetic roster):

```bash
uv run python demo.py       # fixed cases: transcript → normalize → candidates → decision, printed layer by layer
uv run python trace.py "我要找业务部的汪伟"   # single-sentence debugging: one sentence's intermediate results at each layer
```

Once the output looks right, continue with the deployment below.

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

`AGI_PBX_DB=1` means the roster comes from FreePBX userman; `AGI_SOURCE_DIRECTORY` is the
name of the directory you actually created in userman (`Test Directory` in the example is just
a placeholder).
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

On the dev machine (the one with the repo and `uv`), validate the format first, then upload:

```bash
uv run scripts/check_sounds.py <dir>
scp <dir>/*.wav root@<pbx>:/var/lib/asterisk/sounds/dbn/zh/
```

Expect: `OK: 19 個音檔齊全且格式正確`; on the PBX `ls /var/lib/asterisk/sounds/dbn/zh/*.wav | wc -l` prints `19`.

**6. Start and verify the canary** (10 s)

```bash
scripts/agi.sh start
tail -n 5 out/agi.log
```

Expect: `started pid <pid>  listen 127.0.0.1:4573` and
`roster: source='…' people=N aliases=M departments=D`. This step is the canary: the
`roster:` line in the log confirms the roster loaded correctly.

The service is now running, but **calls do not reach it yet** — the dialplan is not pasted
in. Three finishing steps live in [`deploy.md`](docs/deploy.md): `data/aliases.json` in
userman mode (step 5), the dialplan snippet (step 7), and a smoke-test call (step 9).

## STT providers and models

Four STT providers are supported:

- **`elevenlabs-realtime`** — default when unset; streaming, transcribes while capturing
- **`elevenlabs-batch`** — batch; transcribes the whole file after capture ends
- **`openrouter`** — batch; model required, no default
- **`gemini`** — batch; model required, no default (`AGI_STT_MODEL`, e.g. `gemini-transcribe-1`)

The recommended configuration is `gemini` + `gemini-transcribe-1`: it makes no
assumptions about the caller's endpoint type and puts acoustic fidelity first; live-test results are in
[`docs/stt.md`](docs/stt.md) (Chinese). Batch providers probe the model, key and outbound network at
startup and refuse to start on failure; calls arriving during that time go to the operator via
the dialplan `AGISTATUS` safety net (see [`docs/deploy.md`](docs/deploy.md#start-canary) §8).
`elevenlabs-realtime` is fast and accurate, but it needs
echo cancellation on the caller's endpoint — traditional handsets and outside lines don't
have it, prompt echo can leak into recognition and even cause a wrong transfer, so **use a
batch provider when answering outside lines**.

The support matrix, live comparison, recognition transcripts, switching syntax and the
SOP for testing a new model live in [`docs/stt.md`](docs/stt.md) (Chinese).

## Known limitations

- **Real STT error rate is unmeasured**: how accurate Chinese-name recognition is on 8 kHz
  telephony band depends on your own recordings — every number in this repo comes from
  synthetic data and should only be read as a regression signal.
- **No name playback**: the "did you mean Wang Wei?" confirmation before transferring is
  not provided yet (the `disclose_names` flag and the four fixed prompts are unimplemented;
  see [`sounds.md`](docs/sounds.md)).
- **keyterms not enabled**: feeding the roster as recognition hints to STT is not on yet;
  the actual effect awaits an A/B test.
- **Traffic cap**: at most 4 concurrent calls in processing; more traffic falls straight to
  the operator (not a hangup).
- **Recordings cleared within 20 seconds**: a session's temporary wav files are deleted by
  the sweeper; after a hard kill (`kill -9`) there is no external cleaner.

Full list and failure observability in [`docs/evaluation.md#limits`](docs/evaluation.md#limits).

## Documentation map

- **Deploy**
  - prerequisites and the 10-step main line [`docs/deploy.md`](docs/deploy.md)
  - dialplan snippet [`docs/dialplan.md#snippet`](docs/dialplan.md#snippet)
  - the 19 prompts [`docs/sounds.md`](docs/sounds.md)
- **Operate**
  - start/stop and health [`docs/operations.md`](docs/operations.md)
  - roster changes [`operations.md#roster`](docs/operations.md#roster)
  - log growth and cleanup [`operations.md#logs`](docs/operations.md#logs)
  - 20-call scripts [`docs/calls.md`](docs/calls.md)
- **Understand and change rules**
  - architecture and privacy [`docs/architecture.md`](docs/architecture.md)
  - decision order and thresholds [`docs/decision-logic.md`](docs/decision-logic.md)
  - AGI contract [`docs/agi-protocol.md`](docs/agi-protocol.md)
  - dev environment and regression discipline in [`CONTRIBUTING.md`](CONTRIBUTING.md)
- **STT providers and models**: support matrix, live comparison, switching and the
  testing SOP in [`docs/stt.md`](docs/stt.md) (Chinese)
- **Look up terms**: fields, enums, constants and abbreviations [`GLOSSARY.md#abbreviations`](GLOSSARY.md#abbreviations)

## License & provenance

AGPL-3.0-or-later (see [`LICENSE`](LICENSE)). This repo is a public extraction of an internal PoC;
the roster and test data are synthetic. Third-party dependencies: `pypinyin` / `rapidfuzz` (MIT),
`opencc-python-reimplemented` (Apache-2.0), `httpx` (BSD-3-Clause), `pymysql` (MIT).
Security reports in [`SECURITY.md`](SECURITY.md), changelog in
[`CHANGELOG.md`](CHANGELOG.md), next steps in [`ROADMAP.md`](ROADMAP.md).
