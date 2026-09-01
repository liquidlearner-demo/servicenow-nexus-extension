"""Seed a ServiceNow PDI with demo data matching the AE storefront demo topology.

Creates (idempotent — re-runs update rather than duplicate, keyed on name/number):
- Support groups:      Storefront Engineering, Platform Ops
- Business service:    Storefront
- CIs:                 storefront-web, checkout-service, payment-gateway, storefront-db
- Relationships:       storefront-web -> checkout-service -> payment-gateway / storefront-db
- Change request:      promo-code rollout against checkout-service (implemented recently)
- Knowledge articles:  checkout 5xx runbook + known-error article for the promo bug
- Problem (known err): division error on single-quantity promo carts
- Closed incident:     prior occurrence with close notes pointing at the promo path

Demo beat: storefront demo fires the SAVE10 divide-by-zero -> Investigation calls
get_recent_changes("checkout-service") -> finds CHG for the promo rollout ->
search_knowledge finds the known-error article. Root cause traced into ServiceNow
with zero ServiceNow AI licensing.

Usage:
  export SNOW_INSTANCE_URL=https://devXXXXXX.service-now.com
  export SNOW_USERNAME=admin SNOW_PASSWORD=...
  python seed_pdi.py
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone

import httpx

BASE = os.environ["SNOW_INSTANCE_URL"].rstrip("/")
AUTH = (os.environ["SNOW_USERNAME"], os.environ["SNOW_PASSWORD"])

client = httpx.Client(
    base_url=BASE, auth=AUTH, timeout=30,
    headers={"Accept": "application/json", "Content-Type": "application/json"},
)


def dt(hours_ago: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).strftime(
        "%Y-%m-%d %H:%M:%S"
    )


def upsert(table: str, key_field: str, key_value: str, payload: dict) -> str:
    """Create or update a record keyed on key_field=key_value. Returns sys_id."""
    r = client.get(
        f"/api/now/table/{table}",
        params={"sysparm_query": f"{key_field}={key_value}", "sysparm_fields": "sys_id",
                "sysparm_limit": "1"},
    )
    r.raise_for_status()
    existing = r.json().get("result", [])
    if existing:
        sys_id = existing[0]["sys_id"]
        client.patch(f"/api/now/table/{table}/{sys_id}", json=payload).raise_for_status()
        print(f"  ~ updated {table}: {key_value}")
        return sys_id
    resp = client.post(f"/api/now/table/{table}", json={key_field: key_value, **payload})
    resp.raise_for_status()
    sys_id = resp.json()["result"]["sys_id"]
    print(f"  + created {table}: {key_value}")
    return sys_id


def get_sys_id(table: str, query: str) -> str | None:
    r = client.get(
        f"/api/now/table/{table}",
        params={"sysparm_query": query, "sysparm_fields": "sys_id", "sysparm_limit": "1"},
    )
    r.raise_for_status()
    rows = r.json().get("result", [])
    return rows[0]["sys_id"] if rows else None


def main() -> None:
    print(f"Seeding {BASE} ...")

    # --- Groups ---------------------------------------------------------
    grp_storefront = upsert(
        "sys_user_group", "name", "Storefront Engineering",
        {"description": "Owns storefront-web, checkout-service and the promo pipeline."},
    )
    grp_platform = upsert(
        "sys_user_group", "name", "Platform Ops",
        {"description": "Owns shared infrastructure: databases, gateways, networking."},
    )

    # --- CIs --------------------------------------------------------------
    cis = {
        "storefront-web": ("cmdb_ci_appl", grp_storefront,
                           "Customer-facing storefront web app."),
        "checkout-service": ("cmdb_ci_appl", grp_storefront,
                             "Handles cart checkout, pricing and promo codes."),
        "payment-gateway": ("cmdb_ci_appl", grp_platform,
                            "Third-party payment gateway integration service."),
        "storefront-db": ("cmdb_ci_database", grp_platform,
                          "Postgres database backing the storefront (storefront_db)."),
    }
    ci_ids: dict[str, str] = {}
    for name, (table, group, desc) in cis.items():
        ci_ids[name] = upsert(
            table, "name", name,
            {"short_description": desc, "support_group": group,
             "operational_status": "1", "environment": "production"},
        )

    svc = upsert(
        "cmdb_ci_service", "name", "Storefront",
        {"short_description": "End-to-end storefront business service.",
         "support_group": grp_storefront, "operational_status": "1"},
    )

    # --- Relationships (Depends on::Used by) -------------------------------
    rel_type = (
        get_sys_id("cmdb_rel_type", "name=Depends on::Used by")
        or get_sys_id("cmdb_rel_type", "sys_name=Depends on::Used by")
        or get_sys_id("cmdb_rel_type", "parent_descriptor=Depends on")
    )
    if rel_type:
        pairs = [  # parent depends on child
            (svc, ci_ids["storefront-web"]),
            (ci_ids["storefront-web"], ci_ids["checkout-service"]),
            (ci_ids["checkout-service"], ci_ids["payment-gateway"]),
            (ci_ids["checkout-service"], ci_ids["storefront-db"]),
        ]
        for parent, child in pairs:
            existing = get_sys_id("cmdb_rel_ci", f"parent={parent}^child={child}")
            if not existing:
                client.post(
                    "/api/now/table/cmdb_rel_ci",
                    json={"parent": parent, "child": child, "type": rel_type},
                ).raise_for_status()
                print("  + created cmdb_rel_ci")
    else:
        print("  ! could not find 'Depends on::Used by' relationship type — skipped rels")

    # --- The change that 'caused' the demo incident ------------------------
    # NOTE (verified on Australia-release PDI): the change model enforces state
    # transitions via business rules — you cannot set a change to Closed over
    # the API, and it will sit in New/Assess/Authorize. That's fine: the
    # get_recent_changes tool keys off timestamps + description, not state.
    chg_id = upsert(
        "change_request", "short_description",
        "Enable promo code discounts (SAVE10/SAVE5) in checkout-service",
        {
            "type": "normal",
            "cmdb_ci": ci_ids["checkout-service"],
            "assignment_group": grp_storefront,
            "risk": "3",
            "start_date": dt(7),
            "end_date": dt(6),
            "description": (
                "Roll out promotional discount codes to the checkout pricing path. "
                "Adds per-item discount calculation in checkout-service. "
                "Deployed to production; smoke tests passed on multi-item carts."
            ),
        },
    )
    # Best-effort: advance through early states; stops at the approval gate.
    client.patch(f"/api/now/table/change_request/{chg_id}", json={"approval": "approved"})
    for state in ("-4", "-3"):
        r = client.patch(f"/api/now/table/change_request/{chg_id}", json={"state": state})
        if r.status_code >= 400:
            break

    # --- Known error / problem --------------------------------------------
    upsert(
        "problem", "short_description",
        "checkout-service returns HTTP 500 when promo code applied to single-quantity cart",
        {
            "cmdb_ci": ci_ids["checkout-service"],
            "known_error": "true",
            "description": (
                "Division error in per-item discount calculation when cart quantity is 1. "
                "Introduced by the promo-code rollout change."
            ),
            "workaround": (
                "Disable promo codes via POST /internal/promo {\"enabled\": false} on "
                "checkout-service, or advise customers to add a second item."
            ),
        },
    )

    # --- Knowledge articles ------------------------------------------------
    # Verified on PDI: article publish is workflow-gated — creating with
    # workflow_state=published still lands as Draft. The script places each
    # article in the right base; publishing is two clicks in the UI (links
    # printed at the end). The search_knowledge MCP tool only returns
    # published articles, so don't skip that step.
    kb_default = get_sys_id("kb_knowledge_base", "title=Knowledge") or ""
    kb_known_error = get_sys_id("kb_knowledge_base", "title=Known Error") or kb_default
    kb_article_ids: list[str] = []
    for base, title, text in [
        (
            kb_default,
            "Runbook: checkout-service elevated 5xx",
            "1. Check recent changes to checkout-service in ServiceNow.\n"
            "2. Check promo configuration: GET /internal/promo.\n"
            "3. Inspect logs for ZeroDivisionError in the pricing module.\n"
            "4. Mitigate: disable promo codes (POST /internal/promo {\"enabled\": false}).\n"
            "5. Escalate to Storefront Engineering if errors persist after mitigation.",
        ),
        (
            kb_known_error,
            "Known error: promo discount fails on single-quantity carts",
            "Applying SAVE10/SAVE5 to a cart with quantity 1 triggers a division error "
            "in checkout-service's per-item discount calculation, returning HTTP 500. "
            "Workaround: disable promo codes. Fix tracked against the promo rollout change.",
        ),
    ]:
        payload = {"text": text, "workflow_state": "published", "active": "true"}
        if base:
            payload["kb_knowledge_base"] = base
        kb_article_ids.append(upsert("kb_knowledge", "short_description", title, payload))

    # --- A prior, resolved incident ----------------------------------------
    # A data policy makes close_code mandatory on closed incidents, and the
    # choice list varies by release ("Solved (Permanently)" is gone on newer
    # ones). Pick a valid choice dynamically — prefer "Resolved by change",
    # which is also the truthful one for this scenario.
    choices = client.get(
        "/api/now/table/sys_choice",
        params={"sysparm_query": "name=incident^element=close_code^inactive=false",
                "sysparm_fields": "value", "sysparm_limit": "30"},
    ).json().get("result", [])
    values = [c["value"] for c in choices]
    close_code = next((v for v in values if "change" in v.lower()), values[0] if values else "Solved (Permanently)")
    upsert(
        "incident", "short_description",
        "Checkout errors after promo campaign launch",
        {
            "cmdb_ci": ci_ids["checkout-service"],
            "assignment_group": grp_storefront,
            "priority": "2",
            "state": "7",  # closed
            "close_code": close_code,
            "close_notes": (
                "Spike in HTTP 500s traced to promo discount calculation on "
                "single-quantity carts. Mitigated by disabling promo codes via the "
                "internal endpoint; permanent fix shipped in checkout-service pricing module."
            ),
        },
    )

    # --- Post-seed check: are the KB articles actually published? ----------
    drafts = client.get(
        "/api/now/table/kb_knowledge",
        params={"sysparm_query": "short_descriptionLIKEcheckout^ORshort_descriptionLIKEpromo",
                "sysparm_fields": "sys_id,number,workflow_state", "sysparm_limit": "10"},
    ).json().get("result", [])
    pending = [r for r in drafts if r.get("workflow_state") != "published"]
    if pending:
        print("\nACTION NEEDED — publish these KB articles in the UI (2 clicks each):")
        for r in pending:
            print(f"  {r['number']}: {BASE}/kb_knowledge.do?sys_id={r['sys_id']}  -> click 'Publish'")
        print("search_knowledge only returns published articles, so don't skip this.")

    print("Done.")


if __name__ == "__main__":
    try:
        main()
    except httpx.HTTPStatusError as e:
        print(f"FAILED: {e.response.status_code} {e.response.text[:500]}")
        sys.exit(1)
