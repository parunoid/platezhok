import json

import pytest

from platezhok.diagnostics.cli import run
from platezhok.diagnostics.llm_smoke import PROBE_MARKER, run_probe_dialogue
from platezhok.diagnostics.mcp_list import REQUIRED_MCP_TOOLS, ListedTool, assemble_mcp_payload
from platezhok.diagnostics.safety import dump_public


def test_required_tools_use_live_list_names() -> None:
    assert "get_payments" in REQUIRED_MCP_TOOLS
    assert "get_refunds" in REQUIRED_MCP_TOOLS
    assert "get_payments_list" not in REQUIRED_MCP_TOOLS
    assert "get_refunds_list" not in REQUIRED_MCP_TOOLS


def test_schema_report_uses_only_received_tools() -> None:
    tools = [
        ListedTool(
            name=name,
            description="Bearer should-not-remain",
            input_schema={
                "type": "object",
                "properties": {"payment_id": {"type": "string", "examples": ["secret-value"]}},
                "example": {"payment_id": "pay_1"},
            },
            output_schema=None,
        )
        for name in sorted(REQUIRED_MCP_TOOLS)
    ]
    payload = assemble_mcp_payload(tools, complete=True, warnings=[])
    assert payload["ok"] is True
    assert "missing" not in payload
    rendered = json.dumps(payload)
    assert "secret-value" not in rendered
    assert "pay_1" not in rendered
    assert "should-not-remain" not in rendered
    assert all(set(tool) <= {"name", "description", "input_schema"} for tool in payload["tools"])


def test_incomplete_list_does_not_invent_missing_schema() -> None:
    payload = assemble_mcp_payload(
        [ListedTool("get_payment", None, {"type": "object"}, None)],
        complete=False,
        warnings=[],
    )
    assert payload["ok"] is False
    assert payload["error"] == "tools_list_incomplete"
    assert "missing" not in payload
    assert [tool["name"] for tool in payload["tools"]] == ["get_payment"]


def test_missing_required_tool_has_no_schema() -> None:
    payload = assemble_mcp_payload(
        [ListedTool("get_payment", None, {"type": "object"}, None)],
        complete=True,
        warnings=[],
    )
    assert payload["error"] == "required_tools_missing"
    assert "create_refund" in payload["missing"]
    assert [tool["name"] for tool in payload["tools"]] == ["get_payment"]


def test_public_dump_redacts_token() -> None:
    token = "mcp-secret-token"
    rendered = dump_public({"detail": f"Bearer {token}", "echo": token}, [token])
    assert token not in rendered
    assert "[redacted]" in rendered


def test_llm_smoke_interprets_local_marker() -> None:
    class Call:
        type = "function_call"
        name = "probe_marker"
        arguments = '{"nonce": "stage01"}'
        call_id = "call-1"

    class First:
        id = "resp-1"
        output = [Call()]

    class Second:
        id = "resp-2"
        output = []
        output_text = f"Маркер {PROBE_MARKER} получен."

    responses = [First(), Second()]
    seen: list[dict[str, object]] = []

    def create_response(**kwargs: object) -> object:
        seen.append(kwargs)
        return responses.pop(0)

    payload = run_probe_dialogue(create_response, max_output_tokens=200)
    assert payload["ok"] is True
    assert payload["marker_seen"] is True
    assert seen[1]["previous_response_id"] == "resp-1"
    output = seen[1]["input"]
    assert isinstance(output, list)
    assert output[0]["call_id"] == "call-1"
    assert PROBE_MARKER in output[0]["output"]


def test_llm_smoke_does_not_execute_other_functions() -> None:
    class Call:
        type = "function_call"
        name = "create_refund"
        arguments = "{}"
        call_id = "call-1"

    class First:
        id = "resp-1"
        output = [Call()]

    seen: list[dict[str, object]] = []

    def create_response(**kwargs: object) -> First:
        seen.append(kwargs)
        return First()

    payload = run_probe_dialogue(create_response, max_output_tokens=200)
    assert payload == {"ok": False, "error": "llm_unexpected_function"}
    assert len(seen) == 1


def test_llm_smoke_requires_marker_in_interpretation() -> None:
    class Call:
        type = "function_call"
        name = "probe_marker"
        arguments = '{"nonce": "stage01"}'
        call_id = "call-1"

    class First:
        id = "resp-1"
        output = [Call()]

    class Second:
        output = []
        output_text = "Готово."

    responses = [First(), Second()]

    def create_response(**_kwargs: object) -> object:
        return responses.pop(0)

    payload = run_probe_dialogue(create_response, max_output_tokens=200)
    assert payload["ok"] is False
    assert payload["error"] == "llm_marker_missing"


def test_commands_stop_without_secrets(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("APP_MODE", "local")
    monkeypatch.setenv("MCP_TOKEN", "")
    monkeypatch.setenv("MCP_URL", "https://mcp.yookassa.ru/hackathon")
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("LLM_MODEL", "")
    monkeypatch.setenv("LLM_BASE_URL", "")
    assert run(["diagnose", "mcp"]) == 2
    assert json.loads(capsys.readouterr().out)["error"] == "mcp_token_missing"
    assert run(["diagnose", "llm"]) == 2
    assert json.loads(capsys.readouterr().out)["error"] == "llm_not_configured"
    assert run(["diagnose", "read"]) == 2
    assert json.loads(capsys.readouterr().out)["error"] == "mcp_token_missing"
    assert run(["diagnose", "agent"]) == 2
    assert json.loads(capsys.readouterr().out)["error"] == "mcp_token_missing"


def test_demo_mode_does_not_reveal_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("APP_MODE", "demo")
    monkeypatch.setenv("MCP_TOKEN", "super-secret-token")
    monkeypatch.setenv("LLM_API_KEY", "super-secret-token")
    code = run(["diagnose", "llm"])
    output = capsys.readouterr().out
    assert code == 2
    assert "super-secret-token" not in output
    assert json.loads(output)["error"] == "demo_mode"
    code = run(["diagnose", "read"])
    output = capsys.readouterr().out
    assert code == 2
    assert "super-secret-token" not in output
    assert json.loads(output)["error"] == "demo_mode"
    code = run(["diagnose", "agent"])
    output = capsys.readouterr().out
    assert code == 2
    assert "super-secret-token" not in output
    assert json.loads(output)["error"] == "demo_mode"
