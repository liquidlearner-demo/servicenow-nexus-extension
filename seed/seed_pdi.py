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

def _load_env_file() -> None:
    """Fall back to server/.env (or ./.env) when SNOW_* vars aren't exported."""
    from pathlib import Path
    if "SNOW_INSTANCE_URL" in os.environ and "SNOW_PASSWORD" in os.environ:
        return
    for cand in (Path(__file__).resolve().parent.parent / "server" / ".env", Path.cwd() / ".env"):
        if cand.is_file():
            for line in cand.read_text().splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, _, v = line.partition("=")
                    os.environ.setdefault(k.strip(), v.strip().strip("'\""))
            break


_load_env_file()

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


def upsert(table: str, key_field: str, key_value: str, payload: dict,
           update: bool = True) -> str:
    """Create or update a record keyed on key_field=key_value. Returns sys_id.

    update=False makes it create-only: needed for kb_knowledge, where a
    published article is version-controlled and direct updates are ACL-blocked.
    """
    r = client.get(
        f"/api/now/table/{table}",
        params={"sysparm_query": f"{key_field}={key_value}", "sysparm_fields": "sys_id",
                "sysparm_limit": "1"},
    )
    r.raise_for_status()
    existing = r.json().get("result", [])
    if existing:
        sys_id = existing[0]["sys_id"]
        if not update:
            print(f"  = exists (create-only) {table}: {key_value}")
            return sys_id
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
        kb_article_ids.append(
            upsert("kb_knowledge", "short_description", title, payload, update=False))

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

    # ======================================================================
    # Story enrichment: depth for demo questions beyond the core beat
    # ======================================================================

    # People — so get_ci_owner returns actual escalation targets
    users = {
        "jordan.reyes": ("Jordan", "Reyes", grp_storefront),
        "sam.okafor": ("Sam", "Okafor", grp_platform),
        "alex.chen": ("Alex", "Chen", grp_storefront),
    }
    for uname, (first, last, grp) in users.items():
        uid = upsert(
            "sys_user", "user_name", uname,
            {"first_name": first, "last_name": last, "active": "true",
             "email": f"{uname}@example.com"},
        )
        if not get_sys_id("sys_user_grmember", f"user={uid}^group={grp}"):
            client.post("/api/now/table/sys_user_grmember",
                        json={"user": uid, "group": grp}).raise_for_status()
            print(f"  + grmember {uname}")

    # External vendor CI + Payments service — deeper blast-radius answers
    ci_ids["paylinity-provider"] = upsert(
        "cmdb_ci_appl", "name", "paylinity-provider",
        {"short_description": "Paylinity — external SaaS payment provider (third party).",
         "support_group": grp_platform, "operational_status": "1",
         "environment": "production"},
    )
    svc_payments = upsert(
        "cmdb_ci_service", "name", "Payments",
        {"short_description": "Payment acceptance business service.",
         "support_group": grp_platform, "operational_status": "1"},
    )
    if rel_type:
        for parent, child in [
            (ci_ids["payment-gateway"], ci_ids["paylinity-provider"]),
            (svc_payments, ci_ids["payment-gateway"]),
        ]:
            if not get_sys_id("cmdb_rel_ci", f"parent={parent}^child={child}"):
                client.post("/api/now/table/cmdb_rel_ci",
                            json={"parent": parent, "child": child,
                                  "type": rel_type}).raise_for_status()
                print("  + cmdb_rel_ci (enrichment)")

    # A scheduled change in the near future — "will anything conflict?" beat
    upsert(
        "change_request", "short_description",
        "Rotate TLS certificates on payment-gateway",
        {
            "type": "normal", "cmdb_ci": ci_ids["payment-gateway"],
            "assignment_group": grp_platform, "risk": "3",
            "start_date": dt(-6), "end_date": dt(-7),  # tonight (+6h .. +7h)
            "description": (
                "Scheduled rotation of TLS certificates on payment-gateway. "
                "Brief connection resets expected during rotation."
            ),
        },
    )

    # A red-herring recent change on a different CI — relevance discrimination
    upsert(
        "change_request", "short_description",
        "Apply Postgres minor patch to storefront-db",
        {
            "type": "normal", "cmdb_ci": ci_ids["storefront-db"],
            "assignment_group": grp_platform, "risk": "4",
            "start_date": dt(26), "end_date": dt(25),
            "description": (
                "Routine minor version patch on storefront-db. Applied via rolling "
                "restart of replicas; primary failover completed without error."
            ),
        },
    )

    # A planned maintenance window record — "anything known coming up?" beat
    upsert(
        "cmdb_ci_outage", "short_description",
        "Quarterly maintenance window: storefront-db",
        {
            "cmdb_ci": ci_ids["storefront-db"], "type": "planned",
            "begin": dt(-12), "end": dt(-13),  # +12h .. +13h
            "details": "Quarterly patching window. Read replicas serve traffic; brief elevated latency expected.",
        },
    )

    # A second known error on the payments path — recurring-issue material
    upsert(
        "problem", "short_description",
        "Intermittent 502s from payment-gateway during Paylinity settlement window",
        {
            "cmdb_ci": ci_ids["payment-gateway"], "known_error": "true",
            "description": (
                "Paylinity's daily settlement batch (18:00–18:30 UTC) intermittently "
                "slows their API; payment-gateway surfaces this as 502s under load."
            ),
            "workaround": (
                "Enable the gateway retry policy (RETRY_POLICY=settlement) during the "
                "window. Do NOT fail over providers mid-window — settlement state is "
                "not transferable."
            ),
        },
    )

    # More incident history with instructive close notes
    for short_desc, ci, notes in [
        ("Payment failures during Paylinity settlement window",
         ci_ids["payment-gateway"],
         "502 spike 18:05–18:25 UTC traced to Paylinity settlement batch (confirmed "
         "on their status page). Enabled settlement retry policy and escalated to "
         "vendor TAM; resolved by vendor. See PRB for the standing workaround."),
        ("Storefront slow pages from database connection pool exhaustion",
         ci_ids["storefront-db"],
         "Checkout latency traced to exhausted connection pool in checkout-service "
         "(max 20). Raised pool max to 50 via config change and added pool "
         "saturation alerting. No further recurrence."),
    ]:
        upsert(
            "incident", "short_description", short_desc,
            {"cmdb_ci": ci, "assignment_group": grp_platform, "priority": "2",
             "state": "7", "close_code": close_code, "close_notes": notes},
        )

    # Two more runbooks (publish in UI afterwards — see post-seed check)
    for title, text in [
        ("Runbook: payment-gateway 5xx / Paylinity degradation",
         "1. Check active outages and the Paylinity status page.\n"
         "2. If within 18:00-18:30 UTC, suspect the settlement window (see known "
         "error PRB) and enable RETRY_POLICY=settlement.\n"
         "3. Do not fail over providers during the settlement window.\n"
         "4. Escalate to Platform Ops and the Paylinity TAM if errors exceed 30 min."),
        ("Runbook: storefront-db connection pool exhaustion",
         "1. Symptom: storefront latency with idle database CPU.\n"
         "2. Check pool saturation metrics for checkout-service.\n"
         "3. Mitigate: restart checkout-service pods to clear leaked connections.\n"
         "4. Fix: raise pool max in checkout-service config via normal change."),
    ]:
        payload = {"text": text, "workflow_state": "published", "active": "true"}
        if kb_default:
            payload["kb_knowledge_base"] = kb_default
        upsert("kb_knowledge", "short_description", title, payload, update=False)

    # --- Post-seed check: are the KB articles actually published? ----------
    drafts = client.get(
        "/api/now/table/kb_knowledge",
        params={"sysparm_query": "short_descriptionLIKEcheckout^ORshort_descriptionLIKEpromo^ORshort_descriptionLIKEpayment^ORshort_descriptionLIKEstorefront",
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
