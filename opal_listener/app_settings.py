"""Process-level configuration, distinct from DB-stored settings.

Precedence (highest first): explicit init arguments / CLI flags, OS environment
variables, the optional dotenv file (folded into the environment by dotenv.prepare,
never overriding real variables), the YAML service config, then built-in defaults.

YAML discovery: $OPAL_LISTENER_CONFIG, else ./config/service.yaml when present.
The file holds a flat `service:` mapping of AppSettings fields; secrets stay
environment-only and unknown keys are rejected.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any

import yaml
from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import (
    BaseSettings,
    NoDecode,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

from opal_listener.logging_config import LogLevel

PACKAGE_DIR = Path(__file__).resolve().parent

CONFIG_FILE_VAR = "OPAL_LISTENER_CONFIG"
DEFAULT_CONFIG_FILE = Path("config/service.yaml")

# Secret material is environment-only; naming these fields in the YAML file is a hard
# error so a credential can never be committed into the persistent configuration file.
SECRET_FIELDS = frozenset({"api_token", "opal_event_token"})


class ServiceConfigError(ValueError):
    """Raised for an unreadable, malformed or semantically invalid service config file."""


def _config_file_path() -> Path | None:
    env = os.environ.get(CONFIG_FILE_VAR)
    if env:
        return Path(env).expanduser()
    return DEFAULT_CONFIG_FILE if DEFAULT_CONFIG_FILE.is_file() else None


def _load_service_yaml() -> dict[str, Any]:
    """Read and validate the YAML service config; {} when no file applies."""
    path = _config_file_path()
    if path is None:
        return {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ServiceConfigError(f"cannot read service config {path}: {exc}") from exc
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ServiceConfigError(f"{path}: invalid YAML: {exc}") from exc
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ServiceConfigError(f"{path}: top level must be a mapping")
    section = raw.get("service", raw)
    if not isinstance(section, dict):
        raise ServiceConfigError(f"{path}: 'service' must be a mapping")
    secrets = sorted(str(k) for k in section if k in SECRET_FIELDS)
    if secrets:
        raise ServiceConfigError(
            f"{path}: {', '.join(secrets)} must not be stored in the config file; "
            "set the matching environment variable(s) instead"
        )
    unknown = sorted(str(k) for k in section if k not in AppSettings.model_fields)
    if unknown:
        raise ServiceConfigError(f"{path}: unknown service config key(s): {', '.join(unknown)}")
    return dict(section)


class _ServiceYamlSource(PydanticBaseSettingsSource):
    """Settings source contributing YAML service-config values (below env, above defaults)."""

    def __init__(self, settings_cls: type[BaseSettings]) -> None:
        super().__init__(settings_cls)
        self._values = _load_service_yaml()

    def get_field_value(self, field: Any, field_name: str) -> tuple[Any, str, bool]:
        return self._values.get(field_name), field_name, False

    def __call__(self) -> dict[str, Any]:
        return {k: v for k, v in self._values.items() if k in self.settings_cls.model_fields}


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OPAL_LISTENER_", extra="ignore")

    data_dir: Path = Path("var")
    database_file: str = "opal_listener.db"
    config_dir: Path = PACKAGE_DIR / "config"
    vosk_model_path: str = "/resources/vosk/models/vosk-model-small-en-us-0.15"
    host: str = "127.0.0.1"
    port: int = 42001
    # When set (e.g. "/say") and the opal-say package is importable, mount the
    # OPAL Say ASGI app in-process at this prefix — one process serves both APIs
    # (say lives at <prefix>/api/v1/...). Empty disables the mount; listen then
    # runs standalone and say can be a separate service or absent entirely.
    say_mount_path: str = ""
    # NoDecode: pydantic-settings would otherwise require a JSON array from the environment,
    # while generated .env files write a plain comma-separated list — both forms are accepted.
    cors_origins: Annotated[list[str], NoDecode] = ["*"]
    max_upload_bytes: int = 10 * 1024 * 1024
    # separate cap for /api/v1/transcribe: 128 MiB is about 70 minutes of 16 kHz mono
    max_transcribe_bytes: int = 128 * 1024 * 1024
    # reaction_log.jsonl is a transcript-bearing execution journal; it is truncated from the
    # top (oldest entries dropped) once it exceeds this size
    reaction_log_max_bytes: int = 1024 * 1024
    seed_on_empty: bool = True
    # Bearer credential for the OPAL BearerAuth contract (token_env in the shared kernel). Unset
    # disables authentication, which the kernel permits on loopback deployments; set it whenever
    # the service listens on a non-loopback interface. Never exposed in settings or exports.
    api_token: str | None = None
    # No OPAL_LISTENER_ prefix so the
    # server and CLI agree on the same event bus without separate configuration.
    xpub_url: str = Field(
        default="tcp://127.0.0.1:5555",
        validation_alias=AliasChoices("xpub_url", "OPAL_EVENT_XPUB_URL", "OPAL_LISTENER_XPUB_URL"),
    )
    # opal-event HTTP REST endpoint and credentials
    opal_event_url: str = Field(
        default="http://127.0.0.1:42000",
        validation_alias=AliasChoices("opal_event_url", "OPAL_EVENT_API_URL", "OPAL_LISTENER_OPAL_EVENT_URL"),
    )
    opal_event_token: str | None = Field(
        default=None,
        validation_alias=AliasChoices("opal_event_token", "OPAL_EVENT_API_TOKEN", "OPAL_LISTENER_OPAL_EVENT_TOKEN"),
    )
    # Event transport: "http" (default for opal-event REST) or "zmq". "both" is rejected at startup:
    # the same event would be delivered twice (opal-event does not deduplicate across transports).
    event_transport: str = Field(
        default="http",
        validation_alias=AliasChoices("event_transport", "OPAL_EVENT_TRANSPORT", "OPAL_LISTENER_EVENT_TRANSPORT"),
    )
    # Python logging level for the service process (None = uvicorn/default logging).
    log_level: LogLevel | None = None

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            _ServiceYamlSource(settings_cls),
            file_secret_settings,
        )

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _parse_cors_origins(cls, value: object) -> object:
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("["):
                try:
                    return json.loads(text)
                except ValueError:
                    pass  # fall through to the comma-separated form
            return [part.strip() for part in text.split(",") if part.strip()]
        return value

    @property
    def database_path(self) -> Path:
        return self.data_dir / self.database_file

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.database_path}"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)


def dotenv_baseline() -> dict[str, object]:
    """Values for a generated .env snapshot: YAML service config over built-in defaults.

    The OS environment is deliberately not consulted — the snapshot mirrors the
    persistent file configuration; real environment variables always win at runtime.
    """
    resolved = AppSettings.model_construct(**_load_service_yaml())
    baseline = {
        "OPAL_LISTENER_DATA_DIR": resolved.data_dir,
        "OPAL_LISTENER_DATABASE_FILE": resolved.database_file,
        "OPAL_LISTENER_CONFIG_DIR": resolved.config_dir,
        "OPAL_LISTENER_VOSK_MODEL_PATH": resolved.vosk_model_path,
        "OPAL_LISTENER_HOST": resolved.host,
        "OPAL_LISTENER_PORT": resolved.port,
        "OPAL_LISTENER_SAY_MOUNT_PATH": resolved.say_mount_path,
        "OPAL_LISTENER_CORS_ORIGINS": ",".join(resolved.cors_origins),
        "OPAL_LISTENER_MAX_UPLOAD_BYTES": resolved.max_upload_bytes,
        "OPAL_LISTENER_MAX_TRANSCRIBE_BYTES": resolved.max_transcribe_bytes,
        "OPAL_LISTENER_REACTION_LOG_MAX_BYTES": resolved.reaction_log_max_bytes,
        "OPAL_LISTENER_SEED_ON_EMPTY": resolved.seed_on_empty,
        "OPAL_LISTENER_API_TOKEN": "<set-a-token>",
        "OPAL_LISTENER_XPUB_URL": resolved.xpub_url,
        "OPAL_LISTENER_OPAL_EVENT_URL": resolved.opal_event_url,
        "OPAL_LISTENER_OPAL_EVENT_TOKEN": "<set-a-token>",
        "OPAL_LISTENER_EVENT_TRANSPORT": resolved.event_transport,
    }
    if resolved.log_level is not None:
        baseline["OPAL_LISTENER_LOG_LEVEL"] = resolved.log_level
    path = _config_file_path()
    if path is not None:
        baseline[CONFIG_FILE_VAR] = str(path)
    return baseline


@lru_cache
def get_app_settings() -> AppSettings:
    return AppSettings()
