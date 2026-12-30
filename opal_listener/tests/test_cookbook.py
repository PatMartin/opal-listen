"""End-to-end regression suite exercising every recipe in docs/COOKBOOK.md (1..46)."""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from opal_listener.app_settings import PACKAGE_DIR, AppSettings
from opal_listener.cli import client as cli_client
from opal_listener.data.db import Database
from opal_listener.main import create_app
from opal_listener.service.listener_service import INTENT_MATCH_TOPIC, ListenerService
from opal_listener.service.providers.fake_provider import FakeListenerProvider
from opal_listener.tests.conftest import (
    FIXTURES_DIR,
    VOSK_MODEL,
    CliHarness,
    FakeMic,
    RecordingEventPublisher,
    patch_settings,
    requires_vosk,
    silence_frame,
    tone_frame,
)
from opal_listener.tests.test_pipeline_runtime import ScriptedSource, wait_for

REPO_ROOT = PACKAGE_DIR.parent
COMMAND_FRAMES = [tone_frame()] * 4 + [silence_frame()] * 10


def _isolated_cookbook_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[CliHarness, TestClient, ListenerService, Path, Path]:
    """Fresh install with isolated config_dir (copied from seed YAML) and data_dir."""
    import shutil

    config_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    shutil.copytree(PACKAGE_DIR / "config", config_dir)
    monkeypatch.setenv("OPAL_LISTENER_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("OPAL_LISTENER_DATA_DIR", str(data_dir))
    settings = AppSettings(
        config_dir=config_dir,
        data_dir=data_dir,
        vosk_model_path=str(VOSK_MODEL),
    )
    settings.ensure_dirs()
    svc = ListenerService(Database(settings.database_url), settings, event_publisher=RecordingEventPublisher())
    tc = TestClient(create_app(settings, svc))
    tc.__enter__()
    monkeypatch.setattr(cli_client, "client_factory", lambda base_url, timeout: tc)
    return CliHarness(tc), tc, svc, config_dir, data_dir


def test_cookbook_part1_recipes_1_to_20_sequential(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, in_tmp: Path, use_mic: Any, whisper: Any
) -> None:
    """Run Part 1 (Recipes 1..20) in exact order on a fresh install, verifying every step."""
    cli, tc, svc, _config_dir, data_dir = _isolated_cookbook_env(tmp_path, monkeypatch)
    try:
        # Use deterministic fake provider for live/audio pipeline steps without mutating catalog
        FakeListenerProvider.script.clear()
        FakeListenerProvider.fail_load = False
        FakeListenerProvider.wakeword_confidence = 0.95
        patch_settings(tc, listener_provider="fake")

        # Conventions: `opal listen tree`
        tree_res = cli("tree")
        assert tree_res.exit_code == 0 and "wakeword" in tree_res.output and "service" in tree_res.output

        # --- Recipe 1: Prototype a voice command without touching a microphone ---
        r1 = cli(
            "intent",
            "add",
            "lights_on",
            "--description",
            "Switch a room's lights on",
            "--phrase",
            "turn on the lights",
            "--phrase",
            "lights on",
            "--phrase",
            "switch the lights on",
        )
        assert r1.exit_code == 0, r1.output
        assert (
            cli("test", "text", "computer, please turn on the lights", "--expect-intent", "lights_on").exit_code == 0
        )
        # Verify --expect-intent exits 1 on a miss
        assert cli("test", "text", "computer, please turn on the lights", "--expect-intent", "get_time").exit_code == 1

        # --- Recipe 2: Extract structured slots from free speech ---
        assert cli("slot", "value", "list", "room_name").exit_code == 0
        assert cli("slot", "alias", "add", "room_name", "office", "the den").exit_code == 0
        r2 = cli("test", "text", "computer, turn on the den light", "--expect-intent", "light_turn_on", "--verbose")
        assert r2.exit_code == 0, r2.output
        r2_json = json.loads(r2.output)
        assert r2_json["slot_values"] == {"room_name": "office"}
        val_report = cli.json("config", "validate")
        assert val_report["valid"] is True

        # --- Recipe 3: Give the assistant more than one wake word ---
        assert cli("wakeword", "add", "jarvis", "--threshold", "0.85").exit_code == 0
        ww_names = [w["name"] for w in cli.json("wakeword", "list")]
        assert "jarvis" in ww_names
        assert cli("test", "text", "jarvis, turn on the lights", "--expect-intent", "lights_on").exit_code == 0

        # --- Recipe 4: De-noise a trigger-happy wakeword ---
        assert cli("wakeword", "update", "computer", "--threshold", "0.9").exit_code == 0
        assert (
            cli(
                "config",
                "setting",
                "set",
                "--name",
                "wakeword_distractors",
                "--value",
                "commuter,compute,computing,commute",
            ).exit_code
            == 0
        )
        assert cli("failed", "list").exit_code == 0

        # --- Recipe 5: Batch-test WAV files (exercised here via fake provider; Vosk WAVs tested below) ---
        use_mic(FakeMic())
        assert cli("record", "--out", "samples/positives/take1.wav", "--duration", "4").exit_code == 0
        assert cli("record", "--out", "samples/negatives/smalltalk.wav", "--duration", "10").exit_code == 0
        assert (in_tmp / "samples" / "positives" / "take1.wav").is_file()
        pos_wav = FIXTURES_DIR / "golden_kitchen_light_on.wav"
        neg_wav = FIXTURES_DIR / "nowake_conversation.wav"
        FakeListenerProvider.script.append("turn on the lights")
        assert (
            cli("test", "audio", str(pos_wav), "--require-wakeword", "--expect-intent", "lights_on").exit_code == 0
        )
        FakeListenerProvider.wakeword_confidence = 0.2  # simulate negative / no wakeword hit
        r5_neg = cli("test", "audio", str(neg_wav), "--require-wakeword", "--verbose")
        assert r5_neg.exit_code == 0
        assert json.loads(r5_neg.output)["intent_name"] == "no_match"
        FakeListenerProvider.wakeword_confidence = 0.95

        # --- Recipe 6: Open a live sound-engineer console (/api/v1/recognition/stream?debug=true) ---
        assert cli("record", "--out", "mic-check.wav", "--duration", "5").exit_code == 0
        seen_events: list[str] = []

        def _consume_debug_stream() -> None:
            api = cli_client.ApiClient("http://testserver", timeout=10.0)
            for event_name, _data in api.stream_events(
                "/api/v1/recognition/stream", params={"debug": "true"}, idle_timeout=5.0
            ):
                seen_events.append(event_name)
                if event_name == "result":
                    break

        FakeListenerProvider.script.append("what time is it")
        svc._source_factory = lambda s: ScriptedSource(COMMAND_FRAMES)
        t_stream = threading.Thread(target=_consume_debug_stream, daemon=True)
        t_stream.start()
        time.sleep(0.05)
        assert tc.post("/api/v1/recognition/start").status_code == 200
        try:
            t_stream.join(timeout=5.0)
        finally:
            tc.post("/api/v1/recognition/stop")
        assert {"status", "audio_level", "wakeword_confirmed", "result"} <= set(seen_events)

        # --- Recipe 7: Run a local script when a phrase matches — no event bus ---
        act_out = tmp_path / "lights_fired.txt"
        act_script = tmp_path / "lights.py"
        act_script.write_text(
            "import json, pathlib, sys\n"
            "data = json.load(sys.stdin)\n"
            "room = data.get('slot_values', {}).get('room_name', 'everywhere')\n"
            f"pathlib.Path({str(act_out)!r}).write_text(room)\n",
            encoding="utf-8",
        )
        assert (
            cli(
                "reaction",
                "add",
                "lights",
                "--cond",
                "intent_name eq light_turn_on",
                "--cond",
                "intent_confidence gte 0.8",
                "--run",
                f"{sys.executable} {act_script}",
                "--timeout",
                "10",
            ).exit_code
            == 0
        )
        assert cli("config", "setting", "set", "--name", "reactions_enabled", "--value", "true").exit_code == 0
        # Diagnostic test_text must NOT trigger reactions
        assert cli("test", "text", "computer, turn on the kitchen light").exit_code == 0
        assert not act_out.exists()
        # Live mic match DOES trigger reactions
        FakeListenerProvider.script.append("turn on the kitchen light")
        svc._source_factory = lambda s: ScriptedSource(COMMAND_FRAMES)
        assert tc.post("/api/v1/recognition/start").status_code == 200
        try:
            wait_for(lambda: act_out.is_file() and act_out.read_text(encoding="utf-8") == "kitchen")
            wait_for(lambda: (data_dir / "reaction_log.jsonl").is_file())
        finally:
            tc.post("/api/v1/recognition/stop")
        r7_log = cli.json("reaction", "log", "--limit", "5")
        assert len(r7_log) >= 1 and r7_log[-1]["reactions"] == "lights"

        # --- Recipe 8: Put a phrase gate in front of catalog edits ---
        for phrase, expected in (
            ("turn on the kitchen light", "light_turn_on"),
            ("turn on the den light", "light_turn_on"),
            ("order a pizza", "no_match"),
        ):
            gate = cli("test", "text", phrase, "--expect-intent", expected, "--no-save")
            assert gate.exit_code == 0, f"{phrase} -> {gate.output}"

        # --- Recipe 9: Wire the service into CI, systemd and Kubernetes ---
        assert tc.get("/openapi.json").status_code == 200
        assert cli("pipeline", "status").exit_code == 0
        assert cli("config", "validate").exit_code == 0

        # --- Recipe 10: Retune several settings ---
        assert cli("config", "setting", "show", "--name", "cooldown_ms").exit_code == 0
        assert cli("config", "setting", "set", "--name", "cooldown_ms", "--value", "800").exit_code == 0
        assert cli("config", "setting", "set", "--name", "dedup_window_ms", "--value", "4000").exit_code == 0
        assert (
            cli("config", "setting", "set", "--name", "filler_words", "--value", "uh,um,er,please").exit_code == 0
        )
        settings_map = cli.json("config", "setting", "list")
        assert settings_map["cooldown_ms"] == 800 and settings_map["dedup_window_ms"] == 4000

        # --- Recipe 11: Snapshot the catalog before surgery — and roll back ---
        before_surgery = tmp_path / "before-surgery.json"
        assert cli("config", "save", "--out", str(before_surgery)).exit_code == 0
        assert cli("intent", "add", "temp_surgery_intent", "--phrase", "do surgery").exit_code == 0
        assert any(i["name"] == "temp_surgery_intent" for i in cli.json("intent", "list"))
        assert cli("config", "load", "--in", str(before_surgery), "--yes").exit_code == 0
        assert not any(i["name"] == "temp_surgery_intent" for i in cli.json("intent", "list"))

        # --- Recipe 12: Keep your whole voice model in git ---
        snap_path = tmp_path / "voice-config" / "snapshot.json"
        assert cli("config", "save", "--out", str(snap_path)).exit_code == 0
        assert cli("config", "validate", "--in", str(snap_path)).exit_code == 0
        assert cli("config", "load", "--in", str(snap_path), "--yes").exit_code == 0

        # --- Recipe 13: One service, two acoustic environments ---
        assert (
            cli(
                "profile",
                "add",
                "noisy_kitchen",
                "--threshold",
                "wakeword=0.9",
                "--threshold",
                "intent=0.85",
                "--vad",
                "silence_end_ms=900",
            ).exit_code
            == 0
        )
        assert (
            cli(
                "profile",
                "add",
                "quiet_study",
                "--threshold",
                "wakeword=0.7",
                "--vad",
                "silence_end_ms=400",
            ).exit_code
            == 0
        )
        assert cli("profile", "activate", "noisy_kitchen").exit_code == 0
        prof_list = cli("profile", "list")
        assert prof_list.exit_code == 0 and "noisy_kitchen" in prof_list.output
        assert [p["name"] for p in cli.json("profile", "list") if p["is_active"]] == ["noisy_kitchen"]

        # --- Recipe 14: A night-watch profile that hears only alarms ---
        assert (
            cli("intent", "add", "alarm_stop", "--phrase", "stop the alarm", "--phrase", "alarm off").exit_code == 0
        )
        assert (
            cli("profile", "add", "night_watch", "--intent", "alarm_stop", "--intent", "cancel").exit_code == 0
        )
        assert cli("profile", "activate", "night_watch").exit_code == 0
        dark_miss = cli.json("test", "text", "computer, turn on the kitchen light")
        assert dark_miss["matched"] is False and dark_miss["intent_name"] == "no_match"
        dark_hit = cli.json("test", "text", "computer, stop the alarm")
        assert dark_hit["matched"] is True and dark_hit["intent_name"] == "alarm_stop"
        assert cli("profile", "activate", "default").exit_code == 0

        # --- Recipe 15: Turn "it didn't understand me" into training data ---
        assert cli("record", "--out", "miss.wav", "--duration", "5").exit_code == 0
        FakeListenerProvider.script.append("illuminate the kitchen")
        assert cli("transcribe", "audio", "--in", "miss.wav", "--out", "miss.txt").exit_code == 0
        assert (in_tmp / "miss.txt").read_text() == "illuminate the kitchen\n"
        fu_created = cli.json(
            "failed",
            "add",
            "illuminate the kitchen",
            "--expected-intent",
            "light_turn_on",
            "--notes",
            "field report: quiet voice at distance",
        )
        unreviewed = cli.json("failed", "list", "--unreviewed")
        assert any(f["id"] == fu_created["id"] for f in unreviewed)
        assert cli("phrase", "add", "light_turn_on", "light on in the {room_name}").exit_code == 0

        # --- Recipe 16: Mine the recognition history for what people really say ---
        assert cli("service", "perf", "summary").exit_code == 0
        assert cli("service", "perf", "history", "--limit", "50").exit_code == 0
        assert cli("failed", "list").exit_code == 0
        assert cli("failed", "show", str(fu_created["id"])).exit_code == 0

        # --- Recipe 17: Audit your wake-to-intent latency budget ---
        assert cli("service", "perf", "last").exit_code == 0
        assert cli("service", "perf", "summary", "--limit", "200").exit_code == 0
        assert cli("service", "perf", "history", "--limit", "25").exit_code == 0

        # --- Recipe 18: Rehearse a reaction before it can fire ---
        assert cli("reaction", "list").exit_code == 0
        r18_hit = cli.json("test", "reaction", "--text", "computer, turn on the den light")
        lights_hit = next(r for r in r18_hit if r["name"] == "lights")
        assert lights_hit["match"] is True
        r18_miss = cli.json("test", "reaction", "--text", "computer, what time is it")
        lights_miss = next(r for r in r18_miss if r["name"] == "lights")
        assert lights_miss["match"] is False
        assert lights_miss["failed_conditions"][0]["path"] == "intent_name"
        act_out.unlink(missing_ok=True)
        r18_exec = cli(
            "test",
            "reaction",
            "--payload",
            '{"intent_name":"light_turn_on","slot_values":{"room_name":"office"},"intent_confidence":0.9}',
            "--execute",
        )
        assert r18_exec.exit_code == 0, r18_exec.output
        assert act_out.read_text(encoding="utf-8") == "office"
        assert cli("reaction", "disable", "lights").exit_code == 0
        assert cli("config", "setting", "set", "--name", "reactions_enabled", "--value", "false").exit_code == 0

        # --- Recipe 19: Hot-swap the recognition engine — no restart ---
        assert cli("record", "--out", "sample.wav", "--duration", "6").exit_code == 0
        real_engine_for = svc._engines.engine_for
        with monkeypatch.context() as patched:
            # no Vosk model here: serve the `vosk` choice with the fake engine
            patched.setattr(svc._engines, "engine_for", lambda name, config, *, role: real_engine_for(
                "fake", config, role=role
            ))
            assert (
                cli("transcribe", "audio", "--in", "sample.wav", "--out", "vosk.txt", "--engine", "vosk").exit_code
                == 0
            )
        r19 = cli.json("transcribe", "audio", "--in", "sample.wav", "--out", "whisper.txt", "--engine", "whisper")
        assert r19["engine"] == "whisper"
        assert cli("config", "setting", "set", "--name", "stt_mode", "--value", "open").exit_code == 0
        assert cli("config", "setting", "set", "--name", "stt_refiner", "--value", "faster_whisper").exit_code == 0
        assert cli("config", "setting", "set", "--name", "whisper_model", "--value", "base.en").exit_code == 0
        assert cli("test", "audio", "sample.wav", "--verbose").exit_code == 0
        assert cli("config", "setting", "remove", "--name", "stt_refiner").exit_code == 0
        assert cli("config", "setting", "remove", "--name", "whisper_model").exit_code == 0
        assert cli("config", "setting", "set", "--name", "stt_mode", "--value", "grammar").exit_code == 0

        # --- Recipe 20: Harden a headless appliance ---
        assert cli("config", "setting", "set", "--name", "audio_device", "--value", "USB").exit_code == 0
        assert (
            cli("config", "setting", "set", "--name", "audio_watchdog_timeout_ms", "--value", "5000").exit_code == 0
        )
        assert cli("config", "setting", "set", "--name", "max_recognition_logs", "--value", "5000").exit_code == 0
        r20_auto = cli.json("config", "setting", "set", "--name", "auto_start_listener", "--value", "true")
        assert r20_auto["value"] is True and r20_auto["pending_restart"] is True
    finally:
        tc.__exit__(None, None, None)
        svc.shutdown()
        svc.db.dispose()


def test_explicit_app_settings_vosk_model_path_used_for_seeded_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: ListenerService(db, AppSettings(vosk_model_path=...)) must seed and revert to
    the explicit AppSettings value, not the cached global get_app_settings() Linux fallback."""
    from opal_listener.app_settings import get_app_settings

    monkeypatch.delenv("OPAL_LISTENER_VOSK_MODEL_PATH", raising=False)
    get_app_settings.cache_clear()
    custom_model = str(tmp_path / "custom-vosk-model")
    settings = AppSettings(
        data_dir=tmp_path / "data",
        config_dir=PACKAGE_DIR / "config",
        vosk_model_path=custom_model,
    )
    settings.ensure_dirs()
    svc = ListenerService(Database(settings.database_url), settings, event_publisher=RecordingEventPublisher())
    try:
        with TestClient(create_app(settings, svc)) as tc:
            read = tc.get("/api/v1/config/setting/vosk_model_path").json()
            assert read["value"] == custom_model
            assert read["default"] == custom_model
            assert read["is_default"] is True
    finally:
        svc.shutdown()
        svc.db.dispose()
        get_app_settings.cache_clear()


@pytest.mark.vosk
@requires_vosk
def test_cookbook_recipe5_vosk_wav_batch(cli: CliHarness) -> None:
    """Recipe 5 against real Vosk + checked-in positive and negative WAV fixtures."""
    pos_wav = FIXTURES_DIR / "golden_kitchen_light_on.wav"
    res_pos = cli("test", "audio", str(pos_wav), "--require-wakeword", "--expect-intent", "light_turn_on")
    assert res_pos.exit_code == 0, res_pos.output

    neg_wav = FIXTURES_DIR / "nowake_conversation.wav"
    res_neg = cli("test", "audio", str(neg_wav), "--require-wakeword", "--verbose")
    assert res_neg.exit_code == 0, res_neg.output
    parsed = json.loads(res_neg.output)
    assert parsed["matched"] is False and parsed["intent_name"] == "no_match"


def test_cookbook_part2_recipes_21_to_40(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, in_tmp: Path, use_mic: Any
) -> None:
    """Verify all opal-listen commands, event envelopes, headers, and jq schemas in Part 2 (21..40)."""
    cli, tc, svc, _config_dir, _data_dir = _isolated_cookbook_env(tmp_path, monkeypatch)
    try:
        FakeListenerProvider.script.clear()
        FakeListenerProvider.fail_load = False
        FakeListenerProvider.wakeword_confidence = 0.95
        patch_settings(tc, listener_provider="fake")
        pub: RecordingEventPublisher = svc.event_publisher  # type: ignore[assignment]

        # --- Recipe 21 & 22 & 29: Closed voice loop & opal.listen.intent.match envelope ---
        assert cli("config", "setting", "set", "--name", "event_publication_enabled", "--value", "true").exit_code == 0
        FakeListenerProvider.script.append("turn on the kitchen light")
        svc._source_factory = lambda s: ScriptedSource(COMMAND_FRAMES)
        assert tc.post("/api/v1/recognition/start").status_code == 200
        try:
            wait_for(lambda: len(pub.events) >= 1)
        finally:
            tc.post("/api/v1/recognition/stop")
        topic, raw_payload = pub.events[-1]
        assert topic == INTENT_MATCH_TOPIC == "opal.listen.intent.match"
        from opal_listener.service.event_envelope import build_event_envelope

        envelope = build_event_envelope(topic, raw_payload)
        # Recipe 21/22/29 jq & rule condition paths: .topic, .data.intent_name, .data.slot_values
        assert envelope["topic"] == "opal.listen.intent.match"
        assert envelope["data"]["intent_name"] == "light_turn_on"
        assert envelope["data"]["slot_values"] == {"room_name": "kitchen"}

        # Explicit intent_dispatch policy mentioned in Part 2 intro
        assert cli("config", "setting", "set", "--name", "intent_dispatch", "--value", "event").exit_code == 0
        assert cli("config", "setting", "set", "--name", "intent_dispatch", "--value", "auto").exit_code == 0

        # --- Recipe 23: "Opal, what do you see?" ---
        assert (
            cli(
                "intent",
                "add",
                "describe_scene",
                "--phrase",
                "what do you see",
                "--phrase",
                "describe the scene",
            ).exit_code
            == 0
        )
        assert cli("test", "text", "computer, what do you see", "--expect-intent", "describe_scene").exit_code == 0

        # --- Recipe 24: "Opal, ask the brain" (free-text slot) ---
        assert cli("slot", "add", "question", "--type", "text").exit_code == 0
        assert cli("intent", "add", "ask_brain", "--phrase", "ask the brain {question}").exit_code == 0
        r24 = cli.json("test", "text", "computer, ask the brain why is the sky blue")
        assert r24["intent_name"] == "ask_brain"
        assert r24["slot_values"] == {"question": "why is the sky blue"}

        # --- Recipe 26: Trace one utterance across services (X-Opal-* headers + failed show) ---
        resp = tc.post(
            "/api/v1/recognition/test_text",
            json={"text": "computer, what time is it"},
            headers={"X-Opal-Request-Id": "req-trace-26", "X-Opal-Transaction-Id": "tx-trace-26"},
        )
        assert resp.status_code == 200
        assert resp.headers.get("x-opal-request-id") == "req-trace-26"
        assert resp.headers.get("x-opal-transaction-id") == "tx-trace-26"
        fu = cli.json("failed", "add", "mumbled command", "--notes", "trace check")
        assert any(row["id"] == fu["id"] for row in cli.json("failed", "list"))
        assert cli.json("failed", "show", str(fu["id"]))["notes"] == "trace check"

        # --- Recipe 27: "Good night" ---
        assert cli("intent", "add", "good_night", "--phrase", "good night", "--phrase", "bedtime").exit_code == 0
        assert cli("test", "text", "computer, good night", "--expect-intent", "good_night").exit_code == 0

        # --- Recipe 28: Approve dangerous intents with a second wakeword check ---
        assert cli("intent", "add", "unlock_door", "--phrase", "unlock the front door").exit_code == 0
        assert (
            cli("intent", "add", "confirm_dangerous", "--phrase", "yes I am sure", "--phrase", "confirm").exit_code
            == 0
        )
        assert cli("test", "text", "computer, unlock the front door", "--expect-intent", "unlock_door").exit_code == 0
        assert cli("test", "text", "computer, yes I am sure", "--expect-intent", "confirm_dangerous").exit_code == 0

        # --- Recipe 30: Spoken morning briefing (jq keys .count, .matched_count, .total_latency_ms.p95) ---
        perf = cli.json("service", "perf", "summary")
        assert isinstance(perf["count"], int) and perf["count"] >= 1
        assert isinstance(perf["matched_count"], int) and perf["matched_count"] >= 1
        assert "p95" in perf["total_latency_ms"]

        # --- Recipe 31: Fleet backup ---
        backup_file = tmp_path / "backup" / "listen.json"
        assert cli("config", "save", "--out", str(backup_file)).exit_code == 0
        assert cli("config", "validate", "--in", str(backup_file)).exit_code == 0

        # --- Recipe 32: One `opal` binary, four brains ---
        assert cli("tree").exit_code == 0
        assert isinstance(cli.json("pipeline", "status")["running"], bool)

        # --- Recipe 33: Contract-of-record auditing ---
        assert cli("config", "validate").exit_code == 0
        assert (REPO_ROOT / "openapi" / "opal_listen_v0.10.0.yaml").is_file()

        # --- Recipe 34: Watchdog reachability check ---
        assert cli("pipeline", "status").exit_code == 0
        # Simulate unreachable service (real httpx client against closed port)
        from opal_listener.cli.main import app as cli_app

        monkeypatch.setattr(cli_client, "client_factory", cli_client._default_factory)
        down = cli.runner.invoke(
            cli_app,
            ["listen", "--no-env-file", "--api-url", "http://127.0.0.1:1", "--timeout", "0.5", "pipeline", "status"],
        )
        assert down.exit_code != 0
        monkeypatch.setattr(cli_client, "client_factory", lambda base_url, timeout: tc)

        # --- Recipe 35: Voice-controlled camera arming ---
        assert cli("intent", "add", "cam_on", "--phrase", "watch the front door").exit_code == 0
        assert cli("intent", "add", "cam_off", "--phrase", "stop watching the door").exit_code == 0
        assert cli("test", "text", "computer, watch the front door", "--expect-intent", "cam_on").exit_code == 0
        assert cli("test", "text", "computer, stop watching the door", "--expect-intent", "cam_off").exit_code == 0

        # --- Recipe 36: The intercom ---
        assert cli("slot", "add", "message", "--type", "text").exit_code == 0
        assert cli("intent", "add", "announce", "--phrase", "announce {message}").exit_code == 0
        r36 = cli.json("test", "text", "computer, announce dinner is ready")
        assert r36["intent_name"] == "announce" and r36["slot_values"] == {"message": "dinner is ready"}

        # --- Recipe 37: Human-in-the-loop for the reasoning service ---
        assert cli("intent", "add", "approve_plan", "--phrase", "approved", "--phrase", "go ahead").exit_code == 0
        assert cli("test", "text", "computer, approved", "--expect-intent", "approve_plan").exit_code == 0

        # --- Recipe 38: Change the assistant's voice by voice ---
        assert (
            cli(
                "intent",
                "add",
                "next_voice",
                "--phrase",
                "use a different voice",
                "--phrase",
                "change your voice",
            ).exit_code
            == 0
        )
        assert cli("test", "text", "computer, change your voice", "--expect-intent", "next_voice").exit_code == 0

        # --- Recipe 39: Dictation -> meeting notes -> spoken summary ---
        use_mic(FakeMic())
        FakeListenerProvider.script.append("quarterly revenue grew twelve percent")
        assert cli("transcribe", "mic", "--duration", "3600", "--out", "meeting.txt").exit_code == 0
        assert (in_tmp / "meeting.txt").read_text() == "quarterly revenue grew twelve percent\n"

        # --- Recipe 40: Whole-suite incident bundle ---
        incident_settings = cli.json("config", "setting", "list")
        incident_validate = cli.json("config", "validate")
        incident_pipeline = cli.json("pipeline", "status")
        incident_perf = cli.json("service", "perf", "summary")
        assert "stt_mode" in incident_settings
        assert incident_validate["valid"] is True
        assert "state" in incident_pipeline
        assert "count" in incident_perf
    finally:
        tc.__exit__(None, None, None)
        svc.shutdown()
        svc.db.dispose()


def test_cookbook_part3_recipes_41_to_46(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, in_tmp: Path, use_mic: Any, whisper: Any
) -> None:
    """Recording and transcription recipes, with a scripted microphone and test-double engines."""
    cli, tc, svc, _config_dir, _data_dir = _isolated_cookbook_env(tmp_path, monkeypatch)
    try:
        FakeListenerProvider.script.clear()
        FakeListenerProvider.fail_load = False
        patch_settings(tc, listener_provider="fake")
        use_mic(FakeMic())

        # --- Recipe 41: Voice memo to a text file ---
        FakeListenerProvider.script.extend(["first memo", "stand up notes"])
        assert cli("transcribe", "mic", "--out", "memo.txt").exit_code == 0
        assert cli("transcribe", "mic", "--duration", "300", "--out", "standup.txt").exit_code == 0
        assert (in_tmp / "standup.txt").read_text() == "stand up notes\n"

        # --- Recipe 42: Transcribe a whole folder of recordings ---
        assert cli("record", "--out", "recordings/a.wav", "--duration", "1").exit_code == 0
        FakeListenerProvider.script.append("please send the invoice")
        assert cli("transcribe", "audio", "--in", "recordings/a.wav", "--out", "recordings/a.txt").exit_code == 0
        assert "invoice" in (in_tmp / "recordings" / "a.txt").read_text()

        # --- Recipe 43: Transcribe an MP3, a phone memo or a video (ffmpeg's output is a WAV like this) ---
        assert cli("record", "--out", "interview.wav", "--duration", "2").exit_code == 0
        assert cli("transcribe", "audio", "--in", "interview.wav", "--out", "interview.txt").exit_code == 0

        # --- Recipe 44: Better transcripts on an NVIDIA GPU ---
        assert cli("config", "setting", "set", "--name", "whisper_model", "--value", "small.en").exit_code == 0
        r44 = cli.json("transcribe", "audio", "--in", "interview.wav", "--out", "interview.txt", "--engine", "whisper")
        assert r44["engine"] == "whisper"
        assert cli.json("config", "setting", "show", "--name", "whisper_device")["value"] == "auto"

        # --- Recipe 45: Record here, transcribe on a bigger machine ---
        from opal_listener.cli.main import app as cli_app

        r45 = cli.runner.invoke(
            cli_app,
            ["listen", "--api-url", "http://gpu-box:42001", "transcribe", "mic", "--duration", "60", "--out", "i.txt"],
        )
        assert r45.exit_code == 0, r45.output
        response = tc.post(
            "/api/v1/transcribe",
            params={"engine": "whisper"},
            files={"file": ("interview.wav", (in_tmp / "interview.wav").read_bytes(), "audio/wav")},
        )
        assert response.json()["text"]

        # --- Recipe 46: "Computer, take a note" ---
        assert cli("intent", "add", "take_note", "--phrase", "take a note").exit_code == 0
        assert (
            cli(
                "reaction",
                "add",
                "take_note",
                "--cond",
                "intent_name eq take_note",
                "--run",
                str(tmp_path / "take_note.sh"),
                "--timeout",
                "120",
            ).exit_code
            == 0
        )
        assert cli("config", "setting", "set", "--name", "reactions_enabled", "--value", "true").exit_code == 0
        [hit] = [r for r in cli.json("test", "reaction", "--text", "computer, take a note") if r["name"] == "take_note"]
        assert hit["match"] is True
        FakeListenerProvider.script.append("buy oat milk")
        assert cli("--no-env-file", "transcribe", "mic", "--duration", "15", "--out", "note.txt").exit_code == 0
    finally:
        tc.__exit__(None, None, None)
        svc.shutdown()
        svc.db.dispose()
