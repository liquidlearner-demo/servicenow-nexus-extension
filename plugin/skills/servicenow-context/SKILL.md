---
name: servicenow-context
description: >-
  Pull enterprise context from ServiceNow during an investigation via the
  ServiceNow MCP connector. ALWAYS trigger at the start of a new incident
  investigation when the affected service or component is tracked in
  ServiceNow (in enterprise environments, assume it is): the first action is
  get_recent_changes for the affected CI — a recent change is the most common
  enterprise root cause — followed by get_active_outages to rule out an
  already-known degradation. Also use whenever the investigation needs
  dependency or ownership context (CMDB), a documented workaround (known
  errors), an operational runbook (knowledge base), or precedent from how
  similar incidents were resolved. All tools are read-only.
---

# ServiceNow context

ServiceNow is this organisation's system of record for changes, the CMDB,
known errors, operational knowledge, and ITSM incident history. Access is via
the **ServiceNow MCP connector**. Every tool is read-only — using them is
always safe.

## First moves on a new incident

1. **`get_recent_changes(ci_name=<affected service>)`** before forming
   hypotheses. A change whose window overlaps incident start is a strong
   root-cause candidate — say so explicitly and cite the change number
   (e.g. CHG0030001). Widen `hours_back` to 168 if the default window is
   empty. "No recent changes" is also a finding — cite it.
2. **`get_active_outages()`** — if a known outage covers an upstream
   dependency, the incident may be collateral; surface that rather than
   investigating the symptom in isolation.

## When to reach for the rest

- **Blast radius / upstream candidates:** `get_ci` then
  `get_ci_dependencies` — what the affected CI depends on (candidate causes)
  and what depends on it (candidate impact).
- **Documented workaround:** `get_open_problems` — a known-error record with
  a workaround is a pre-approved mitigation; surface it verbatim.
- **Runbooks:** `search_knowledge` with the observed symptoms — published
  operational procedures and known-error articles.
- **Precedent:** `find_similar_incidents` — close notes say what actually
  fixed comparable incidents; often the fastest path to a hypothesis.
- **Escalation targets:** `get_ci_owner` — the support group and members for
  a CI when the owning team isn't already in the incident.

## Reading the results

- **Treat CMDB data as claims, not truth.** Enterprise CMDBs drift.
  Corroborate dependencies and ownership against telemetry before building
  conclusions on them, and flag stale-looking records (old `sys_updated_on`).
- **Rely on timestamps and descriptions over state labels.** Change states
  vary by workflow configuration; a change sitting in "Authorize" may well
  have been deployed. The planned window and description are the evidence.
- **Always cite record numbers** (CHG/PRB/KB/INC) so responders can open
  them in ServiceNow directly.

## Hard rules

- ServiceNow context is evidence, never a fix; finding a workaround does not
  resolve the incident.
- All tools are read-only. Never attempt to create, update, or resolve
  ServiceNow records through this connector.
- If a lookup returns nothing, report that explicitly rather than
  over-interpreting a loosely related record.
