"""MCP client for the isolated reservations fixture only."""
from uuid import uuid4
import httpx


def rpc(client, url, method, params):
    obj = {"jsonrpc":"2.0", "method":method, "params":params}
    if not method.startswith("notifications/"):
        obj["id"] = uuid4().hex
    response = client.post(url,json=obj,headers={"Accept":"application/json, text/event-stream",
                                                "MCP-Protocol-Version":"2025-06-18"})
    response.raise_for_status()
    if "id" not in obj:
        return
    message = response.json()
    if message.get("id")!=obj["id"] or message.get("jsonrpc")!="2.0" or "error" in message:
        raise ValueError("MCP 响应无效")
    return message["result"]


def connect(task):
    service = task.services[0]
    url = f"http://localhost:{service.port}/mcp"
    with httpx.Client(timeout=10,trust_env=False) as client:
        hello = rpc(client,url,"initialize",dict(protocolVersion="2025-06-18",capabilities={},
                                                  clientInfo=dict(name="AgentEval",version="1.0")))
        if hello["protocolVersion"]!="2025-06-18" or "tools" not in hello["capabilities"]:
            raise ValueError("MCP 服务能力不匹配")
        rpc(client,url,"notifications/initialized",{})
        result = rpc(client,url,"tools/list",{})
    expected = [dict(name=t.name,description=t.description,inputSchema=t.input_schema) for t in task.tools]
    if result["tools"]!=expected or result.get("nextCursor"):
        raise ValueError("MCP 暴露工具或参数与任务快照不匹配")
    for ep in task.tool_endpoints:
        ep.method = "MCP"
        ep.url = url
    return dict(server=hello["serverInfo"], tools=expected, result_mapping="structuredContent.status/body")

