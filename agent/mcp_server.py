"""MCP server for the company systems.

Run standalone with "python -m agent.mcp_server".
The write tools only take an approval id and read the confirmed decision from the database.
"""
from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BaseModel

from . import company, database, systems
from .terms import DONE, END

server = FastMCP("Company systems", log_level="WARNING")
ONLY_READS = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
CHANGES_SOMETHING = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False)


class Records(BaseModel):
    records: list[systems.Record]


@server.tool(annotations=ONLY_READS)
def look_up(system: Literal["billing", "access", "payroll", "services"], name: str) -> Annotated[CallToolResult, Records]:
    """Find records in one of the company's systems by the name of a customer, person, group, account or payment."""
    records = systems.look_up(system, name)
    if records:
        text = "\n".join(f"{r.id}: {r.title}. {r.state(company.today())}" for r in records)
    else:
        there = "; ".join(r.title for r in systems.all_records().values() if r.system == system)
        text = f"No record fits “{name}”. The records in {system} are: {there}"
    return CallToolResult(content=[TextContent(type="text", text=text)],
                          structuredContent=Records(records=records).model_dump(mode="json"))


@server.tool(annotations=CHANGES_SOMETHING)
def set_last_day(approval_id: str) -> str:
    """Enter the last day on which the responsible person decided."""
    made = database.decision(approval_id)
    if not made or made["choice"] != END or made["state"] != DONE or not made["ends_on"]:
        raise ToolError("Refused. The responsible person has not decided to end this.")
    systems.set_last_day(made["record_id"], made["ends_on"], approval_id)
    return f"{made['record_id']} ends on {made['ends_on']}."


@server.tool(annotations=CHANGES_SOMETHING)
def remove_last_day(approval_id: str) -> str:
    """Take the last day out again, after the decision was put on hold, taken back or changed."""
    made = database.decision(approval_id)
    if made and made["choice"] == END and made["state"] == DONE:
        raise ToolError("Refused. The decision to end this still stands.")
    systems.remove_last_day(approval_id)
    return "There is no last day any more."


if __name__ == "__main__":
    server.run()
