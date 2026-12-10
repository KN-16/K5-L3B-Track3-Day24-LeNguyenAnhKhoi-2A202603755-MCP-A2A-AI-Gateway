import json
import re
from pathlib import Path
from threading import Lock
from typing import Any

from mcp.server.apps import Apps
from mcp.server.mcpserver import MCPServer

from student_agent.cases import CASE_ID_PATTERN

URI = "ui://case-review/review.html"


def create_server(root: Path):
    apps = Apps()
    flags = root / "review/flags.jsonl"
    lock = Lock()

    def case_path(case_id):
        if not CASE_ID_PATTERN.fullmatch(case_id):
            raise ValueError("Case ID không hợp lệ")
        path = root / "outputs" / (case_id + ".json")
        if not path.is_file():
            raise ValueError("Chưa có kết quả cho case")
        return path

    def read_flags():
        if not flags.exists():
            return []
        return [json.loads(line) for line in flags.read_bytes().splitlines()]

    def list_cases() -> list[str]:
        return sorted(
            p.stem for p in (root / "outputs").glob("*.json") if CASE_ID_PATTERN.fullmatch(p.stem)
        )

    @apps.tool(resource_uri=URI)
    def review_case(case_id: str) -> dict[str, Any]:
        output = json.loads(case_path(case_id).read_bytes())
        timeline = []
        links = {ref: [] for ref in output["evidence_refs"]}
        with (root / "traces/trace.jsonl").open(encoding="utf8") as f:
            for line in f:
                event = json.loads(line)
                if event["case_id"] != case_id:
                    continue
                timeline.append(
                    {
                        k: event.get(k)
                        for k in ("actor", "event_type", "decision_code", "occurred_at")
                    }
                )
                if event["event_type"] == "tool_result_consumed":
                    for ref in event.get("evidence_refs", []):
                        if ref in links and event["actor"] not in links[ref]:
                            links[ref].append(event["actor"])
        return {
            "case_id": case_id,
            "assessment": output["assessment"],
            "financial_resolution": output["financial_resolution"],
            "responsible_parties": output["root_cause_analysis"]["responsible_parties"],
            "data_conflicts": output["data_conflicts"],
            "timeline": timeline,
            "evidence_refs": [{"ref": ref, "actors": actors} for ref, actors in links.items()],
        }

    @apps.tool(resource_uri=URI, visibility=["app"])
    def flag_case(case_id: str, reason_code: str) -> dict[str, str]:
        case_path(case_id)
        if not re.fullmatch(r"[A-Z][A-Z0-9_]{2,79}", reason_code):
            raise ValueError("Mã lý do không hợp lệ")
        record = {"case_id": case_id, "reason_code": reason_code}
        with lock:
            if record not in read_flags():
                flags.parent.mkdir(exist_ok=True)
                with flags.open("a", encoding="utf8") as f:
                    f.write(json.dumps(record) + "\n")
        return record

    def list_flagged() -> list[dict]:
        with lock:
            return read_flags()

    apps.add_html_resource(URI, Path(__file__).with_name("review.html").read_text("utf8"))
    server = MCPServer("case-review", extensions=[apps])
    server.tool()(list_cases)
    server.tool()(list_flagged)
    return server


if __name__ == "__main__":
    create_server(Path.cwd()).run()
