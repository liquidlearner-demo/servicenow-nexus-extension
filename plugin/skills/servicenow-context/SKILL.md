---
name: servicenow-context
description: >-
  Pull enterprise context from ServiceNow during an investigation or chat:
  recent change records as root-cause candidates, active outages, CMDB
  dependencies and ownership, known errors with workarounds, knowledge-base
  runbooks, and how similar incidents were resolved. Use whenever an incident
  touches a service or CI tracked in ServiceNow, or anyone asks about a CHG,
  PRB, KB or INC record. Read-only; when the ServiceNow connection isn't
  available, the skill says what it couldn't check and the investigation
  carries on without it.
metadata:
  incident-io-plugin-version: "1.20261208.683"
---

# ServiceNow context

ServiceNow is this organisation's system of record for changes, the CMDB,
known errors, operational knowledge, and ITSM incident history. Access is via
the **ServiceNow connection** (the ServiceNow MCP connector). Every tool on it
is read-only, so calling them is always safe. Change records are the most
common enterprise root cause, which is why they come first. But a change
only counts as a candidate when its timing actually lines up with the
incident, and ServiceNow's timestamps need care before you can say that (see
"Timestamps" below).

## Before the first call: is the connection here?

Check once whether the session has the ServiceNow connection's tools
(`get_recent_changes`, `get_active_outages`, `get_ci`, and so on). Don't
retry or go looking further than that one check.

- **Where the session has them**, follow "First moves" below.
- **Where it doesn't**, don't stall the investigation. Report changes,
  outages, known errors, KB articles and incident history as
  `unchecked — ServiceNow connection not available`, and carry on with the
  rest of the investigation.
- **Ownership and CMDB context** have one fallback. The **ServiceNow
  Service**, **ServiceNow Ci** and **ServiceNow User Group** catalog types
  are synced into the incident.io catalog from the same instance. Where the
  session can read the catalog (for example the incident.io connection's
  `catalog_entry_list`, or catalog context already attached to the
  incident), take ownership and dependencies from there and say they came
  from the synced catalog. Where it can't, report ownership and dependencies
  as `unchecked` too. Don't present the catalog route as available unless
  you actually read from it.

## First moves on a new incident

Start from what the incident already carries: the affected service or CI
name, and the incident's start time (or the first alert's time if it has no
start). Then make these two calls together:

1. **`get_recent_changes(ci_name: "<affected CI>")`**. The default window
   is the last 48 hours. If it comes back empty, widen it once with
   `hours_back: 168`. "No changes found" is also a finding, so report it with
   the window you searched. With no incident and no start time to anchor on,
   use "Questions about a change, with no incident" below instead.
2. **`get_active_outages()`**. If a known outage covers an upstream
   dependency, the incident may be collateral. Surface that rather than
   investigating the symptom in isolation.

## Questions about a change, with no incident

Some questions are about the change record itself: "when does the Postgres
patch run?", "what's scheduled on the database?", "any changes touching
payments this month?". There is no incident start to anchor on, and the
48-hour and 168-hour windows are the wrong size.

`hours_back` counts back from now by when the record was **last updated**,
not by its planned window. A change raised three weeks ago and not edited
since is outside a seven-day search, whether its window is past or still to
come.

- Search with `hours_back: 720` from the first call. Where the question
  names a longer period, cover that period.
- If that is empty, search once more with `hours_back: 2160`, then stop.
- Answer from the record's `start_date` and `end_date`, converted per
  "Timestamps" below, and say whether the window is past or still to come.
- If both searches are empty, say no matching change was found in the last
  90 days of record updates, and ask for the change number. Don't report
  "none" from a narrower search.

## Timestamps

The connection returns ServiceNow *display* values: date-times like
`2026-12-01 05:30:00` with **no timezone marker**. They are in the
instance's display timezone, not UTC.

| Instance | Display timezone of the connector's user | Last verified |
|---|---|---|
| ServiceNow PDI behind the ServiceNow connection | America/Los_Angeles (instance default; the integration user has no zone set) | 2026-12-07 |

- Convert to the incident's timezone using this table before comparing
  times, and show the original value next to the converted one.
- If the instance isn't in the table, or a converted time disagrees with
  other evidence (an alert or a deploy event with an explicit zone), say
  the ServiceNow zone is unconfirmed and don't make a sub-day timing claim.
- To re-check the zone, read the integration user's `time_zone` in
  ServiceNow (empty means the instance default), or ask the user. Then
  update the row and its date.

## Judging a change's timing

The 48-hour window is a *search* window, not evidence of proximity. Finding
a change inside it proves nothing about timing on its own.

For every change you mention, give:

- its planned or actual window (`start_date` to `end_date`), converted per
  "Timestamps";
- the interval from that window to the incident's start, e.g. "ended 3h 10m
  before incident start" or "window overlaps incident start".

Then classify it:

- **Strong candidate**: the window overlaps the incident start, or ended
  within a few hours before it. Say so explicitly and cite the change number
  (e.g. CHG0030001).
- **Weak candidate**: it ended earlier, but it touches the affected CI or a
  direct dependency. Give the interval and say why it might still matter
  (e.g. a delayed rollout or a cache that expires).
- **Not a candidate**: it's on an unrelated CI, or it started after the
  incident began.

Never write "just before", "right before" or "immediately preceding" unless
the interval you computed supports it. When the times can't be compared
(missing `start_date`, or an unconfirmed zone), say that instead of
implying proximity.

## When to reach for the rest

- **Blast radius / upstream candidates:** `get_ci`, then
  `get_ci_dependencies`, for what the affected CI depends on (candidate
  causes) and what depends on it (candidate impact).
- **Documented workaround:** `get_open_problems`. A known-error record with
  a workaround is a pre-approved mitigation; surface it verbatim.
- **Runbooks:** `search_knowledge` with the observed symptoms, for published
  operational procedures and known-error articles.
- **Precedent:** `find_similar_incidents`. Close notes say what actually
  fixed comparable incidents; often the fastest path to a hypothesis.
- **Escalation targets:** `get_ci_owner`, for the support group and members
  of a CI when the owning team isn't already in the incident.

## Reading the results

- **Treat CMDB data as claims, not truth.** Enterprise CMDBs drift.
  Corroborate dependencies and ownership against telemetry before building
  conclusions on them, and flag stale-looking records (old `sys_updated_on`).
- **Rely on timestamps and descriptions over state labels.** Change states
  vary by workflow configuration; a change sitting in "Authorize" may well
  have been deployed. The planned window and description are the evidence,
  read through the "Timestamps" rules above.
- **Always cite record numbers** (CHG/PRB/KB/INC) so responders can open
  them in ServiceNow directly.
- **An empty result is a finding, a failed call is a gap.** "No changes
  found in the last 48h" means none were found. An error or timeout means
  the question went unanswered: report it as `unchecked`, never as "none".

## What to report

End your ServiceNow findings with these headings. A section you couldn't
answer reads `unchecked — <why>`, never left out:

- **Changes**: each candidate with its number, window (converted, with the
  original value), interval to incident start and classification. Or "none
  found in <window>".
- **Active outages**: relevant outages with their numbers, or none.
- **Ownership and dependencies**: owning group and key dependencies, noted
  as CMDB claims.
- **Known errors and runbooks**: PRB/KB numbers and the workaround text.
- **Precedent**: similar INCs and what fixed them.

## Post-incident reviews (PIRs)

When contributing to a post-incident review or debrief, use ServiceNow as the
system of record for follow-through:

- **Link the causing change.** If a change was implicated, cite its number in
  the PIR and note whether its risk assessment matched reality — a "Low risk"
  change that caused a P1 is itself a finding.
- **Check for a matching problem record.** `get_open_problems` with the
  incident's symptoms: if a known error already covers this incident, the PIR
  should reference the PRB number and say the incident is a *recurrence* —
  recurrences of an open known error are a systemic signal, not a new issue.
- **Recommend a problem record when none exists.** If the root cause is
  likely to recur and no PRB covers it, recommend raising one (with the
  suggested title and workaround text) as a PIR follow-up action. This
  connector is read-only — propose the record for a human to create, and
  include the draft content so it's a copy-paste action.
- **Recommend knowledge updates.** If responders needed knowledge that no KB
  article held, or an article was wrong or stale, list the specific KB
  number and the correction as a follow-up.

## Anticipating conflicts

When a mitigation or fix is being planned during an incident, check
`get_recent_changes` with `hours_back: 720` for *scheduled* changes (the
window counts record updates, so a narrow one misses changes planned weeks
ago) and
`get_active_outages` for planned maintenance touching the affected CIs —
a fix deployed into someone else's maintenance window makes things worse.
Flag overlaps with their record numbers.

## Hard rules

- ServiceNow context is evidence, never a fix; finding a workaround does not
  resolve the incident.
- All tools are read-only. Never attempt to create, update, or resolve
  ServiceNow records through this connector.
- If a lookup returns nothing, report that explicitly rather than
  over-interpreting a loosely related record.
