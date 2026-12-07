"""A stdio MCP server that lists top-level functions and classes in a Python source file."""

import ast
import json
from pathlib import Path
import sys
import tokenize


TOOL = {
    "name": "python_symbols",
    "description": "List top-level Python functions and classes with line numbers.",
    "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}},
                    "required": ["path"], "additionalProperties": False},
}


def symbols(path):
    source = Path(path).resolve(strict=True)
    source.relative_to(Path.cwd())
    if source.suffix != ".py" or not source.is_file() or source.stat().st_size > 1024 * 1024:
        raise ValueError("Provide a Python file under 1 MiB in the workspace.")
    with tokenize.open(source) as file:
        tree = ast.parse(file.read(), filename=str(source))
    return "\n".join(f"{node.lineno} {node.name}" for node in tree.body
                     if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)))


def dispatch(message):
    method = message.get("method")
    if method == "initialize":
        return {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}},
                "serverInfo": {"name": "python-symbols", "version": "1.0.0"}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [TOOL]}
    if method == "tools/call":
        params = message.get("params", {})
        if params.get("name") != TOOL["name"]:
            raise ValueError("Unknown tool.")
        try:
            result = symbols(params["arguments"]["path"])
        except (KeyError, TypeError, OSError, SyntaxError, ValueError) as exc:
            return {"isError": True, "content": [{"type": "text", "text": str(exc)}]}
        return {"content": [{"type": "text", "text": result or "No top-level functions or classes."}]}
    raise LookupError("Method unavailable.")


if __name__ == "__main__":
    for line in sys.stdin:
        message = json.loads(line)
        if "id" not in message:
            continue
        response = {"jsonrpc": "2.0", "id": message["id"]}
        try:
            response["result"] = dispatch(message)
        except LookupError as exc:
            response["error"] = {"code": -32601, "message": str(exc)}
        except ValueError as exc:
            response["error"] = {"code": -32602, "message": str(exc)}
        print(json.dumps(response), flush=True)
