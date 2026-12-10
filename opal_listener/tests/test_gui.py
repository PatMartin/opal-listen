"""UX regression tests: drive the single-file web GUI (/ui/opal-listen.html) with Playwright.

Each test boots a real uvicorn server (fake provider, scripted audio) on a free port, exactly like
test_e2e_server.py, then loads the SPA in headless Chromium and asserts real DOM state. These tests
exercise paths the REST-level tests cannot see: script parse errors, dead form handlers, missing op
labels, and broken views (regression: a truncated FORM table once left every submit dead).

Skipped entirely when the `playwright` package or its browser binaries are not installed
(`pip install -e ".[dev]"` then `playwright install chromium`).
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn

from opal_listener.data.db import Database
from opal_listener.main import create_app
from opal_listener.service.listener_service import ListenerService
from opal_listener.tests.conftest import RecordingEventPublisher, make_settings
from opal_listener.tests.test_pipeline_runtime import COMMAND, ScriptedSource

pytestmark = pytest.mark.gui

sync_playwright = pytest.importorskip("playwright.sync_api", reason="playwright package not installed")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _chromium():
    from playwright.sync_api import sync_playwright as _sp

    pw = _sp().start()
    try:
        try:
            browser = pw.chromium.launch(headless=True)
        except Exception as exc:  # playwright._impl._errors.Error, keep loose for CI variance
            pw.stop()
            pytest.skip(f"chromium browser not installed: {exc}")
        return pw, browser
    except Exception:
        pw.stop()
        raise


@pytest.fixture(scope="module")
def browser() -> Iterator:
    pw, browser = _chromium()
    yield browser
    browser.close()
    pw.stop()


@pytest.fixture
def page(browser):
    # Fresh context per test: the SPA persists API base/token in localStorage.
    context = browser.new_context()
    pg = context.new_page()
    page_errors: list[str] = []
    pg.on("pageerror", lambda e: page_errors.append(str(e)))
    pg.page_errors = page_errors  # type: ignore[attr-defined]
    yield pg
    context.close()


@pytest.fixture
def live_server(tmp_path: Path) -> Iterator[tuple[str, ListenerService]]:
    settings = make_settings(tmp_path)
    settings.ensure_dirs()
    service = ListenerService(
        Database(settings.database_url),
        settings,
        source_factory=lambda s: ScriptedSource([b"\x00\x00" * 1600] * 20 + COMMAND),
        event_publisher=RecordingEventPublisher(),
    )
    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(create_app(settings, service), host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started
    yield f"http://127.0.0.1:{port}", service
    service.stop()
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture
def gui(live_server, page):
    """The SPA loaded from the test server; returns (page, base_url)."""
    base, _service = live_server
    page.goto(f"{base}/ui/opal-listen.html")
    page.wait_for_selector("#nav a", timeout=10000)
    return page, base


NAV_VIEWS = [
    "system", "pipeline", "wakewords", "intents", "slots", "profiles",
    "settings", "test", "failed", "perf", "config", "api",
]


def test_gui_boots_without_page_errors(gui) -> None:
    """The whole script parses and the nav renders (regression: truncated FORM table broke every view)."""
    page, _ = gui
    nav = {a.inner_text() for a in page.query_selector_all("#nav a")}
    assert nav == {
        "System", "Pipeline", "Wakewords", "Intents", "Slots", "Profiles",
        "Settings", "Test", "Failed utterances", "Performance", "Config snapshots", "API & parity",
    }
    assert not page.page_errors


@pytest.mark.parametrize("view", NAV_VIEWS)
def test_gui_view_renders(live_server, page, view: str) -> None:
    """Every nav view renders its heading, not the Error/Not-found fallback."""
    base, _ = live_server
    page.goto(f"{base}/ui/opal-listen.html#/{view}")
    page.wait_for_selector("#main h2", timeout=10000)
    page.wait_for_timeout(300)
    heading = page.query_selector("#main h2").inner_text()
    assert heading not in ("Error", "Not found"), f"#/{view} rendered {heading!r}: {page.inner_text('#main')[:300]}"
    assert not page.page_errors, page.page_errors


def test_gui_header_connects_to_api(gui) -> None:
    """Header badge reflects live pipeline state and the base input defaults to same-origin."""
    page, base = gui
    page.wait_for_function("document.querySelector('#hdrState').textContent !== '…'", timeout=10000)
    state = page.inner_text("#hdrState")
    assert "pipeline" in state or "stopped" in state
    assert page.input_value("#baseInput") == base


def test_gui_test_text_returns_match(gui) -> None:
    """Test view: submit a command phrase, the result card renders MATCH with the intent."""
    page, _ = gui
    page.goto(page.url.split("#")[0] + "#/test")
    page.wait_for_selector('form[data-form="testText"] input[name="text"]')
    page.fill('form[data-form="testText"] input[name="text"]', "computer turn on the kitchen light")
    page.click('form[data-form="testText"] button[type=submit]')
    page.wait_for_selector("#testResult .result.matched .badge.ok", timeout=10000)
    assert "MATCH" in page.inner_text("#testResult .result.matched")
    assert "light_turn_on" in page.inner_text("#testResult")
    assert not page.page_errors


def test_gui_wakewords_roundtrip(gui) -> None:
    """Wakewords view: seeded rows render; add form submits and shows a toast + new row."""
    page, _ = gui
    page.goto(page.url.split("#")[0] + "#/wakewords")
    page.wait_for_selector("#main table tbody tr", timeout=10000)
    # the name/threshold/enabled columns are editable inputs — inner_text does not see their values
    names = page.eval_on_selector_all("input[data-ww]", "els => els.map(e => e.value)")
    assert "computer" in names and "opal" in names

    page.fill('form[data-form="wwAdd"] input[name="name"]', "smoke gui word")
    page.click('form[data-form="wwAdd"] button[type=submit]')
    page.wait_for_selector(".toast", timeout=10000)
    assert "added" in page.inner_text("#toasts")
    page.wait_for_function(
        "[...document.querySelectorAll('input[data-ww]')].some(e => e.value === 'smoke gui word')",
        timeout=10000,
    )
    assert not page.page_errors


def test_gui_settings_save_and_reset(gui) -> None:
    """Settings view: edit a value, Save round-trips through ETag+PUT, Reset restores it."""
    page, _ = gui
    page.goto(page.url.split("#")[0] + "#/settings")
    page.wait_for_selector('[data-setting="cooldown_ms"]', timeout=10000)
    field = page.query_selector('[data-setting="cooldown_ms"]')
    original = field.input_value()
    field.fill("4242")
    row = field.evaluate("e => e.closest('tr').querySelector('[data-act=settingSave]').dataset.key")
    assert row == "cooldown_ms"
    field.evaluate("e => e.closest('tr').querySelector('[data-act=settingSave]').click()")
    page.wait_for_selector(".toast", timeout=10000)
    assert "cooldown_ms" in page.inner_text("#toasts")
    page.wait_for_selector('[data-setting="cooldown_ms"]', timeout=10000)
    assert page.input_value('[data-setting="cooldown_ms"]') == "4242"

    page.query_selector('[data-setting="cooldown_ms"]').evaluate(
        "e => e.closest('tr').querySelector('[data-act=settingReset]').click()"
    )
    page.wait_for_selector(".toast", timeout=10000)
    # render() after reset is fire-and-forget; wait for the input to settle on the default
    page.wait_for_function(
        f"document.querySelector('[data-setting=cooldown_ms]').value === '{original}'",
        timeout=10000,
    )
    assert not page.page_errors


def test_gui_api_parity_view_counts_mapped_ops(gui) -> None:
    """API & parity view: every generated operation maps to a CLI command + view badge."""
    page, _ = gui
    page.goto(page.url.split("#")[0] + "#/api")
    page.wait_for_selector("#main .badge", timeout=10000)
    text = page.inner_text("#main .badge")
    mapped, total = text.split("/")[0], text.split(" ")[0].split("/")[1]
    assert mapped == total, text
    assert "unmapped" not in page.inner_text("#main")
    assert not page.page_errors


def test_gui_offline_error_state(live_server, page) -> None:
    """Pointing the console at a dead API shows the Error view + a toast-free offline badge."""
    base, _ = live_server
    page.goto(f"{base}/ui/opal-listen.html")
    page.wait_for_selector("#nav a", timeout=10000)
    page.fill("#baseInput", "http://127.0.0.1:1")
    page.click('form[data-form="setBase"] button[type=submit]')
    page.wait_for_selector("#main .err", timeout=10000)
    assert "Cannot reach the API" in page.inner_text("#main")
    page.wait_for_function("document.querySelector('#hdrState').textContent === 'offline'", timeout=10000)
