"""Thin client for the ServiceNow REST Table API.

Uses only /api/now/table — no Now Assist, no ServiceNow AI features,
therefore no ServiceNow AI token consumption. All calls are reads.
"""

from __future__ import annotations

import os
from typing import Any

import httpx


class SnowClient:
    def __init__(
        self,
        instance_url: str | None = None,
        username: str | None = None,
        password: str | None = None,
        timeout: float = 20.0,
    ):
        self.instance_url = (instance_url or os.environ["SNOW_INSTANCE_URL"]).rstrip("/")
        username = username or os.environ["SNOW_USERNAME"]
        password = password or os.environ["SNOW_PASSWORD"]
        # 20s client timeout keeps us safely inside Nexus's 32s tool budget.
        self._client = httpx.Client(
            base_url=self.instance_url,
            auth=(username, password),
            timeout=timeout,
            headers={"Accept": "application/json"},
        )

    def query(
        self,
        table: str,
        query: str = "",
        fields: list[str] | None = None,
        limit: int = 20,
        display_value: bool = True,
    ) -> list[dict[str, Any]]:
        """Run a sysparm_query against a table, returning display values."""
        params: dict[str, Any] = {
            "sysparm_limit": str(limit),
            "sysparm_display_value": "true" if display_value else "false",
            "sysparm_exclude_reference_link": "true",
        }
        if query:
            params["sysparm_query"] = query
        if fields:
            params["sysparm_fields"] = ",".join(fields)
        resp = self._client.get(f"/api/now/table/{table}", params=params)
        resp.raise_for_status()
        return resp.json().get("result", [])

    def find_ci(self, name: str) -> dict[str, Any] | None:
        """Find a CI by exact name first, then fuzzy. Returns raw sys_id too."""
        for q in (f"name={name}", f"nameLIKE{name}"):
            rows = self.query(
                "cmdb_ci",
                query=f"{q}^ORDERBYDESCsys_updated_on",
                fields=[
                    "sys_id", "name", "sys_class_name", "operational_status",
                    "short_description", "support_group", "managed_by", "environment",
                ],
                limit=1,
                display_value=False,
            )
            if rows:
                return rows[0]
        return None
