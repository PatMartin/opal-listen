# OPAL Listen — configuration reference

One implementation serves every surface: the REST API is authoritative, and the
CLI (`opal listen ...`) and the web console (`/ui/opal-listen.html`) are clients
of it. Embedding applications inject `AppSettings`/`ListenerService` directly
into `create_app(...)`; no code path has its own configuration logic.

## The two layers

| Layer | What | Where it lives |
| --- | --- | --- |
| **Process (deployment) config** | host/port, data dir, logging, CORS, model path, event transport, secrets | YAML `service.yaml` + `OPAL_LISTENER_*` env (+ optional `.env`) |
| **Domain (application) config** | wakewords, intents, slots, profiles, runtime settings | SQLite (live store); YAML catalogs seed an empty database; `OpalConfigSnapshot` JSON envelopes save/load it |

The REST/CLI `config` operations (`save`, `load`, `validate`, `setting ...`)
manage the domain layer. The process layer changes via its file and env vars;
it is never written by the API.

## Precedence

From highest to lowest — a higher source wins over everything below it:

```
CLI / invocation arguments          (--host, --port, --config, --log-level, --data-dir)
OS environment variables            OPAL_LISTENER_*
.env file                           ./.env (or --env-file / $OPAL_DOTENV_FILE)
YAML service config                 $OPAL_LISTENER_CONFIG or ./config/service.yaml
Application defaults                AppSettings field defaults
```

For **runtime settings** the chain is analogous:

```
OS environment / .env overlay       OPAL_LISTENER_<SETTING_NAME>
Persisted override                  settings table (config setting set)
Registered default                  settings_registry
```

Rules:

- Only *explicitly supplied* CLI arguments override anything — flags you don't
  pass never shadow the file or environment.
- `dotenv.prepare()` loads `.env` with `override=False`: real environment
  variables — including empty strings — are never overwritten by the file.
- Environment/dotenv overlays for runtime settings are **never persisted**:
  they mask the persisted value at runtime and appear in
  `GET /api/v1/config/setting/{key}` as `source: "environment" | "dotenv"`
  (with a `masked_override` warning when a persisted value exists).

## Service config file (`service.yaml`)

Discovery order: `$OPAL_LISTENER_CONFIG`, else `./config/service.yaml` when it
exists, else defaults only. The file holds a flat `service:` mapping of
`AppSettings` fields (a bare top-level mapping is also accepted):

```yaml
service:
  host: 127.0.0.1
  port: 42001
  log_level: INFO              # INFO | WARN | DEBUG | TRACE | NONE | ERROR
  data_dir: ./var
  # config_dir: opal_listener/config   # seed catalogs for a fresh database
  # vosk_model_path: /resources/vosk/models/vosk-model-small-en-us-0.15
  cors_origins: ["http://localhost:5173"]
  # say_mount_path: /say       # mount opal-say in-process; empty disables
  # opal_event_url: http://127.0.0.1:42000
  # event_transport: http      # http | zmq ('both' is rejected)
  # xpub_url: tcp://127.0.0.1:5555
```

- Unknown keys are rejected at startup (typos fail loudly).
- `api_token` and `opal_event_token` are **rejected** in the file — secrets are
  environment-only so credentials can't be committed into persistent config.
- A missing file is fine when discovered by default; a missing file referenced
  by `OPAL_LISTENER_CONFIG` or `--config` is a startup error.

## Environment variables

Process config (`AppSettings`, prefix `OPAL_LISTENER_`; the CLI target is
`OPAL_LISTEN_API_URL`, no `ER`):

| Variable | Default | Purpose |
| --- | --- | --- |
| `OPAL_LISTENER_CONFIG` | `./config/service.yaml` if present | YAML service config file |
| `OPAL_LISTENER_HOST` | `127.0.0.1` | Bind address |
| `OPAL_LISTENER_PORT` | `42001` | Bind port |
| `OPAL_LISTENER_LOG_LEVEL` | unset (uvicorn default) | Python logging level |
| `OPAL_LISTENER_DATA_DIR` | `var` | SQLite + managed snapshot directory |
| `OPAL_LISTENER_DATABASE_FILE` | `opal_listener.db` | Database file name |
| `OPAL_LISTENER_CONFIG_DIR` | packaged `opal_listener/config` | YAML seed catalogs |
| `OPAL_LISTENER_VOSK_MODEL_PATH` | `/resources/vosk/models/vosk-model-small-en-us-0.15` | Vosk model directory |
| `OPAL_LISTENER_CORS_ORIGINS` | `*` | Comma list or JSON array |
| `OPAL_LISTENER_MAX_UPLOAD_BYTES` | `10485760` | WAV upload cap |
| `OPAL_LISTENER_MAX_TRANSCRIBE_BYTES` | `134217728` | WAV upload cap for `/api/v1/transcribe` |
| `OPAL_LISTENER_REACTION_LOG_MAX_BYTES` | `1048576` | Reaction journal truncation size |
| `OPAL_LISTENER_SEED_ON_EMPTY` | `true` | Seed an empty database at startup |
| `OPAL_LISTENER_SAY_MOUNT_PATH` | unset | In-process opal-say mount prefix |
| `OPAL_LISTENER_API_TOKEN` | unset | Bearer credential; unset = auth disabled |
| `OPAL_LISTENER_XPUB_URL` / `OPAL_EVENT_XPUB_URL` | `tcp://127.0.0.1:5555` | ZMQ event target |
| `OPAL_LISTENER_OPAL_EVENT_URL` / `OPAL_EVENT_API_URL` | `http://127.0.0.1:42000` | opal-event REST endpoint |
| `OPAL_LISTENER_OPAL_EVENT_TOKEN` / `OPAL_EVENT_API_TOKEN` | unset | opal-event credential |
| `OPAL_LISTENER_EVENT_TRANSPORT` / `OPAL_EVENT_TRANSPORT` | `http` | `http` or `zmq` |
| `OPAL_LISTENER_API_URL`→`OPAL_LISTEN_API_URL` | `http://localhost:42001` | CLI's REST base URL |

**Runtime setting overlays:** every registered runtime setting also accepts
`OPAL_LISTENER_<SETTING_NAME>` — e.g. `OPAL_LISTENER_COOLDOWN_MS`,
`OPAL_LISTENER_INTENT_DISPATCH`, `OPAL_LISTENER_AUDIO_DEVICE`. The overlay is
validated like a stored write; an invalid overlay is ignored and reported
(`invalid_overlay` warning on the setting record and in `config validate`),
never silently applied. Overlays affect the effective value at runtime and in
`GET /api/v1/config/setting/` responses; they are never written to the database
and never appear in snapshots or YAML exports.

`OPAL_LISTENER_VOSK_MODEL_PATH` plays both roles: it sets the deployment default
for the `vosk_model_path` setting *and* acts as its overlay. Both resolve to the
same effective value, so behavior is consistent.

## Dotenv (`.env`)

Optional convenience for local development — nothing requires it.

- CLI and service entry points load `./.env` by default (`--env-file FILE`,
  `--no-env-file`, or `$OPAL_DOTENV_FILE`/`$OPAL_NO_DOTENV` to steer).
- A missing `.env` is *generated* with the resolved baseline (defaults + YAML
  values; secrets are written as redacted comments). The generated header warns
  that active entries take precedence over later config-file edits.
- Real environment variables always win over `.env` entries (`override=False`).
- `.env` is git-ignored; `.env.example` documents every variable and is safe to
  commit. Embedding via `create_app()` never touches dotenv.

## Stored vs effective configuration

- **Stored (persistent desired)** — the SQLite rows, exported by
  `config save` / YAML catalogs. Snapshots and exports contain *only* stored
  values plus registered defaults; env overlays and secrets never leak into them.
- **Effective (runtime)** — stored values with valid overlays applied; this is
  what the recognition pipeline uses and what `value` / `OpalSettingsMap` report.

`SettingRead` carries provenance: `configured_value` (stored), `value`
(effective), `source` (`default` | `persisted` | `dotenv` | `environment`),
`has_override`, `is_default`, `restart_required`, `pending_restart`, and
`warnings` (`masked_override`, `invalid_overlay`).

## Persistence semantics

- `config save` → `OpalConfigSnapshot` envelope (managed store is
  `data_dir/managed_config_snapshot.json`, written atomically via temp+rename;
  a failed write keeps the previous snapshot).
- `config load` → full replacement inside one transaction; the result must
  compile and pass engine checks before commit — a failed load changes nothing.
  `If-Match` (strong config revision) is mandatory: 428 missing / 412 stale.
- `config setting put` validates the single key against the registry, then the
  whole resulting configuration must compile — invalid states can't be written.
- Settings with `restart_required` (currently `auto_start_listener`) report
  `pending_restart` when the desired effective value diverges from the running
  one; an environment-masked restart-only setting reports `masked`, not
  `pending_restart`.

## Settings requiring restart

| Setting | Why |
| --- | --- |
| `auto_start_listener` | Read once during `ListenerService.startup()` |

Everything else activates on the next configuration compile — including the
audio-capture keys (`audio_device`, `audio_capture_rate`, `audio_block_ms`),
which reopen the capture source when the pipeline is (re)started. Process-level
settings (host, port, CORS, model paths outside profiles, auth, event transport,
log level) always require a process restart — they configure the process itself.

## Secrets

- `OPAL_LISTENER_API_TOKEN`, `OPAL_LISTENER_OPAL_EVENT_TOKEN`: environment only.
- Never in YAML, snapshots, exports, `OpalSettingsMap`, logs, or error messages.
- `.env` is a convenience, not a secure store — protect or avoid it for real
  secrets; prefer real environment variables or an external secret provider.

## Embedded and multi-instance use

`create_app(settings=..., service=...)` accepts injected `AppSettings`; nothing
in the domain layer reads globals. `get_app_settings()` is the cached accessor
used by entry points — inject instead of mutating env when embedding. Two
independently configured `AppSettings`/`ListenerService` instances coexist in
one process (see `tests/test_config_architecture.py`).
