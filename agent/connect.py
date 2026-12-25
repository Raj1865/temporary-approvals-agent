"""MCP client for the company systems."""
import asyncio

from langchain_core.tools import StructuredTool, ToolException
from langchain_mcp_adapters.tools import load_mcp_tools
from mcp.shared.memory import create_connected_server_and_client_session

from .mcp_server import server
from .systems import Record


class SystemProblem(ToolException):
    """Raised when a company system rejects a request or does not respond."""


def _connected(job):
    """Run a job with the tools of the MCP server."""
    async def do():
        async with create_connected_server_and_client_session(server) as session:
            return await job({tool.name: tool for tool in await load_mcp_tools(session)})
    return asyncio.run(do())


def use(tool, /, **wanted):
    """Call a tool. Returns the answer as text and as structured data."""
    answer = _connected(lambda tools: tools[tool].ainvoke({"type": "tool_call", "id": tool, "name": tool, "args": wanted}))
    text = "\n".join(part["text"] for part in answer.content)
    if answer.status == "error":
        raise SystemProblem(text.removeprefix(f"Error executing tool {tool}: "))
    return text, (answer.artifact or {}).get("structured_content")


def records_in(data):
    return [Record.model_validate(record) for record in data["records"]]


def look_up(system, name):
    """Look up records by name."""
    return records_in(use("look_up", system=system, name=name)[1])


def tools_for_ai():
    """Return the read-only tools as LangChain tools."""
    async def readers(tools):
        return [tool for tool in tools.values() if tool.metadata["readOnlyHint"]]

    def ready(tool):
        return StructuredTool(name=tool.name, description=tool.description, args_schema=tool.args_schema,
                              func=lambda **wanted: use(tool.name, **wanted), response_format="content_and_artifact",
                              handle_tool_error=True)
    return [ready(tool) for tool in _connected(readers)]
