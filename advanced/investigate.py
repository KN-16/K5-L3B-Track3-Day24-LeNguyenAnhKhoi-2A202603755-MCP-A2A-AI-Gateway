import asyncio
import json
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

from student_agent.cases import load_case_set
from student_agent.config import Settings
from student_agent.contracts import Contracts
from student_agent.mcp_gateway import connect_gateway
from student_agent.resilience import GatewayError, ResilientGateway, ToolOutcome, idempotency_key
from student_agent.trace import TraceWriter
from student_agent.workflow import solve_case


class LiveTrace:
    def __init__(self, writer, send):
        self.writer = writer
        self.send = send
        self.open_step = None

    def close_step(self):
        if self.open_step:
            self.send("STEP_FINISHED", stepName=self.open_step)
            self.open_step = None

    def emit(self, **fields):
        event = self.writer.emit(**fields)
        if event["event_type"] == "task_assigned":
            self.open_step = event["target"] + "/" + event["decision_code"]
            self.send("STEP_STARTED", stepName=self.open_step)
        elif event["event_type"] == "handoff":
            self.close_step()
        self.send("STATE_DELTA", delta=[{"op": "add", "path": "/timeline/-", "value": event}])
        return event


class LiveGateway:
    def __init__(self, inner, send):
        self.inner = inner
        self.send = send

    async def call(self, tool, *, case_id, **arguments):
        cid = str(uuid4())
        self.send("TOOL_CALL_START", toolCallId=cid, toolCallName=tool)
        self.send("TOOL_CALL_ARGS", toolCallId=cid, delta=json.dumps({"case_id": case_id}))
        self.send("TOOL_CALL_END", toolCallId=cid)
        start = self.inner.stats.retries
        summary = {"status": "error"}
        try:
            e = await self.inner.call(tool, case_id=case_id, **arguments)
            summary = {
                "evidence_ref": e["evidence_ref"],
                "domain": e["domain"],
                "found": e["data"].get("found", True),
            }
            return e
        finally:
            summary["retries"] = self.inner.stats.retries - start
            self.send(
                "TOOL_CALL_RESULT",
                messageId=str(uuid4()),
                toolCallId=cid,
                content=json.dumps(summary),
                role="tool",
            )

    async def try_call(self, tool, *, case_id, **arguments):
        key = idempotency_key(case_id, tool, arguments)
        try:
            evidence = await self.call(tool, case_id=case_id, **arguments)
        except GatewayError as exc:
            return ToolOutcome(False, None, exc.kind, str(exc), key)
        return ToolOutcome(True, evidence, None, None, key)


async def investigate(case_id, send):
    root = Path.cwd()
    case = load_case_set(root).cases[case_id]
    settings = Settings.load(root)
    contracts = Contracts(root / "contracts/schemas")
    trace = LiveTrace(TraceWriter(root / "traces/agui-trace.jsonl", contracts), send)
    trace.emit(case_id=case_id, event_type="case_received", actor="coordinator")
    async with connect_gateway(settings.mcp_endpoint, settings.team_api_key, contracts) as gateway:
        try:
            result = await solve_case(case, LiveGateway(ResilientGateway(gateway), send), trace)
        finally:
            trace.close_step()
    contracts.validate_output(result, "bonus output")
    trace.emit(case_id=case_id, event_type="case_finalized", actor="coordinator")
    return result


def answer(output, question):
    question = question.casefold()
    if "bằng chứng" in question or "evidence" in question:
        return ", ".join(output["evidence_refs"]) or "Case chưa có evidence ref."
    if "trách nhiệm" in question or "chịu trách" in question:
        parties = output["root_cause_analysis"]["responsible_parties"]
        return (
            ", ".join(p["party_id"] or p["party_type"] for p in parties) or "Chưa quy trách nhiệm."
        )
    amount = output["financial_resolution"]["recommended_refund_brl"]
    if "hoàn" in question or "refund" in question:
        return f"Số tiền đề xuất hoàn cho {output['case_id']} là {amount:.2f} BRL."
    return f"{output['case_id']} · {output['assessment']['primary_issue']} · {amount:.2f} BRL"


async def run_events(request, threads, solver=investigate):
    thread, run = request.thread_id, request.run_id
    yield {"type": "RUN_STARTED", "threadId": thread, "runId": run}
    queue = asyncio.Queue()

    def send(kind, **kwargs):
        queue.put_nowait({"type": kind, **kwargs})

    async def produce():
        try:
            case_id = (request.forwarded_props or {}).get("case_id")
            if case_id:
                state = {"status": "running", "output": None, "timeline": []}
                send("STATE_SNAPSHOT", snapshot=state)
                output = await solver(case_id, send)
                send(
                    "STATE_DELTA",
                    delta=[
                        {"op": "replace", "path": "/output", "value": output},
                        {"op": "replace", "path": "/status", "value": "done"},
                    ],
                )
                threads[thread] = output
                text = answer(output, "")
            elif thread in threads and request.messages:
                text = answer(threads[thread], request.messages[-1].content)
            else:
                raise ValueError("missing investigation")
            mid = str(uuid4())
            send("TEXT_MESSAGE_START", messageId=mid, role="assistant")
            send("TEXT_MESSAGE_CONTENT", messageId=mid, delta=text)
            send("TEXT_MESSAGE_END", messageId=mid)
            send("RUN_FINISHED", threadId=thread, runId=run)
        except Exception as exc:
            send(
                "RUN_ERROR",
                code=type(exc).__name__,
                message="Không hoàn tất điều tra. Kiểm tra mã case, kết nối MCP và thread.",
            )
        finally:
            queue.put_nowait(None)

    task = asyncio.create_task(produce())
    try:
        while (item := await queue.get()) is not None:
            yield item
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
