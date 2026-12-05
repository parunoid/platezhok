import argparse
import asyncio
import sys
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from platezhok.config import DiagnosticsSettings
from platezhok.diagnostics.agent_probe import probe_agent
from platezhok.diagnostics.llm_smoke import openai_create, run_probe_dialogue
from platezhok.diagnostics.mcp_list import assemble_mcp_payload, list_remote_tools
from platezhok.diagnostics.mcp_read import probe_read
from platezhok.diagnostics.safety import dump_public, exception_text
from platezhok.domain.errors import OrderError
from platezhok.infrastructure.mcp_gateway import SdkToolCaller
from platezhok.infrastructure.seed import parse_payment_args, seed_plan


def run(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="platezhok")
    subcommands = parser.add_subparsers(dest="command", required=True)
    diagnose = subcommands.add_parser("diagnose")
    targets = diagnose.add_subparsers(dest="target", required=True)
    targets.add_parser("mcp")
    targets.add_parser("llm")
    targets.add_parser("read")
    targets.add_parser("agent")
    seed = subcommands.add_parser("seed")
    seed.add_argument("--confirm", action="store_true")
    seed.add_argument("--payment", action="append", default=[])
    args = parser.parse_args(argv)
    if args.command == "seed":
        return _seed(bool(args.confirm), list(args.payment))
    try:
        settings = DiagnosticsSettings()
    except ValidationError as exc:
        _emit({"ok": False, "error": "invalid_configuration", "fields": _fields(exc)}, ())
        return 2
    secrets = [
        settings.mcp_token.get_secret_value().strip(),
        settings.llm_api_key.get_secret_value().strip(),
    ]
    runners = {"mcp": _mcp, "read": _read, "llm": _llm, "agent": _agent}
    report = asyncio.run(runners[args.target](settings))
    _emit(report[1], secrets)
    return report[0]


def main(argv: list[str] | None = None) -> None:
    sys.exit(run(argv))


def _fields(exc: ValidationError) -> list[str]:
    names: set[str] = set()
    for error in exc.errors():
        location = error.get("loc", ())
        if location:
            names.add(str(location[0]))
    return sorted(names)


def _emit(payload: dict[str, Any], secrets: list[str]) -> None:
    print(dump_public(payload, secrets))


def _seed(confirm: bool, raw_payments: list[str]) -> int:
    if not confirm:
        _emit(seed_plan(False, {}, "local"), [])
        return 2
    try:
        payments = parse_payment_args(raw_payments)
    except OrderError as exc:
        _emit(
            {
                "ok": False,
                "error": exc.code,
                "live": False,
                "writes": False,
                "writes_external": False,
            },
            [],
        )
        return 2
    try:
        mode = DiagnosticsSettings().app_mode
    except ValidationError:
        _emit(
            {
                "ok": False,
                "error": "invalid_configuration",
                "live": False,
                "writes": False,
                "writes_external": False,
            },
            [],
        )
        return 2
    plan = seed_plan(True, payments, mode)
    if plan.get("ready") is not True:
        _emit(plan, [])
        return 0 if plan.get("ok") is True else 2
    return _register(payments)


def _register(payments: dict[str, tuple[str, ...]]) -> int:
    from platezhok.config import AccessSettings, DatabaseSettings
    from platezhok.infrastructure.db import create_session_factory, unit
    from platezhok.infrastructure.identity import bootstrap
    from platezhok.infrastructure.seed import apply_seed

    try:
        database = DatabaseSettings()
        access = AccessSettings()
        engine, factory = create_session_factory(database.sqlalchemy_url())
    except Exception:
        _emit(
            {
                "ok": False,
                "error": "database_unavailable",
                "live": False,
                "writes": False,
                "writes_external": False,
            },
            [],
        )
        return 1
    try:
        moment = datetime.now(UTC)
        with unit(factory) as session:
            bootstrap(session, access, moment)
            report = apply_seed(session, confirm=True, payments=payments, now=moment)
    except OrderError as exc:
        _emit(
            {
                "ok": False,
                "error": exc.code,
                "live": False,
                "writes": False,
                "writes_external": False,
            },
            [],
        )
        return 2
    except Exception:
        _emit(
            {
                "ok": False,
                "error": "database_unavailable",
                "live": False,
                "writes": False,
                "writes_external": False,
            },
            [],
        )
        return 1
    finally:
        engine.dispose()
    _emit(report, [])
    return 0


async def _mcp(settings: DiagnosticsSettings) -> tuple[int, dict[str, Any]]:
    if settings.app_mode == "demo":
        return 2, {"ok": False, "error": "demo_mode"}
    token = settings.mcp_token.get_secret_value().strip()
    if not token:
        return 2, {"ok": False, "error": "mcp_token_missing"}
    try:
        endpoint = settings.mcp_endpoint()
    except ValueError:
        return 2, {"ok": False, "error": "mcp_url_rejected"}
    try:
        tools, complete, warnings = await list_remote_tools(
            endpoint,
            token,
            settings.mcp_timeout_seconds,
        )
    except Exception as exc:
        return 1, {
            "ok": False,
            "error": "mcp_unavailable",
            "detail": exception_text(exc, [token]),
        }
    payload = assemble_mcp_payload(tools, complete=complete, warnings=warnings)
    return (0 if payload["ok"] else 1), payload


async def _read(settings: DiagnosticsSettings) -> tuple[int, dict[str, Any]]:
    if settings.app_mode == "demo":
        return 2, {"ok": False, "error": "demo_mode"}
    token = settings.mcp_token.get_secret_value().strip()
    if not token:
        return 2, {"ok": False, "error": "mcp_token_missing"}
    try:
        endpoint = settings.mcp_endpoint()
    except ValueError:
        return 2, {"ok": False, "error": "mcp_url_rejected"}
    caller = SdkToolCaller(endpoint, token, settings.mcp_timeout_seconds)
    try:
        payload = await probe_read(caller)
    except OrderError as exc:
        return 1, {"ok": False, "error": exc.code}
    except Exception:
        return 1, {"ok": False, "error": "mcp_unavailable"}
    return (0 if payload.get("ok") else 1), payload


async def _llm(settings: DiagnosticsSettings) -> tuple[int, dict[str, Any]]:
    if settings.app_mode == "demo":
        return 2, {"ok": False, "error": "demo_mode"}
    api_key = settings.llm_api_key.get_secret_value().strip()
    model = settings.llm_model.strip()
    project = settings.llm_project.strip()
    if not api_key or not model or not settings.llm_base_url.strip():
        return 2, {"ok": False, "error": "llm_not_configured"}
    try:
        endpoint = settings.llm_endpoint()
    except ValueError:
        return 2, {"ok": False, "error": "llm_url_rejected"}
    try:
        create = openai_create(
            model,
            api_key,
            endpoint,
            project,
            settings.llm_timeout_seconds,
        )
        payload = run_probe_dialogue(
            create,
            max_output_tokens=settings.llm_max_output_tokens,
        )
    except Exception as exc:
        return 1, {
            "ok": False,
            "error": "llm_unavailable",
            "detail": exception_text(exc, [api_key]),
        }
    return (0 if payload["ok"] else 1), payload


async def _agent(settings: DiagnosticsSettings) -> tuple[int, dict[str, Any]]:
    if settings.app_mode == "demo":
        return 2, {"ok": False, "error": "demo_mode"}
    token = settings.mcp_token.get_secret_value().strip()
    api_key = settings.llm_api_key.get_secret_value().strip()
    if not token:
        return 2, {"ok": False, "error": "mcp_token_missing"}
    if not api_key or not settings.llm_model.strip() or not settings.llm_base_url.strip():
        return 2, {"ok": False, "error": "llm_not_configured"}
    try:
        settings.mcp_endpoint()
        settings.llm_endpoint()
    except ValueError:
        return 2, {"ok": False, "error": "llm_url_rejected"}
    try:
        payload = await probe_agent()
    except Exception as exc:
        return 1, {
            "ok": False,
            "error": "provider_error",
            "detail": exception_text(exc, [token, api_key]),
        }
    return (0 if payload.get("ok") else 1), payload
