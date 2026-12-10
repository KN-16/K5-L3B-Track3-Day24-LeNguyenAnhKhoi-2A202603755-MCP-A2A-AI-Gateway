from pathlib import Path

from ag_ui.core import Event, RunAgentInput
from ag_ui.encoder import EventEncoder
from mcp import Client
from pydantic import TypeAdapter
from starlette.applications import Starlette
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from starlette.routing import Route

from .investigate import run_events
from .review import URI, create_server

server = create_server(Path.cwd())
threads = {}
event_adapter = TypeAdapter(Event)
encoder = EventEncoder()


async def index(request):
    return FileResponse(Path(__file__).with_name("host.html"))


async def resource(request):
    async with Client(server) as client:
        result = await client.read_resource(URI)
        return HTMLResponse(result.contents[0].text)


async def tool(request):
    data = await request.json()
    name = data.get("name")
    if name not in {"review_case", "list_cases", "flag_case", "list_flagged"}:
        return JSONResponse({"error": "unknown tool"}, status_code=400)
    async with Client(server) as client:
        result = await client.call_tool(name, data.get("arguments", {}))
        return JSONResponse(result.model_dump(mode="json", by_alias=True, exclude_none=True))


async def run(request):
    try:
        data = RunAgentInput.model_validate(await request.json())
    except ValueError:
        return JSONResponse({"error": "RunAgentInput không hợp lệ"}, status_code=400)

    async def stream():
        async for event in run_events(data, threads):
            yield encoder.encode(event_adapter.validate_python(event))

    return StreamingResponse(stream(), media_type=encoder.get_content_type())


app = Starlette(
    routes=[
        Route("/", index),
        Route("/resource", resource),
        Route("/tool", tool, methods=["POST"]),
        Route("/run", run, methods=["POST"]),
    ]
)
