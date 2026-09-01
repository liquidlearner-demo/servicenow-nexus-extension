# SE rollout: ServiceNow demo environments as standard kit

Status: proposed (Chris Bell, Sep 2026). POC first, then productionise into the
existing sales-demo GCP infrastructure.

## Why

Every enterprise deal has ServiceNow in it. A seeded PDI + the `snow-mcp`
connector turns "we integrate with your automation stack" into a live demo
beat: alert fires → Investigation finds the causing change record and
known-error KB *in ServiceNow* — with zero ServiceNow AI licensing. Making this
standard SE kit means any SE can run the story, not just whoever built it.

## Components

### 1. PDI keepalive service ("snowday")

PDIs get reclaimed under the July 2026 policy: any instance ≥90 days old with
no **explicit login** in the previous 10 days
([KB3140725](https://support.servicenow.com/kb?id=kb_article_view&sysparm_article=KB3140725)).
PDIs also hibernate after ~30 min idle. Prior art: PagerDuty's SNOWDAY;
OSS equivalents: [keep-instance-alive](https://github.com/jd-m3/keep-instance-alive),
[wakeup gist](https://gist.github.com/assertivist/0dc26b4de33eeea667c0d70fcff33a59).

Design (fits the `incident-io-sales-demo` GCP project patterns):

- **Cloud Run job + Cloud Scheduler**, daily. Iterates a roster of PDIs.
- **Credentials in Secret Manager**, one secret per SE PDI — same shape as the
  per-rep secrets used by the AE demo env onboarding script.
- **Login logic:** POST `/login.do` with instance credentials (a UI-style
  login, which is what the reclamation rule counts — don't rely on REST
  basic-auth calls qualifying as "explicit login"). If the response is the
  hibernation page, wake the instance via a headless (Playwright) login to the
  Developer Portal, then retry.
- **Failure alerting:** emit to an incident.io alert source (dogfood) and/or a
  Slack channel, so a PDI drifting toward reclamation is visible days before
  it's gone.

Note on ownership: PDIs are bound to individual developer-portal accounts —
there's no org-owned pool. So the model is per-SE dev accounts with the
keepalive service holding their PDI credentials, not one central account.

### 2. Curated PDIs

- `seed/seed_pdi.py` is the standard curation: storefront topology matching the
  AE demo (CIs, dependencies, promo-rollout change, known-error KB, resolved
  incident). Idempotent — reclaimed instance = re-request + one command.
- Onboarding mirrors the AE demo env pattern: an `onboard-se-pdi <slug>` script
  that prompts for instance URL + credentials, writes the Secret Manager
  entries, and adds the SE to the keepalive roster.
- Advanced users extend the seed with account-specific topology before big
  demos (e.g. mirror the prospect's actual service names).

### 3. Hosted snow-mcp per SE

Options, in order of preference:

1. **Piggyback the per-rep demo VM** — add the `snow-mcp` container to the
   existing MIG bootstrap, exposed via the same LB/IAP pattern
   (`snow.{rep}.gtm.incident.dev`). Least new infrastructure; the rep's Nexus
   connector points at their own endpoint.
2. **Shared Cloud Run service**, parameterised per instance via path or header
   routing. Less infra per SE but multi-tenant credential handling to design.

## Sequencing

1. POC on Chris's PDI (in flight) — prove the demo beat end to end.
2. Show and tell in #solutions-eng-team; validate demo script with 1–2 SEs.
3. Keepalive service + onboarding script into `infrastructure/projects/sales-demo`
   (platform eng review — same channel as the AE demo env work).
4. Standard rollout: PDI request + onboard script as part of SE demo-env setup.

## Open questions

- Does platform eng want this in the sales-demo Terraform from day one, or
  script-first like the AE env began?
- One shared demo-workspace connector vs per-SE connectors in each SE's own
  incident.io workspace (collision considerations mirror the AE env
  workspace-naming issue).
- Whether to also keepalive the seeded *data* (PDI resets on release upgrades
  wipe it — the seed script is the answer, but the keepalive job could re-run
  it weekly as insurance).
