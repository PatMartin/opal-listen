"""OPAL configuration architecture: YAML service config, precedence, setting overlays,
stored-vs-effective separation, and invocation overrides."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from opal_listener.app_settings import (
    CONFIG_FILE_VAR,
    DEFAULT_CONFIG_FILE,
    AppSettings,
    ServiceConfigError,
    _load_service_yaml,
    dotenv_baseline,
)
from opal_listener.dotenv import DOTENV_VALUES, prepare
from opal_listener.service.settings_registry import (
    configured_settings,
    effective_settings,
    setting_overlay,
)
from opal_listener.tests.conftest import etag_of, patch_settings

_CONFIG_ENV_VARS = (
    CONFIG_FILE_VAR,
    "OPAL_LISTENER_HOST",
    "OPAL_LISTENER_PORT",
    "OPAL_LISTENER_LOG_LEVEL",
    "OPAL_LISTENER_COOLDOWN_MS",
    "OPAL_LISTENER_INTENT_DISPATCH",
    "OPAL_LISTENER_AUTO_START_LISTENER",
    "OPAL_LISTENER_VOSK_MODEL_PATH",
    "OPAL_NO_DOTENV",
    "OPAL_DOTENV_FILE",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    # Save/restore by hand: prepare() and main() write os.environ directly, and
    # monkeypatch.delenv records no undo for vars absent at setup — so it cannot
    # clean env values those calls introduce.
    saved = {var: os.environ.get(var) for var in _CONFIG_ENV_VARS}
    for var in _CONFIG_ENV_VARS:
        os.environ.pop(var, None)
    DOTENV_VALUES.clear()
    monkeypatch.chdir(tmp_path)
    yield
    DOTENV_VALUES.clear()
    for var, value in saved.items():
        if value is None:
            os.environ.pop(var, None)
        else:
            os.environ[var] = value
    from opal_listener.app_settings import get_app_settings

    get_app_settings.cache_clear()


def _write_service_yaml(text: str, tmp_path: Path) -> Path:
    path = tmp_path / "config" / "service.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# --- service.yaml discovery and precedence ----------------------------------------------------


def test_service_yaml_applies(tmp_path: Path) -> None:
    _write_service_yaml("service:\n  host: 10.1.2.3\n  port: 8123\n  log_level: DEBUG\n", tmp_path)
    settings = AppSettings()
    from opal_listener.logging_config import LogLevel

    assert settings.host == "10.1.2.3" and settings.port == 8123
    assert settings.log_level == LogLevel.DEBUG


def test_service_yaml_bare_mapping_accepted(tmp_path: Path) -> None:
    _write_service_yaml("port: 8456\n", tmp_path)
    assert AppSettings().port == 8456


def test_env_overrides_yaml(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write_service_yaml("service:\n  port: 8123\n", tmp_path)
    monkeypatch.setenv("OPAL_LISTENER_PORT", "9777")
    assert AppSettings().port == 9777


def test_init_args_override_env_and_yaml(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write_service_yaml("service:\n  port: 8123\n", tmp_path)
    monkeypatch.setenv("OPAL_LISTENER_PORT", "9777")
    assert AppSettings(port=8001).port == 8001


def test_config_env_var_points_at_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    other = tmp_path / "elsewhere.yaml"
    other.write_text("service:\n  port: 8999\n", encoding="utf-8")
    monkeypatch.setenv(CONFIG_FILE_VAR, str(other))
    assert AppSettings().port == 8999


def test_explicit_missing_config_file_is_an_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv(CONFIG_FILE_VAR, str(tmp_path / "missing.yaml"))
    with pytest.raises(ServiceConfigError, match="cannot read"):
        AppSettings()


def test_malformed_yaml_is_an_error(tmp_path: Path) -> None:
    _write_service_yaml("service: [unclosed\n", tmp_path)
    with pytest.raises(ServiceConfigError, match="invalid YAML"):
        AppSettings()


def test_non_mapping_service_section_is_an_error(tmp_path: Path) -> None:
    _write_service_yaml("service: [a, b]\n", tmp_path)
    with pytest.raises(ServiceConfigError, match="must be a mapping"):
        AppSettings()


def test_unknown_keys_are_rejected(tmp_path: Path) -> None:
    _write_service_yaml("service:\n  prot: 8000\n", tmp_path)  # typo of 'port'
    with pytest.raises(ServiceConfigError, match="unknown service config key"):
        AppSettings()


@pytest.mark.parametrize("secret", ["api_token", "opal_event_token"])
def test_secret_fields_are_rejected_in_yaml(tmp_path: Path, secret: str) -> None:
    _write_service_yaml(f"service:\n  {secret}: s3cr3t\n", tmp_path)
    with pytest.raises(ServiceConfigError, match="must not be stored"):
        AppSettings()


def test_no_config_file_means_defaults(tmp_path: Path) -> None:
    assert AppSettings().port == 42001  # tmp cwd has no config/service.yaml
    assert _load_service_yaml() == {}


def test_dotenv_overrides_yaml(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Full chain: real env > .env > YAML > defaults."""
    _write_service_yaml("service:\n  port: 8123\n", tmp_path)
    (tmp_path / ".env").write_text("OPAL_LISTENER_PORT=8777\n", encoding="utf-8")
    prepare()
    assert AppSettings().port == 8777


def test_dotenv_baseline_reflects_yaml_not_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write_service_yaml("service:\n  port: 8123\n", tmp_path)
    monkeypatch.setenv("OPAL_LISTENER_PORT", "9777")
    baseline = dotenv_baseline()
    assert baseline["OPAL_LISTENER_PORT"] == 8123
    assert baseline[CONFIG_FILE_VAR] == str(DEFAULT_CONFIG_FILE)


# --- invocation overrides (python -m opal_listener) --------------------------------------------


def test_main_invocation_args_set_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from opal_listener.__main__ import main
    from opal_listener.app_settings import get_app_settings

    cfg = tmp_path / "svc.yaml"
    cfg.write_text("service:\n  port: 8555\n", encoding="utf-8")
    captured: dict[str, object] = {}

    class _FakeUvicorn:
        @staticmethod
        def run(*args: object, **kwargs: object) -> None:
            captured.update(kwargs)

    monkeypatch.setattr("opal_listener.__main__.uvicorn", _FakeUvicorn)
    get_app_settings.cache_clear()
    main(["--config", str(cfg), "--host", "192.168.1.5", "--port", "8600", "--no-env-file"])
    assert captured["host"] == "192.168.1.5" and captured["port"] == 8600
    assert os.environ["OPAL_LISTENER_CONFIG"] == str(cfg)
    assert os.environ["OPAL_LISTENER_HOST"] == "192.168.1.5"
    assert os.environ["OPAL_LISTENER_PORT"] == "8600"


# --- setting overlays: effective vs configured -------------------------------------------------


def test_env_overlay_masks_persisted_value(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    patch_settings(client, cooldown_ms="999")
    monkeypatch.setenv("OPAL_LISTENER_COOLDOWN_MS", "4242")
    read = client.get("/api/v1/config/setting/cooldown_ms").json()
    assert read["value"] == 4242 and read["configured_value"] == 999
    assert read["source"] == "environment" and read["is_default"] is False
    assert read["warnings"][0]["code"] == "masked_override"
    # the collection map carries effective native values
    assert client.get("/api/v1/config/setting/").json()["cooldown_ms"] == 4242
    # the running snapshot uses the overlay after recompile (env is a deployment input)
    client.app.state.listener.reload()
    assert client.app.state.listener.snapshot.settings["cooldown_ms"] == 4242


def test_overlay_is_never_persisted(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPAL_LISTENER_COOLDOWN_MS", "4242")
    snap = client.post("/api/v1/config/save", json={"destination": "response"}).json()["snapshot"]
    assert "cooldown_ms" not in snap["settings"]  # no persisted override -> nothing stored
    # a persisted override under an overlay still exports its stored value
    patch_settings(client, cooldown_ms="999")
    snap = client.post("/api/v1/config/save", json={"destination": "response"}).json()["snapshot"]
    assert snap["settings"]["cooldown_ms"] == 999


def test_dotenv_overlay_provenance(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".env").write_text("OPAL_LISTENER_COOLDOWN_MS=3210\n", encoding="utf-8")
    prepare(cwd=tmp_path)
    read = client.get("/api/v1/config/setting/cooldown_ms").json()
    assert read["value"] == 3210 and read["source"] == "dotenv"


def test_overlay_on_default_reports_overlay_source(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPAL_LISTENER_INTENT_DISPATCH", "local")
    read = client.get("/api/v1/config/setting/intent_dispatch").json()
    assert read["value"] == "local" and read["source"] == "environment"
    assert read["warnings"] is None  # nothing persisted: no mask, just an overlay


def test_invalid_overlay_falls_back_and_warns(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPAL_LISTENER_COOLDOWN_MS", "bogus")
    read = client.get("/api/v1/config/setting/cooldown_ms").json()
    assert read["value"] == 1500 and read["source"] == "default"
    assert read["warnings"][0]["code"] == "invalid_overlay"
    assert client.app.state.listener.snapshot.settings["cooldown_ms"] == 1500


def test_overlay_masked_edit_not_pending_restart(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """An environment-masked restart-only setting reports masked, not pending_restart — but the
    running-vs-effective divergence is still pending restart truth."""
    monkeypatch.setenv("OPAL_LISTENER_AUTO_START_LISTENER", "true")
    patch_settings(client, auto_start_listener="false")
    read = client.get("/api/v1/config/setting/auto_start_listener").json()
    assert read["restart_required"] is True
    assert read["source"] == "environment" and read["configured_value"] is False


def test_delete_under_overlay_keeps_overlay(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPAL_LISTENER_COOLDOWN_MS", "4242")
    etag = etag_of(client, "/api/v1/config/setting/")
    assert client.delete("/api/v1/config/setting/cooldown_ms", headers={"If-Match": etag}).status_code == 204
    read = client.get("/api/v1/config/setting/cooldown_ms").json()
    assert read["value"] == 4242 and read["source"] == "environment"


# --- resolver helpers --------------------------------------------------------------------------


def test_overlay_parsing_and_dotenv_source(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("OPAL_LISTENER_COOLDOWN_MS", "777")
    overlay = setting_overlay("cooldown_ms")
    assert overlay is not None and overlay.value == 777 and overlay.source == "environment"
    DOTENV_VALUES["OPAL_LISTENER_COOLDOWN_MS"] = "777"
    assert setting_overlay("cooldown_ms").source == "dotenv"  # type: ignore[union-attr]


def test_invalid_overlay_value_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPAL_LISTENER_COOLDOWN_MS", "bogus")
    overlay = setting_overlay("cooldown_ms")
    assert overlay is not None and overlay.value is None and overlay.error
    assert configured_settings({})["cooldown_ms"] == 1500
    assert effective_settings({})["cooldown_ms"] == 1500


def test_configured_vs_effective(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPAL_LISTENER_COOLDOWN_MS", "777")
    assert configured_settings({"cooldown_ms": "999"})["cooldown_ms"] == 999
    assert effective_settings({"cooldown_ms": "999"})["cooldown_ms"] == 777


# --- embedded-instance isolation ----------------------------------------------------------------


def test_independent_app_instances(tmp_path: Path) -> None:
    a = AppSettings(data_dir=tmp_path / "a", port=8101)
    b = AppSettings(data_dir=tmp_path / "b", port=8102)
    assert a.port != b.port and a.data_dir != b.data_dir
    from opal_listener.main import create_app

    with TestClient(create_app(a)), TestClient(create_app(b)):
        pass  # two independently configured apps coexist in one process
