# servicenow-nexus-extension

Read-only ServiceNow context for incident.io Nexus Extensions — Investigations
and agents can query CMDB topology, recent changes, known errors, runbooks, and
incident history from an enterprise ServiceNow instance.

**Zero ServiceNow AI licensing.** The MCP server talks to the plain REST Table
API with an integration user. No Now Assist SKU, no `sn_mcp_server` plugin, no
ServiceNow AI token consumption. The intelligence lives in incident.io.

```
ServiceNow ──REST Table API──▶ snow-mcp server ──HTTPS + bearer──▶ Nexus connector
 (read-only integration user)   (8 curated read-only tools)         + skill
```

## Tools (all `readOnlyHint: true`)

| Tool | Answers |
|---|---|
| `get_recent_changes` | "What changed recently touching this CI?" — check FIRST |
| `get_active_outages` | "Is there already a known outage explaining this?" |
| `get_ci` | "What is this thing, what state is it in, who supports it?" |
| `get_ci_dependencies` | "What does it depend on / what depends on it?" |
| `get_ci_owner` | "Which group + people own this CI?" |
| `get_open_problems` | "Is this a known error with a documented workaround?" |
| `search_knowledge` | "Is there a runbook or KB article for these symptoms?" |
| `find_similar_incidents` | "How were comparable incidents resolved?" |

## POC setup (PDI)

### 1. Get a PDI
Sign up / log in at [developer.servicenow.com](https://developer.servicenow.com)
→ Request Instance. Free, resets after ~10 days idle (re-run the seed script).

### 2. Seed the demo topology
Mirrors the AE storefront demo (checkout-service promo divide-by-zero), so the
demo beat is: alert fires → Investigation finds the promo rollout **change
record** and the **known-error KB** in ServiceNow.

```bash
export SNOW_INSTANCE_URL=https://devXXXXXX.service-now.com
export SNOW_USERNAME=admin SNOW_PASSWORD=...
python seed/seed_pdi.py   # idempotent, safe to re-run
```

### 3. Run the MCP server
```bash
cd server
cp .env.example .env   # fill in instance + AUTH_TOKEN (openssl rand -hex 32)
pip install .
set -a; source .env; set +a
uvicorn snow_mcp.app:app --host 0.0.0.0 --port 8385
```
MCP endpoint: `http://localhost:8385/mcp`. Smoke test:
```bash
curl -s -X POST http://localhost:8385/mcp \
  -H "Authorization: Bearer $AUTH_TOKEN" \
  -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

### 4. Expose it
- Quick POC: `cloudflared tunnel --url http://localhost:8385` (or ngrok).
- Or the connector-proxy/private-network route used for the Rundeck extension.

### 5. Connect in Nexus
[app.incident.io/~/nexus/extensions](https://app.incident.io/~/nexus/extensions)
→ add connector → endpoint URL + bearer token → allowlist all 8 tools (all are
read-only, so Investigations can call every one unattended).

### 6. Add the skill
The skill lives in Claude-plugin format at
`plugin/skills/servicenow-context/SKILL.md` (same layout as
[rundeck-nexus-extension](https://github.com/liquidlearner-demo/rundeck-nexus-extension)):
connect this repo as a Plugin in Extensions, or upload the SKILL.md directly.
The connector gives Nexus the ability to call ServiceNow; the skill tells it
when and why.

## Repo layout

```
server/     MCP server (8 curated read-only tools, bearer auth)
seed/       Idempotent PDI seeding (storefront demo topology)
plugin/     Nexus/Claude plugin — skills teaching Investigations to use the connector
connector/  docker-compose for a dedicated incident.io connector proxy
docs/       Design + SE rollout notes
```

## Enterprise deployment notes

- **Integration user:** dedicated non-interactive user, read-only ACLs on
  `cmdb_ci`, `cmdb_rel_ci`, `change_request`, `incident`, `problem`,
  `kb_knowledge`, `cmdb_ci_outage`, `sys_user_group`, `sys_user_grmember`.
  No AI SKUs involved.
- **Basic auth restriction (recent releases, incl. fresh PDIs):** ServiceNow
  now rejects inbound basic auth unless the user is an approved path — a
  Web-Service-Access-Only service account, a MID server, or a user holding
  the `snc_basic_auth_api_access` role. Symptom: UI login works but the REST
  API returns 401 "User is not authenticated". Fix: make the integration
  user WSAO and/or grant it `snc_basic_auth_api_access`. (On a PDI: grant
  the role to `admin`.) Longer term this server should grow OAuth support
  for instances that ban basic auth outright.
- **Network:** connectors currently reach the MCP server over the public
  internet — front it with TLS + bearer auth (+ IP allowlisting if possible).
  Raise private-network requirements in #stream-ai-extensions.
- **Data residency:** Nexus stores tool-call results for investigation replay.
  If a table is sensitive, don't expose a tool for it.
- **Timeouts:** Nexus abandons tool calls at 32s. Tools here are single
  pre-shaped queries; keep any new tools the same — no deep CMDB graph walks.
