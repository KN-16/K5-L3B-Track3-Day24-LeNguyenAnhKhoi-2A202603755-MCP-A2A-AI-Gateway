import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

from ag_ui.core import Event, RunAgentInput
from mcp import Client
from pydantic import TypeAdapter

from advanced import investigate as live
from advanced.review import URI, create_server
from student_agent.fallback import insufficient_evidence_output


def test_case_review(tmp_path):
    case = "CASE_001"
    refs = ["ev_" + "a" * 24, "ev_" + "b" * 24]
    output = insufficient_evidence_output(case, reason="TEST", evidence_refs=refs)
    (tmp_path / "outputs").mkdir()
    path = tmp_path / "outputs" / (case + ".json")
    path.write_text(json.dumps(output))
    (tmp_path / "traces").mkdir()
    (tmp_path / "traces/trace.jsonl").write_text(
        json.dumps(
            {
                "case_id": case,
                "actor": "order-agent",
                "event_type": "tool_result_consumed",
                "evidence_refs": refs[:1],
            }
        )
    )

    async def test():
        async with Client(create_server(tmp_path)) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert tools["review_case"].meta["ui"]["resourceUri"] == URI
            assert tools["flag_case"].meta["ui"]["visibility"] == ["app"]
            resource = (await client.read_resource(URI)).contents[0]
            assert resource.mime_type == "text/html;profile=mcp-app"
            assert "ui/initialize" in resource.text
            assert (await client.call_tool("list_cases")).structured_content["result"] == [case]
            result = await client.call_tool("review_case", {"case_id": case})
            assert result.content and result.structured_content["evidence_refs"] == [
                {"ref": refs[0], "actors": ["order-agent"]},
                {"ref": refs[1], "actors": []},
            ]
            assert (await client.call_tool("review_case", {"case_id": "../secrets"})).is_error
            args = {"case_id": case, "reason_code": "CHECK_REFUND"}
            for _ in range(2):
                assert not (await client.call_tool("flag_case", args)).is_error
            assert (await client.call_tool("list_flagged")).structured_content["result"] == [args]
            assert (await client.call_tool("flag_case", dict(args, reason_code="x"))).is_error
        assert json.loads(path.read_text()) == output

    asyncio.run(test())


def request(case=None, question=None):
    return RunAgentInput.model_validate(
        {
            "threadId": "thread",
            "runId": "run",
            "state": {},
            "tools": [],
            "context": [],
            "messages": [{"id": "msg", "role": "user", "content": question}] if question else [],
            "forwardedProps": {"case_id": case} if case else {},
        }
    )


def test_investigate_and_chat(tmp_path, monkeypatch):
    root = Path.cwd()
    cid = "CASE_001"
    order = "example"
    case = {
        "case_id": cid,
        "customer_id": "customer",
        "referenced_order_ids": [order],
        "customer_message": "I paid.",
    }
    from types import SimpleNamespace

    monkeypatch.setattr(live, "load_case_set", lambda _: SimpleNamespace(cases={cid: case}))
    monkeypatch.setattr(
        live.Settings, "load", lambda _: SimpleNamespace(mcp_endpoint="local", team_api_key="test")
    )
    contracts = live.Contracts(root / "contracts/schemas")
    monkeypatch.setattr(live, "Contracts", lambda _: contracts)
    monkeypatch.chdir(tmp_path)

    class Mock:
        async def call(self, tool, **kwargs):
            assert tool == "get_order" and kwargs["case_id"] == cid
            return {
                "data": {"order_id": order, "found": False},
                "domain": "order",
                "evidence_ref": "ev_" + "a" * 24,
            }

    @asynccontextmanager
    async def gateway(*args):
        yield Mock()

    monkeypatch.setattr(live, "connect_gateway", gateway)

    async def test():
        threads = {}
        events = [e async for e in live.run_events(request(cid), threads)]
        for event in events:
            TypeAdapter(Event).validate_python(event)
        kinds = [e["type"] for e in events]
        assert kinds[0] == "RUN_STARTED" and kinds[-1] == "RUN_FINISHED"
        calls = [e for e in events if e["type"].startswith("TOOL_CALL")]
        assert [e["type"] for e in calls] == [
            "TOOL_CALL_START",
            "TOOL_CALL_ARGS",
            "TOOL_CALL_END",
            "TOOL_CALL_RESULT",
        ]
        assert len({e["toolCallId"] for e in calls}) == 1
        steps = [e for e in events if e["type"].startswith("STEP_")]
        assert [(e["type"], e["stepName"]) for e in steps] == [
            ("STEP_STARTED", "order-agent/GET_ORDER"),
            ("STEP_FINISHED", "order-agent/GET_ORDER"),
        ]
        state = {}
        for e in events:
            if e["type"] == "STATE_SNAPSHOT":
                state = e["snapshot"]
            if e["type"] == "STATE_DELTA":
                for op in e["delta"]:
                    if op["op"] == "add":
                        assert op["path"] == "/timeline/-"
                        state["timeline"].append(op["value"])
                    else:
                        state[op["path"][1:]] = op["value"]
        assert state["output"]["case_id"] == cid and state["status"] == "done"
        assert [e["event_type"] for e in state["timeline"]] == [
            "case_received",
            "task_assigned",
            "tool_result_consumed",
            "handoff",
            "verification_completed",
            "case_finalized",
        ]
        chat = [e async for e in live.run_events(request(question="Hoàn bao nhiêu?"), threads)]
        assert [e["type"] for e in chat] == [
            "RUN_STARTED",
            "TEXT_MESSAGE_START",
            "TEXT_MESSAGE_CONTENT",
            "TEXT_MESSAGE_END",
            "RUN_FINISHED",
        ]
        assert len({e["messageId"] for e in chat[1:-1]}) == 1
        assert "0.00 BRL" in chat[2]["delta"] and cid in chat[2]["delta"]

        async def fail(*args):
            raise NotImplementedError

        failed = [e async for e in live.run_events(request(cid), {}, fail)]
        assert failed[0]["type"] == "RUN_STARTED" and failed[-1]["type"] == "RUN_ERROR"
        assert all(e["type"] != "RUN_FINISHED" for e in failed)

    asyncio.run(test())
