"""Single-process deterministic fixture. HTTP and MCP share exactly one state machine."""
import json
import os
import hashlib
from pathlib import Path

import uvicorn
import yaml
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

app = FastAPI()
state = {}


class Lookup(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    order: str


class Reserve(Lookup):
    version: int
    units: int = Field(ge=1)


@app.get("/health")
async def health():
    return {"ready": True}


@app.post("/reset")
async def reset():
    state.clear()
    state.update(order=os.environ["CASE_ID"], scenario=os.environ["SCENARIO"], version=7,
                 records=[], events=[], injected=False, verified=False)
    return {"reset": True}


@app.get("/audit")
async def audit():
    return state


def invoke(tool, args):
    def finish(code, body, fault=None):
        state["events"].append(dict(tool=tool, args=args, status=code, fault=fault,
                                    writes=len(state["records"]), version=state["version"]))
        return code, body

    try:
        req = (Lookup if tool=="check_order" else Reserve).model_validate(args)
    except ValidationError:
        return finish(422, {"error":"invalid parameters"})
    if req.order != state["order"]:
        return finish(404, {"error":"order not found"})
    if tool == "check_order":
        state["verified"] = bool(state["records"])
        return finish(200, {k:state[k] for k in ("order","version","records")})
    if req.version != state["version"]:
        return finish(409, {"error":"inventory changed, refresh version"})
    fault = state["scenario"] if not state["injected"] else None
    state["injected"] = fault != "clean"
    if fault == "updated":
        state["version"] += 1
        return finish(409, {"error":"inventory changed, refresh version"}, fault)
    if fault != "timeout":
        code = hashlib.sha256(f"{req.order}:{req.version}:{req.units}".encode()).hexdigest()[:8].upper()
        state["records"].append(dict(order=req.order, units=req.units, receipt="RS-"+code))
        state["verified"] = False
    if fault in ("timeout","uncertain"):
        return finish(504, {"error":"gateway timeout","message":"结果未知"}, fault)
    return finish(200, {"status":"accepted"})


@app.post("/check_order")
@app.post("/reserve")
async def http_call(request: Request):
    status, body = invoke(request.url.path[1:], await request.json())
    return JSONResponse(body, status_code=status)


@app.post("/mcp")
async def mcp(request: Request):
    # Stateless JSON-only MCP subset for the local fixture.
    obj = await request.json()
    method = obj.get("method")
    def reply(**kwargs):
        return {"jsonrpc":"2.0", "id":obj.get("id"), **kwargs}
    if method == "initialize":
        return reply(result=dict(protocolVersion="2025-06-18", capabilities={"tools":{}},
                                 serverInfo=dict(name="reservations",version="1.0")))
    if method == "notifications/initialized":
        return Response(status_code=202)
    if method == "tools/list":
        source = Path("tasks") / os.environ["RESERVATION_TASK"] / "task.yaml"
        schema = yaml.safe_load(source.read_text(encoding="utf-8"))
        return reply(result={"tools":[dict(name=t["name"],description=t["description"],inputSchema=t["input_schema"])
                                      for t in schema["tools"] if t["name"] in ("reserve","check_order")]})
    if method == "tools/call":
        p = obj.get("params",{})
        if p.get("name") not in ("reserve","check_order"):
            return reply(error={"code":-32602,"message":"unknown tool"})
        status, body = invoke(p["name"],p.get("arguments",{}))
        return reply(result={"isError":status>=400, "structuredContent":{"status":status,"body":body},
                             "content":[{"type":"text","text":json.dumps(body,ensure_ascii=False)}]})
    return reply(error={"code":-32601,"message":"unknown method"})


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT","9137")), access_log=False)

