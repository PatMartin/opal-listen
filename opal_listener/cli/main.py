"""`opal listen ...` CLI. Most commands call the REST API (see OPERATION_COMMANDS for the mapping);"""

from __future__ import annotations

import errno
import os
import sys
import time
import webbrowser

import typer

from opal_listener.cli import catalog_cmds
from opal_listener.cli.catalog_cmds import (
    intents_app,
    phrases_app,
    profiles_app,
    slots_app,
    wakewords_app,
)
from opal_listener.cli.client import ApiClient, api_url_from_env
from opal_listener.cli.output import CliState, done, state
from opal_listener.cli.reactions_cmds import reactions_app
from opal_listener.cli.recording import record
from opal_listener.cli.review_cmds import failed_app, perf_app
from opal_listener.cli.service_cmds import config_app, service_app
from opal_listener.cli.test_cmds import pipeline_app, test_app
from opal_listener.cli.transcribe_cmds import transcribe_app
from opal_listener.cli.tree_cmds import register as register_tree

# REST operation (FastAPI function name) -> CLI command. Checked by the parity test.
OPERATION_COMMANDS: dict[str, str] = {
    "list_wakewords": "wakeword list",
    "create_wakeword": "wakeword add",
    "show_wakeword": "wakeword show",
    "update_wakeword": "wakeword update",
    "remove_wakeword": "wakeword remove",
    "list_intents": "intent list",
    "create_intent": "intent add",
    "show_intent": "intent show",
    "update_intent": "intent update",
    "remove_intent": "intent remove",
    "list_phrases": "phrase list",
    "add_phrase": "phrase add",
    "remove_phrase": "phrase remove",
    "list_slots": "slot list",
    "create_slot": "slot add",
    "show_slot": "slot show",
    "update_slot": "slot update",
    "remove_slot": "slot remove",
    "list_slot_values": "slot value list",
    "add_slot_value": "slot value add",
    "remove_slot_value": "slot value remove",
    "list_aliases": "slot alias list",
    "add_alias": "slot alias add",
    "remove_alias": "slot alias remove",
    "opal_profile_list": "profile list",
    "opal_profile_create": "profile add",
    "opal_profile_get": "profile show",
    "opal_profile_patch": "profile update",
    "opal_profile_delete": "profile remove",
    "opal_profile_activate": "profile activate",
    "opal_setting_list": "config setting list",
    "opal_setting_get": "config setting show",
    "opal_setting_put": "config setting set",
    "opal_setting_delete": "config setting remove",
    "opal_config_save": "config save",
    "opal_config_load": "config load",
    "opal_config_validate": "config validate",
    "test_recognition_text": "test text",
    "test_recognition_audio": "test audio",
    "start_recognition": "pipeline start",
    "stop_recognition": "pipeline stop",
    "show_recognition_status": "pipeline status",
    "stream_recognition": "test listen",
    # also behind `transcribe mic`, which records locally before calling it
    "transcribe_audio": "transcribe audio",
    "list_failed_utterances": "failed list",
    "create_failed_utterance": "failed add",
    "show_failed_utterance": "failed show",
    "update_failed_utterance": "failed update",
    "remove_failed_utterance": "failed remove",
    "get_performance_last": "service perf last",
    "get_performance_summary": "service perf summary",
    "get_performance_history": "service perf history",
    "opal_service_start": "service start",
    "opal_service_stop": "service stop",
    "opal_service_log": "service log",
}

app = typer.Typer(help="Opal command line.", no_args_is_help=True, pretty_exceptions_enable=False)
listen_app = typer.Typer(
    help="Wakeword, STT, intent and slot recognition (talks to the opal listener REST API).",
    no_args_is_help=True,
)
app.add_typer(listen_app, name="listen")

service_app.add_typer(perf_app, name="perf")

for sub_app, name in (
    (wakewords_app, "wakeword"),
    (intents_app, "intent"),
    (phrases_app, "phrase"),
    (slots_app, "slot"),
    (profiles_app, "profile"),
    (test_app, "test"),
    (pipeline_app, "pipeline"),
    (transcribe_app, "transcribe"),
    (failed_app, "failed"),
    (reactions_app, "reaction"),
    (config_app, "config"),
    (service_app, "service"),
):
    listen_app.add_typer(sub_app, name=name)

# Canonical `config setting ...` group (the flat `setting` group and its v1 get/unset
# aliases are retired with the collection PATCH).
config_app.add_typer(catalog_cmds.config_setting_app, name="setting")

register_tree(listen_app)
# local command: no REST operation; declared in the contract's x-opal-local-cli
listen_app.command("record")(record)


@listen_app.command("gui")
def listen_gui(
    ctx: typer.Context,
    print_only: bool = typer.Option(False, "--print", help="Print the URL instead of opening a browser"),
) -> None:
    """Open the web console (SPA) in a browser; starts the local server if it is not running."""
    import urllib.parse

    from opal_listener.cli.service_cmds import launch_server

    api = state(ctx).api
    url = f"{api.base_url}/ui/opal-listen.html"
    try:
        api.get("/api/v1/recognition/status")
    except Exception:
        parsed = urllib.parse.urlparse(api.base_url)
        launch_server(parsed.hostname or "127.0.0.1", parsed.port or 42001, None)
        for _ in range(100):  # ~10s for the server to come up
            try:
                api.get("/api/v1/recognition/status")
                break
            except Exception:
                time.sleep(0.1)
        else:
            done(ctx, "server did not come up — see logs/opal_listen.log", {"url": url})
            return
    if print_only or not webbrowser.open(url):
        done(ctx, url, {"url": url})
        return
    done(ctx, f"opened {url}", {"url": url})


@listen_app.callback()
def listen_callback(
    ctx: typer.Context,
    api_url: str = typer.Option(None, "--api-url", help="REST API base URL [env: OPAL_LISTEN_API_URL]"),
    json_output: bool = typer.Option(False, "--json", help="Print raw JSON responses"),
    timeout: float = typer.Option(60.0, "--timeout", help="HTTP timeout in seconds"),
    env_file: str = typer.Option(None, "--env-file", help="Load this dotenv file instead of ./.env"),
    no_env_file: bool = typer.Option(False, "--no-env-file", help="Disable dotenv loading and .env initialization"),
) -> None:
    from opal_listener.app_settings import dotenv_baseline
    from opal_listener.dotenv import DotenvError, prepare

    try:
        prepare(env_file=env_file, no_env_file=no_env_file, baseline=dotenv_baseline())
    except DotenvError as exc:
        raise typer.BadParameter(str(exc)) from exc
    ctx.obj = CliState(
        ApiClient(api_url or api_url_from_env(), timeout),
        json_output,
    )


def _is_closed_pipe(exc: OSError) -> bool:
    """The reader of our stdout went away (`opal ... | head`). POSIX reports EPIPE; Windows
    reports EINVAL on the flush to a closed pipe. Only count it when stdout is not a TTY so a
    genuine EINVAL elsewhere still surfaces."""
    if isinstance(exc, BrokenPipeError) or exc.errno == errno.EPIPE:
        return True
    return exc.errno == errno.EINVAL and not sys.stdout.isatty()


def run() -> None:
    """Console-script entry point: `app()` plus quiet exit when piped into `head` & co."""
    try:
        app(prog_name="opal")
    except OSError as exc:
        if not _is_closed_pipe(exc):
            raise
        # Point stdout at devnull so the interpreter's final flush doesn't raise again.
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        sys.exit(1)


if __name__ == "__main__":
    run()
