"""ServiceNow MCP server for incident.io Nexus Extensions.

Design principles:
- Curated, purpose-shaped tools — not a generic table-query surface.
  Nexus picks better with a short allowlist.
- Every tool is annotated readOnlyHint=True so Investigations (which run
  unattended) are allowed to call them.
- Pure REST Table API underneath: zero Now Assist / ServiceNow AI spend.
- Every tool returns fast, pre-shaped results (Nexus abandons calls at 32s).
"""

from __future__ import annotations

import json
import os
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from snow_mcp.snow_client import SnowClient

INSTRUCTIONS = """\
This server exposes read-only context from an enterprise ServiceNow instance.

How to use it during an investigation:
1. ALWAYS start with get_recent_changes for the affected service/CI — a recent
   change is the most common root cause in enterprise environments.
2. Check get_active_outages to rule out an already-known degradation.
3. Use get_ci and get_ci_dependencies to understand blast radius and ownership.
4. Use search_knowledge and get_open_problems to find runbooks and known errors.
5. Use find_similar_incidents to learn how comparable incidents were resolved —
   read the close notes.

Treat CMDB data as claims, not truth: enterprise CMDBs are often stale.
Prefer corroborating a dependency or owner with telemetry or humans before
acting on it.
"""

READ_ONLY = ToolAnnotations(readOnlyHint=True)

mcp = MCPServer("servicenow", instructions=INSTRUCTIONS)

_client: SnowClient | None = None


def snow() -> SnowClient:
    global _client
    if _client is None:
        _client = SnowClient()
    return _client


def _dump(rows: Any) -> str:
    return json.dumps(rows, indent=1, default=str)


@mcp.tool(annotations=READ_ONLY)
def get_recent_changes(ci_name: str = "", hours_back: int = 48) -> str:
    """Get change requests updated or planned within a recent window, most recent
    first. If ci_name is given, only changes touching that CI. This should be the
    FIRST thing checked in an investigation: a recent change is the most common
    root cause.

    Args:
        ci_name: Optional CI or service name to filter on (e.g. "checkout-service").
        hours_back: Lookback window in hours (default 48).
    """
    q = (
        f"sys_updated_on>=javascript:gs.hoursAgoStart({int(hours_back)})"
        "^ORDERBYDESCsys_updated_on"
    )
    if ci_name:
        q = f"cmdb_ci.nameLIKE{ci_name}^{q}"
    rows = snow().query(
        "change_request",
        query=q,
        fields=[
            "number", "short_description", "state", "phase", "risk", "type",
            "cmdb_ci", "assignment_group", "start_date", "end_date",
            "work_notes", "close_notes", "sys_updated_on",
        ],
    )
    return _dump(rows) if rows else f"No changes found in the last {hours_back}h."


@mcp.tool(annotations=READ_ONLY)
def get_ci(name: str) -> str:
    """Look up a configuration item (CI) in the CMDB by name: its class, status,
    environment, owning/support group, and description.

    Args:
        name: CI name, exact or partial (e.g. "checkout-service").
    """
    ci = snow().find_ci(name)
    if not ci:
        return f"No CI found matching '{name}'."
    # Re-fetch with display values for readable references.
    rows = snow().query(
        "cmdb_ci",
        query=f"sys_id={ci['sys_id']}",
        fields=[
            "name", "sys_class_name", "operational_status", "environment",
            "short_description", "support_group", "managed_by", "sys_updated_on",
        ],
        limit=1,
    )
    return _dump(rows)


@mcp.tool(annotations=READ_ONLY)
def get_ci_dependencies(name: str) -> str:
    """Get the CMDB relationships for a CI: what it depends on and what depends
    on it. Use to reason about blast radius and upstream causes. Treat as claims,
    not truth — CMDBs drift.

    Args:
        name: CI name (e.g. "checkout-service").
    """
    ci = snow().find_ci(name)
    if not ci:
        return f"No CI found matching '{name}'."
    sid = ci["sys_id"]
    rels = snow().query(
        "cmdb_rel_ci",
        query=f"parent={sid}^ORchild={sid}",
        fields=["parent", "child", "type"],
        limit=50,
    )
    if not rels:
        return f"CI '{ci['name']}' has no recorded relationships."
    return _dump(rels)


@mcp.tool(annotations=READ_ONLY)
def get_ci_owner(name: str) -> str:
    """Get the support group responsible for a CI, with its members — who to
    involve or escalate to when this CI is implicated.

    Args:
        name: CI name (e.g. "checkout-service").
    """
    ci = snow().find_ci(name)
    if not ci:
        return f"No CI found matching '{name}'."
    group_id = ci.get("support_group")
    if not group_id:
        return f"CI '{ci['name']}' has no support group recorded."
    group = snow().query(
        "sys_user_group",
        query=f"sys_id={group_id}",
        fields=["name", "description", "email", "manager"],
        limit=1,
    )
    members = snow().query(
        "sys_user_grmember",
        query=f"group={group_id}",
        fields=["user"],
        limit=25,
    )
    return _dump({"group": group, "members": members})


@mcp.tool(annotations=READ_ONLY)
def get_active_outages() -> str:
    """List outage/degradation records that are currently open (no end time, or
    end time in the future). Use early in an investigation to rule out an
    already-known outage as the cause of symptoms."""
    rows = snow().query(
        "cmdb_ci_outage",
        query="endISEMPTY^ORend>=javascript:gs.nowDateTime()^ORDERBYDESCbegin",
        fields=["cmdb_ci", "type", "begin", "end", "short_description", "details"],
    )
    return _dump(rows) if rows else "No active outages recorded."


@mcp.tool(annotations=READ_ONLY)
def search_knowledge(query: str) -> str:
    """Full-text search of published knowledge articles: runbooks, known-error
    articles, operational procedures. Use to find documented remediation steps
    for the symptoms being investigated.

    Args:
        query: Free-text search terms (e.g. "checkout 500 promo").
    """
    rows = snow().query(
        "kb_knowledge",
        query=f"workflow_state=published^123TEXTQUERY321={query}",
        fields=["number", "short_description", "topic", "text", "sys_updated_on"],
        limit=5,
    )
    return _dump(rows) if rows else f"No knowledge articles matched '{query}'."


@mcp.tool(annotations=READ_ONLY)
def get_open_problems(query: str = "") -> str:
    """List open problem records, including known errors. Known errors often
    explain recurring symptoms and carry documented workarounds.

    Args:
        query: Optional free-text filter (e.g. "checkout").
    """
    q = "active=true^ORDERBYDESCsys_updated_on"
    if query:
        q = f"123TEXTQUERY321={query}^{q}"
    rows = snow().query(
        "problem",
        query=q,
        fields=[
            "number", "short_description", "known_error", "state",
            "cmdb_ci", "workaround", "cause_notes", "sys_updated_on",
        ],
    )
    return _dump(rows) if rows else "No open problems found."


@mcp.tool(annotations=READ_ONLY)
def find_similar_incidents(query: str) -> str:
    """Full-text search of resolved/closed ServiceNow incidents. The close notes
    say how comparable incidents were actually fixed — often the fastest path to
    a hypothesis.

    Args:
        query: Free-text symptoms (e.g. "checkout errors promo code").
    """
    rows = snow().query(
        "incident",
        query=f"123TEXTQUERY321={query}^stateIN6,7^ORDERBYDESCsys_updated_on",
        fields=[
            "number", "short_description", "cmdb_ci", "priority",
            "close_code", "close_notes", "resolved_at",
        ],
        limit=5,
    )
    return _dump(rows) if rows else f"No resolved incidents matched '{query}'."


def main() -> None:
    mcp.run(
        transport="streamable-http",
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "8385")),
    )


if __name__ == "__main__":
    main()
