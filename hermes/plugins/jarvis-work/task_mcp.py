"""Private MCP over the owner's SSH connection."""
import json
import sys
import work

tasks = work.component("personal_tasks")
tool = {"name":"q_tasks","description":tasks.DESCRIPTION,"inputSchema":tasks.SCHEMA}


def handle(method,params):
    if method=="initialize":
        return {"protocolVersion":params["protocolVersion"],"capabilities":{"tools":{}},
                "serverInfo":{"name":"Q Tasks","version":"1.0"},"instructions":tasks.DESCRIPTION}
    if method=="tools/list":
        return {"tools":[tool]}
    if method=="ping":
        return {}
    if method=="tools/call" and params["name"]==tool["name"]:
        try:
            data = tasks.execute(work,params["arguments"],"Codex")
            return {"content":[{"type":"text","text":json.dumps(data,ensure_ascii=False)}]}
        except (ValueError,TypeError,KeyError):
            return {"isError":True,"content":[{"type":"text","text":"Check task fields, time and revision. Refresh the list."}]}
    raise ValueError("Unsupported method")


if __name__=="__main__":
    for line in sys.stdin:
        request = json.loads(line)
        if "id" not in request:
            continue
        response = {"jsonrpc":"2.0","id":request["id"]}
        try:
            response["result"] = handle(request["method"],request.get("params",{}))
        except Exception:
            response["error"] = {"code":-32603,"message":"Task request unavailable"}
        print(json.dumps(response,ensure_ascii=False),flush=True)
