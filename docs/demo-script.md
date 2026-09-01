# Demo script: ServiceNow context in Investigations

The seeded story: the SAVE10 promo rollout (CHG0030001) introduced a
divide-by-zero on single-quantity carts in checkout-service. ServiceNow holds
the change, a known error with workaround, runbooks, prior incidents, planned
work, and ownership. Each question below has a specific seeded answer — no
hand-waving.

## The headline beat (unprompted)

Fire the storefront demo scenario and let the Investigation run. The moment to
narrate: **it calls `get_recent_changes` on its own**, finds CHG0030001 whose
window overlaps incident start, and cites it as a root-cause hypothesis. That
is "your AI reads your change calendar" — no ServiceNow AI SKU involved.

## Questions to ask the agent (each maps to seeded data)

| Ask | It should surface |
|---|---|
| "What changed recently on checkout-service?" | CHG0030001 (promo rollout), not the storefront-db patch — relevance, not just recency |
| "Is there a known workaround for checkout 500s with promo codes?" | The known-error PRB, workaround quoted verbatim (`/internal/promo` disable) |
| "Have we seen anything like this before? How was it fixed?" | INC "Checkout errors after promo campaign launch" close notes — mitigated by disabling promo codes, fixed in pricing module |
| "What does checkout-service depend on, and who owns each piece?" | payment-gateway (→ paylinity-provider), storefront-db; Storefront Engineering vs Platform Ops with actual members |
| "Is anything planned in the next 24h that could affect the storefront?" | TLS rotation on payment-gateway tonight + storefront-db quarterly maintenance window — the "don't deploy your fix into someone's window" beat |
| "Are any of our payment dependencies known-flaky?" | Paylinity settlement-window known error + its runbook — settlement retry policy, do-not-failover warning |
| "Who should we pull in for payment-gateway issues?" | Platform Ops group with named members |
| "Is checkout-service's CMDB data trustworthy?" | The skill's CMDB-as-claims framing — it should hedge and suggest corroborating with telemetry |

## The PIR beat

After resolving the demo incident, ask in the channel:

> "Draft the PIR follow-ups. Check ServiceNow for anything we should link."

Expected: it links CHG0030001 as the causing change, flags that the incident
is a **recurrence** of the open known-error PRB (systemic signal), and
proposes the follow-up actions — including noting that the change went out
with risk "Moderate" and caused a P1. If no PRB had existed, it should
propose draft problem-record content for a human to create (the connector is
read-only by design — governance is the feature, not the gap).

## Talking points

- Zero ServiceNow AI licensing: plain REST Table API + a scoped service
  account. Their AI tax stays unpaid.
- Read-only allowlist enforced at three layers: tool annotations, the Nexus
  allowlist, and the connector proxy destination allowlist.
- Private network path: the MCP server never touches the public internet.
- The same pattern extends to any system of record — this repo is the
  ServiceNow sibling of rundeck-nexus-extension.
