# Integration hubs for qbot (state at 2026-12-19)

Research only. Nothing was installed and no accounts were created. Sources are vendor docs, pricing, status and trust pages, GitHub repos and CVE databases. Secondary sources are marked. Where a vendor's own pages disagree with each other, this note says so.

## The question in qbot terms

qbot's agent runs in Docker with no secrets. The gateway holds every token. MCP connections are Off / Ask / On per tool. **Private-read closing** means that once the agent has read private data, every On tool of a connection run by a *different operator* closes for the rest of the task.

`packages/foreman/src/mcp-operator.ts` decides who the operator is:
- normally, the registrable domain of the URL;
- on shared hosting, the whole host;
- on `smithery.ai`, the host plus the first path segment;
- on localhost or an IP, the whole host and port.

The rule assumes that two connections from one operator can't leak to each other, because "that operator already holds what was read".

**That assumption breaks for a hub.** If Gmail and Slack both come through Pipedream, Pipedream has already seen the Gmail data. Slack hasn't, and Slack is where the data ends up once the agent posts it. Under today's rule, every hub connection shares one registrable domain:

| Hub | Domain that becomes the operator |
|---|---|
| Pipedream | `pipedream.net` |
| Composio | `composio.dev` |
| Zapier | `zapier.com` |
| Arcade | `arcade.dev` |
| self-hosted n8n | `localhost:5678` |

So "Gmail read → Slack post" would **not** close. Whichever hub is chosen, qbot needs a rule change. See [Fit with qbot](#fit-with-qbots-rules-the-key-finding).

---

## Headline events since mid-2026 (affect every recommendation)

- **Pipedream breach, Dec 2–10 2026.**
  - What happened:
    - The attacker got into Pipedream's development environment on Dec 2.
    - On Dec 3 they exploited a flaw in the Workspace Invitation system and took "static API keys belonging to end users of a subset of our customers".
  - What Pipedream did:
    - Turned the whole service off on Dec 4.
    - Revoked all Connect client secrets and user API keys on Dec 10.
    - Brought Connect back late on Dec 10, with some integrations still down.
  - Fallout: Perplexity turned off its Pipedream-powered connectors.
  - On Dec 18 Pipedream said it would "deprecate Workflows now", earlier than the planned 2027-03-31 sunset.
  - Sources: [status.pipedream.com](https://status.pipedream.com/), [StepSecurity write-up](https://stepsecurity.io/blog/pipedream-security-incident).
- **Composio breach, disclosed May 21 2026.**
  - How they got in: a chain through an internal agentic monitoring tool and the connector auto-remediation system, ending in code execution in the tool sandbox. Employees' Gmail OAuth tokens were also abused.
  - What leaked:
    - about 0.3% of active connections, of which 5,001 were GitHub, 12 Gmail, 5 Strava, and 1–2 each for Slack, Notion, Linear, Calendar and others;
    - 5,241 API keys that were possibly exposed;
    - a token that could reach the production codebase.
  - What changed afterwards:
    - APIs no longer return tokens;
    - envelope encryption for OAuth credentials;
    - hashed API keys;
    - IP allow-listing;
    - an optional customer-managed KMS;
    - third-party audits by AppSecure and Latacora.
  - Sources: [Composio bulletin](https://composio.dev/blog/composio-may-2026-security-incident), [Material Security analysis](https://material.security/resources/the-composio-breach-one-token-10242-doors).
- **Smithery joined Arcade (announced Aug 2026).** Smithery's MCP Proxy and managed identity **shut down on 2026-10-31**. Smithery is now only a public, non-proxied registry. Sources: [smithery.ai/future](https://smithery.ai/future), [Arcade blog](https://arcade.dev/blog/smithery-joins-arcade).
  - qbot side note: the `PATH_HOSTED = {"smithery.ai"}` entry in `mcp-operator.ts` now covers a proxy that no longer exists. Keeping it is harmless.
- **Klavis has pivoted.** The GitHub repo is now "[DEPRECATED] Legacy Klavis AI MCP integrations". The company focuses on RL environments, and hosted MCP continues for existing customers only. Sources: [github.com/Klavis-AI/klavis](https://github.com/Klavis-AI/klavis), [klavis.ai](https://www.klavis.ai/pricing).
- **Workday bought Pipedream.** The deal was announced Nov 2025 and expected to close by Jan 2026 ([Workday press release](https://newsroom.workday.com/2025-11-19-Workday-Signs-Definitive-Agreement-to-Acquire-Pipedream)).
  - Pipedream's site now says "Pipedream has joined Workday".
  - Its pricing page is aimed at B2B Connect customers.
  - Nango, a competitor, notes that Connect had no changelog entries after Oct 2025 ([Nango blog](https://nango.dev/blog/learnings-from-the-pipedream-and-composio-security-incidents)). That is secondary and biased.

---

## 1. Pipedream (Connect, hosted MCP)

**What it offers**
- 3,000+ apps and 10,000+ tools, generated from Pipedream's registry of prebuilt actions, one tool per action ([MCP docs](https://pipedream.com/docs/connect/mcp)).
- Developer endpoint: `https://remote.mcp.pipedream.net/v3`. It speaks SSE and streamable HTTP, chosen automatically.
  - One MCP server per app, picked with `x-pd-app-slug`.
  - The other headers are `x-pd-project-id`, `x-pd-environment` and `x-pd-external-user-id`. Each can also be sent as a query parameter.
  - Optional headers: `x-pd-account-id`, `x-pd-oauth-app-id`.
  - Source: [developer docs](https://pipedream.com/docs/connect/mcp/developers).
- Personal or consumer endpoint: `https://mcp.pipedream.net/v2`, one URL for all apps. You sign in with a separate Pipedream MCP account and choose apps ([users docs](https://pipedream.com/docs/connect/mcp/users)). `mcp.pipedream.com` returned 503 on 2026-12-19.
- Triggers exist: deployed triggers send events to a webhook. Each event costs credits ([pricing](https://pipedream.com/pricing)). Workflows, the old way to "watch" things, is now deprecated.

**Auth and custody**
- Pipedream holds every token. Credentials are "encrypted at rest and all requests are made through Pipedream's servers". OAuth grants are encrypted with AWS KMS AES-256-GCM, rotated yearly ([security page](https://pipedream.com/docs/privacy-and-security)).
- You can bring your own OAuth client (`oauthAppId`), but Pipedream still stores the resulting tokens ([OAuth clients](https://pipedream.com/docs/connect/managed-auth/oauth-clients)).
- The endpoint is authenticated with a bearer token from a client-credentials grant against `api.pipedream.com/v1/oauth/token`. After the breach, private-key JWT is the safer client auth: users of it needed no action on Dec 10.

**Self-hosting**
- An open-source MCP server package exists (`@pipedream/mcp`), but it still calls Pipedream's API for accounts and tokens.
- The tokens can't be self-hosted.

**Pricing**
- Free plan: development environment only, with a daily credit cap and a limited number of connected accounts.
- Production needs Startup: $150/month billed monthly, or $99/month billed annually, with 10k credits.
- A credit is 30 seconds of compute per tool call or proxy request ([pricing](https://pipedream.com/pricing), [pricing docs](https://pipedream.com/docs/pricing)).
- The personal `mcp.pipedream.net/v2` route is described as free for your own use.

**Security and privacy**
- SOC 2 Type II (report on request), HIPAA BAA, GDPR DPA.
- "Pipedream does not store or log request payloads or response bodies when you use Connect via API or MCP" ([security page](https://pipedream.com/docs/privacy-and-security)).
- Incidents: the Dec 2026 breach above, and an earlier security incident in April 2023 ([community post](https://pipedream.com/community/t/2023-04-02-security-incident/5433)).

**Fit with qbot**
- The developer endpoint gives a separate MCP server per app, but every one sits on `remote.mcp.pipedream.net` and the app is named in a header or query string. qbot sees one operator.
- The personal `/v2` route is one URL for all apps.

**Maturity**
- Around since about 2019, now owned by Workday.
- Workflows is dead. Connect is stated to be supported, but there is a fresh breach and little visible change since the acquisition.

## 2. Composio

**What it offers**
- 1,000+ toolkits. Its own pages say 1,500+ in one place and 2,000+ in another ([correcting-the-record post](https://composio.dev/blog/correcting-the-record-soc2-credentials-integrations)).
- One tool per action, with slugs such as `GMAIL_FETCH_EMAILS`.
- Three ways in:
  - **Composio Connect** (consumer): `https://connect.composio.dev/mcp`, streamable HTTP, one URL for every app. Auth is a browser sign-in or the `x-consumer-api-key` header. It exposes 7 meta-tools, including `COMPOSIO_SEARCH_TOOLS`, `COMPOSIO_MULTI_EXECUTE_TOOL` (up to 50 tools per call) and remote bash and Python sandboxes ([docs](https://docs.composio.dev/docs/composio-connect.md)).
  - **Sessions with `mcp: true`** (developer): the client gets `session.mcp.url` and `session.mcp.headers` (`x-api-key` is project-scoped; `x-user-api-key` reaches every project).
    - You can restrict with `toolkits=` and `tools={"gmail": {"enable": [...]}}`.
    - A **direct-tools preset** turns off the search, workbench and multi-execute tools, so `tools/list` returns exactly the allowed tools. The docs call this "the closest equivalent to a classic hosted MCP server" ([sessions-via-mcp](https://docs.composio.dev/docs/sessions-via-mcp)).
    - The session itself can require approvals ([tool access](https://docs.composio.dev/docs/sessions/tool-access)).
  - **Single-toolkit MCP servers** (`composio.mcp.create(... allowed_tools=[...])`): one URL per server. `x-api-key` is required by default for new orgs. Composio now says to use sessions instead ([server management](https://docs.composio.dev/docs/mcp-server-management)).
- Triggers: a signed POST to one webhook URL per project. Delivery is realtime (Slack, Gmail, Calendar, Notion and others) or by polling every 2 minutes ([triggers](https://docs.composio.dev/docs/triggers)).

**Auth and custody**
- Composio holds the tokens in a central vault. AES-256-GCM, decrypted in an isolated runtime and injected into requests.
- You can use your own OAuth client through a custom auth config, but tokens still live with Composio.
- Since the breach, the API won't export tokens, which is a lock-in point.

**Self-hosting**
- Enterprise only: bring-your-own-cloud, VPC or self-hosted.
- A customer-managed KMS option is new since the breach, and with it the credential proxy runs in the customer's cloud.

**Pricing**
- Developer Hobby plan: $0, no card, 100k tool calls/month (20k on "managed apps"), 50k trigger events, hard cap.
- Pro: $29/month ([platform pricing](https://composio.dev/pricing/platform)).
- Consumer Free: 10k calls/month ([pricing](https://composio.dev/pricing)).
- A few hundred calls a month costs **$0**.

**Security and privacy**
- SOC 2 Type II and ISO 27001, said to cover the whole business.
- **By default, tool-call arguments and responses are logged for up to 1 year.**
- Zero data retention is a paid add-on (Pro, +$0.0001 per call) and is not on Hobby ([data retention](https://docs.composio.dev/docs/security/data-retention)).
- No training on payloads.
- Incidents: the May 2026 breach, and SDK CVEs including CVE-2026-59807 (path validation bypass) ([NVD](https://nvd.nist.gov/vuln/detail/CVE-2026-59807)).

**Fit with qbot**
- You can make one session or server per app, so URLs differ by ID, but they are all on `composio.dev`. qbot sees one operator.
- The direct-tools preset fits qbot's per-tool Off/Ask/On well.

**Maturity**
- Started around 2023, and the API changes quickly: MCP servers became sessions, and v3 became v3.1.
- Expect migrations.

## 3. Zapier MCP

**What it offers**
- 10,000+ apps. Streamable HTTP at `https://mcp.zapier.com/api/v1/connect` ([clients](https://docs.zapier.com/mcp/get-started/clients.md)).
- Two modes ([how tools work](https://docs.zapier.com/mcp/overview/how-tools-work.md)):
  - **Agentic** (default): 16 meta-tools, such as `discover_zapier_actions` and `enable_zapier_action`.
  - **Managed**: one tool per configured action, a fixed tool list, and per-tool **locked field values**. For example, lock the Slack channel to one channel. This is a strong exfiltration control.
- No triggers through MCP. "Watch" use cases need a Zap that calls a webhook, and Webhooks by Zapier is a premium feature.

**Auth and custody**
- Zapier holds the app credentials: "your MCP client never handles a third-party API key" ([connections](https://docs.zapier.com/mcp/overview/how-connections-work.md)).
- The endpoint uses OAuth, or a per-server connection token sent as `Authorization: Bearer` (or `?token=`). Every server shares the same URL, and the token tells them apart.
- No bring-your-own OAuth client for consumers. White-label setups are a separate product.

**Self-hosting**
- No. There is no VPC or on-prem option. It is multi-tenant, in AWS us-east-1 ([MCP security](https://docs.zapier.com/mcp/security)).

**Pricing**
- Each successful call costs 1 task from 2027-01-05. Calls are free until then, and failed calls cost nothing ([usage](https://docs.zapier.com/mcp/usage)).
- Free plan: 100 tasks/month.
- Professional: $19.99/month billed annually ($29.99 monthly) for 750 tasks ([pricing](https://zapier.com/pricing)).
- A few hundred calls a month means about $20–30/month.

**Security and privacy**
- SOC 2 Type II, plus SOC 3 in the trust center.
- The MCP History tab logs tool calls. MCP prompts, responses and activity logs count as customer content under the [retention policy](https://zapier.com/legal/data-retention-deletion), which keeps general history for about 29–69 days. Enterprise can set it lower.
- Incidents:
  - Feb 2025: an attacker reached internal code repositories through a 2FA misconfiguration. Those repos held customer data copied in for debugging. Zapier says Zap and app tokens were not affected ([TechRadar](https://www.techradar.com/pro/security/zapier-tells-customers-their-data-may-have-been-accessed)).
  - Nov 2025: Zapier's npm packages were compromised ([Zapier notice](https://docs.zapier.com/platform/news/2025/npm-package-sec-inc)).

**Fit with qbot**
- One URL for every server, so qbot sees exactly one operator.
- Managed mode with locked fields is the best per-tool control among the hubs.

**Maturity**
- Zapier has been around since 2011. MCP launched in 2025.
- The most stable company of the group, though MCP pricing has changed twice in 2026.

## 4. Arcade.dev (now also owns Smithery)

**What it offers**
- 7,500+ tools across 81 MCP servers ([arcade-mcp README](https://github.com/ArcadeAI/arcade-mcp)). That is far fewer apps than Pipedream, Composio or Zapier.
- **MCP Gateways** at `https://api.arcade.dev/mcp/{slug}`, streamable HTTP. You pick exactly which tools each gateway exposes, and you can make many gateways.
- A gateway can also federate remote MCP servers you register yourself.
- An optional "tool recommendation" mode works like search instead of listing every tool ([gateways](https://docs.arcade.dev/guides/mcp-gateways)).
- No triggers or webhooks product was found.

**Auth and custody**
- Arcade keeps tokens in its own vault, with an extra AES-256 layer on token fields ([Arcade Cloud](https://docs.arcade.dev/operate/deploy/arcade-cloud)).
- Your own OAuth provider "takes precedence" over Arcade's ([auth providers](https://docs.arcade.dev/en/home/auth-providers)).
- Gateway auth options:
  - Arcade Auth (OAuth);
  - your own OIDC;
  - "Arcade Headers", which sends a project-wide API key as a bearer token plus `Arcade-User-ID`. The docs warn against giving that key to agents;
  - headless token exchange (beta).

**Self-hosting**
- Enterprise only: Helm, AWS or Azure Marketplace, or air-gapped ([pricing](https://www.arcade.dev/pricing)).
- The `arcade-mcp` framework (MIT) lets you write and run your own MCP servers anywhere.

**Pricing**
- Free: 2,000 tool calls/month.
- Team: $25/month plus $0.01 per call.
- A few hundred calls a month costs **$0**.

**Security and privacy**
- SOC 2 Type II.
- **Training is opt-out:** tool queries, execution inputs and execution results "may be used to improve Arcade's ML/AI models" and kept up to 5 years unless an admin opts out. This is the main privacy catch for qbot.
- Execution logs can be turned off, given a retention period, or purged.
- Platform logs are kept up to 1 year. Everything is in the US.
- No breach found. The Smithery 2025 path-traversal bug (GitGuardian, fixed June 2025) happened before Arcade owned Smithery.

**Fit with qbot**
- One gateway per app gives a distinct path (`/mcp/gmail-read` vs `/mcp/slack-post`), but both are on `arcade.dev`. qbot sees one operator unless the rule changes.

**Maturity**
- Started around 2024 and is growing, with the Smithery acquisition. Smaller catalogue.

## 5. Klavis
- Deprecated as above. Hosted MCP is for existing customers only; the repo (Apache-2.0, about 5.8k stars) is legacy.
- **Do not adopt.**

## 6. Smithery
- Since 2026-10-31 it is only a registry. Proxying, OAuth and "managed identity" are gone, and verified servers list their direct URLs.
- Still useful for *finding* official remote MCP servers. It is no longer a hub.
- Past incident: GitGuardian found a path traversal in Smithery's build system that leaked a fly.io token with control over 3,243 hosted apps. It was fixed in June 2025 and published in October 2025 ([GitGuardian](https://blog.gitguardian.com/breaking-mcp-server-hosting/)).

## 7. n8n (self-hosted)

**What it offers**
- 400+ built-in integrations. The README also says "1500+" counting community nodes ([repo](https://github.com/n8n-io/n8n)).
- **MCP Server Trigger** node: one MCP endpoint per workflow, over SSE or streamable HTTP. Auth can be none, bearer, header, or n8n OAuth2 (node v2+). Each attached tool node, or sub-workflow, becomes one tool ([docs](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-langchain.mcptrigger/)).
- **Instance-level MCP**: one URL (`…/mcp-server/http`) with OAuth or a personal-token bearer.
  - Exposes `search_workflows` and `execute_workflow`.
  - From 2.13 it can also *build and edit* workflows, and from 2.34 it can manage agents. **Keep it off for qbot**: an agent that can write workflows can make its own exfiltration path ([docs](https://docs.n8n.io/connect/connect-to-n8n-mcp-server)).
- The MCP Client node can call other MCP servers.
- Triggers are native: polling triggers for Gmail and others, plus webhook nodes. They can call qbot's gateway.

**Auth and custody**
- Everything stays on the Mac. Credentials are encrypted with `N8N_ENCRYPTION_KEY`.
- **Self-hosted n8n must use your own OAuth clients.** Managed OAuth2 is Cloud-only ([Google credentials](https://docs.n8n.io/integrations/builtin/credentials/google/oauth-single-service/)).
- That means one developer app per provider, owned by the owner. Some providers make that painful or need app review.

**Self-hosting**
- Community Edition is free under the Sustainable Use License, which is fine for personal use.
- Nothing has to stay hosted.

**Pricing**
- Self-hosted: $0.
- Cloud Starter: €20/month (annual) for 2.5k executions, with MCP included ([pricing](https://n8n.io/pricing/)).

**Security**
- Patching is a real maintenance burden. 2025–2026 brought a string of critical CVEs:
  - CVE-2026-21858 "Ni8mare": unauthenticated, CVSS 10;
  - CVE-2026-21877: authenticated RCE, 9.9–10;
  - CVE-2025-68613 and its bypass CVE-2026-25049 (9.4);
  - CVE-2026-1470 (9.9), CVE-2026-21893, CVE-2026-25052.
- The 1.x line lost support on 2026-03-15. Sources: [Rapid7](https://www.rapid7.com/blog/post/etr-ni8mare-n8scape-flaws-multiple-critical-vulnerabilities-affecting-n8n/), [CSA Singapore](https://www.csa.gov.sg/alerts-and-advisories/alerts/al-2026-011/), [The Hacker News](https://thehackernews.com/2026/02/critical-n8n-flaw-cve-2026-25049.html).
- Kept on loopback with no public webhooks, the exposure is much smaller, but it still needs updating every month.

**Fit with qbot**
- Every workflow URL is `localhost:5678/...` (or `host.docker.internal:5678`), so qbot sees one operator for every app.
- Splitting would need separate hosts or ports, such as one instance per app, which is impractical, or the rule change below.

**Maturity**
- Around since 2019, about 215k GitHub stars, very active. The MCP features change from release to release.

## 8. Activepieces (self-hosted)

**What it offers**
- Piece counts differ by page: 280+ to about 400 MCP servers in the repo README, and 770+ integrations on the marketing site ([repo](https://github.com/activepieces/activepieces), [MCP docs](https://www.activepieces.com/docs/mcp/overview)).
- MCP URLs: `/mcp` (one project) or `/mcp/platform` (all projects), with OAuth.
- Tools are coarse: `ap_run_action`, which searches for actions and runs them, `ap_set_project_context`, and flow-management groups.
- Flows that start with an "MCP Tool" trigger appear as their own tools.
- Piece sets restrict which actions are allowed.
- Native flow triggers.

**Auth and custody**
- Tokens stay in your database.
- By default it uses Activepieces-owned OAuth apps. `AP_CLOUD_AUTH_ENABLED` turns that off ([env vars](https://www.activepieces.com/docs/install/configuration/environment-variables)).
- Replacing them with your own OAuth clients per piece is documented as an **enterprise** feature ([manage OAuth2](https://www.activepieces.com/docs/admin-guide/guides/manage-oauth2)).

**Self-hosting**
- Community Edition is MIT. `packages/ee` is commercial.

**Pricing**
- Self-hosted Community Edition: $0.
- Cloud: Free gives 1,000 credits/month (1 credit per `ap_run_action`). Plus is $20/month ([pricing](https://www.activepieces.com/pricing)).

**Security**
- Many 2026 CVEs:
  - CVE-2026-48499: cross-tenant, CVSS 9.3, fixed in 0.84.0;
  - CVE-2026-73081: command injection;
  - CVE-2026-73083: sandbox escape;
  - plus SSRF, XSS and path traversal ([NVD](https://nvd.nist.gov/vuln/detail/CVE-2026-48499), [OSV](https://osv.dev/vulnerability/CVE-2026-73081)).
- Community reports of self-hosted MCP connections dropping.

**Fit with qbot**
- One URL per project, and the meta-tool `ap_run_action` can run any action in the piece set. qbot can't gate individual actions with Off/Ask/On. **Poor fit.**

**Maturity**
- Started around 2022–23, about 26k stars, active. The MCP features were reworked in 2025–26.

## 9. Other contenders

- **First-party remote MCP servers, one per vendor.** This is what qbot already does for Google.
  - Slack: `https://mcp.slack.com/mcp`, GA since Feb 2026. Streamable HTTP, no SSE, no dynamic client registration ([Slack docs](https://docs.slack.dev/ai/slack-mcp-server/)).
    - It needs a registered Slack app with a fixed app ID, confidential OAuth (client_id plus secret) and an IP allow-list.
    - That fits qbot: the gateway holds the client secret.
  - Notion: `https://mcp.notion.com/mcp`.
  - Linear: `https://mcp.linear.app/mcp`.
  - GitHub: `https://api.githubcopilot.com/mcp/`.
  - Atlassian: `https://mcp.atlassian.com/v2/mcp`.
  - These URLs come from aggregators, so confirm each in the vendor's docs. Catalogue: [awesome-remote-mcp-servers](https://github.com/jaw9c/awesome-remote-mcp-servers/).
  - **Each is its own operator under qbot's existing rule. No middleman holds tokens and there is no extra bill.**
- **Nango**: open source under the Elastic License. Free self-hosting covers only auth and the proxy; the MCP server and other features need Cloud or Enterprise (secondary source). It is built for SaaS developers ([free self-hosting](https://nango.dev/docs/guides/platform/free-self-hosting)).
- **Merge Agent Handler**: B2B. Its own pricing page is inconsistent; a third party reports Free at 2k credits and Pro at $1,000/month ([pricing](https://www.merge.dev/pricing/agent-handler)). Not for one person.
- **Paragon ActionKit**: price by sales quote only ([pricing](https://useparagon.com/pricing)). Not for one person.
- **Docker MCP Gateway / Toolkit**: an open-source local proxy that runs MCP servers in containers ([docs](https://docs.docker.com/ai/mcp-catalog-and-toolkit/mcp-gateway/)).
  - A way to run community MCP servers locally.
  - Puts many servers behind one local endpoint, which has the same one-operator problem.
  - Means running Docker-managed servers next to qbot's own container.

---

## Fit with qbot's rules (the key finding)

1. **No hub endpoint gives per-app operators under today's `mcpOperator()`.**

   | Hub | What separates apps | What qbot sees |
   |---|---|---|
   | Pipedream | app in a header or query | `pipedream.net` |
   | Composio | server or session ID in the path | `composio.dev` |
   | Zapier | the token only, same URL | `zapier.com` |
   | Arcade | gateway slug in the path | `arcade.dev` |
   | n8n, Activepieces | localhost path | `localhost:port` |

2. **For a hub, "same operator" is the wrong thing to exempt.** The hub has seen the read data, but the destination app (Slack, email recipients, Notion) hasn't. If qbot adopts a hub, add a `HUB_HOSTED` set. Every connection on those hosts becomes its own operator, keyed by the full URL plus the app selector (header or token).
   - Suggested hosts: `pipedream.net`, `pipedream.com`, `composio.dev`, `zapier.com`, `arcade.dev`.
   - Do the same for any localhost automation server the owner marks as a hub.
   - This "splits, never joins", which matches the file's own security principle.
   - The cost: reading Gmail through the hub then closes Slack through the same hub, which is exactly what we want.
3. **Even with that split, a hub is one place where every token lives.** One breach there exposes every app at once, as Pipedream (Dec 2026) and Composio (May 2026) showed. Per-vendor servers spread that risk.
4. **Tool granularity matters for Off/Ask/On.**
   - Good: Composio's direct-tools preset, Zapier managed mode, Arcade gateways with a fixed tool list, Pipedream (one tool per action), n8n's per-workflow trigger.
   - Bad: meta-tool modes. Composio Connect, Zapier agentic mode, Arcade tool recommendation and Activepieces `ap_run_action` hide many actions behind one tool. Under them, "On" means "anything". qbot should refuse or force Ask on known meta-tools such as `*_MULTI_EXECUTE_*`, `enable_zapier_action`, `ap_run_action` and `execute_workflow`.

## Comparison table

| | Apps | Remote MCP | Fixed per-action tools | Triggers | Who holds tokens | Self-host | Few hundred calls/month | Payload logging | Recent incidents | qbot operator split |
|---|---|---|---|---|---|---|---|---|---|---|
| **Pipedream Connect** | 3,000+ | Yes, SSE and HTTP | Yes, per app | Yes, deployed triggers | Pipedream (bring-your-own client possible) | No | Personal route free; production $99–150/month | None per docs | **Dec 2026 breach**; Workflows killed | No (`pipedream.net`) |
| **Composio** | 1,000–2,000 | Yes, HTTP | Yes, direct-tools preset | Yes, webhook | Composio (bring-your-own client possible) | Enterprise only | $0 (Hobby) | **Up to 1 year** unless paid ZDR | **May 2026 breach**; SDK CVEs | No (`composio.dev`) |
| **Zapier MCP** | 10,000+ | Yes, HTTP | Yes, managed mode plus locked fields | No (Zaps only) | Zapier | No | about $20–30/month | History, about 29–69 days | 2025 repo breach (tokens not hit) | No (`zapier.com`, one URL) |
| **Arcade** | 81 servers, 7.5k tools | Yes, HTTP | Yes, gateway picks | No | Arcade (bring-your-own client possible) | Enterprise only | $0 (2k free) | Logs configurable; **training opt-out** | None found | No (`arcade.dev`) |
| **Klavis** | 100+ | Legacy | n/a | n/a | Klavis | Old Docker images | n/a | n/a | n/a | **Deprecated** |
| **Smithery** | registry | Proxy gone 2026-10-31 | n/a | n/a | n/a | n/a | n/a | n/a | 2025 fly.io token | Registry only |
| **n8n self-hosted** | 400+ | Yes, per-workflow and instance-level | Yes, per workflow | Yes, native | **Owner, on the Mac** (own OAuth clients) | Yes, free | $0 | Owner-controlled | **Many critical CVEs in 2025–26** | No (`localhost:port`) |
| **Activepieces self-hosted** | 280–770 | Yes | **No** (meta-tool) | Yes, native | Owner (default OAuth apps are AP's) | Yes, MIT | $0 | Owner-controlled | Many 2026 CVEs | No |
| **First-party servers** (Google, Slack, Notion, Linear, GitHub, Atlassian) | one each | Yes, HTTP | Yes | Mostly no | The vendor itself (owner's app for Slack) | n/a | $0 | Vendor's own | Vendor's own | **Yes, natively** |

## Recommendation (single owner: security first, low maintenance)

1. **Default: no hub. Use each vendor's own remote MCP server**, as already done for Gmail and Calendar.
   - Next candidates: Slack (`mcp.slack.com`, needs the owner's own Slack app), Notion, Linear, GitHub and Atlassian if wanted.
   - Each is a separate operator under today's rule, so private-read closing works unchanged.
   - No third party holds the tokens, nothing extra to pay, nothing to patch.
2. **Only for long-tail apps with no first-party server, add one hosted hub.** Before connecting it, ship the `HUB_HOSTED` "every connection is its own operator" rule and Ask-forcing for meta-tools.
   - Pick by priority:
     - **Zapier MCP in managed mode**: the most mature company, locked fields, no token theft on record, about $20/month. The downside is that it holds all your tokens and keeps history for a month or two.
     - **Composio with the direct-tools preset**: if cost or triggers matter. Free for this volume, good filtering. The downsides are the May 2026 breach and logs kept for a year unless you pay for ZDR.
     - **Arcade**: only after opting out of training. Small catalogue.
   - **Avoid Pipedream for now.** It was breached this month, its owner is changing direction, and Workflows is gone.
   - Avoid Klavis (deprecated) and Smithery (no longer a hub).
3. **Self-hosted n8n or Activepieces doesn't beat a hosted hub for this owner.**
   - Self-hosting wins only on token custody.
   - The costs:
     - you must register and maintain your own OAuth client for every provider in n8n;
     - frequent critical CVEs mean monthly patching;
     - one localhost URL is still a single operator, so qbot needs the same rule change;
     - Activepieces' MCP is a coarse meta-tool that defeats per-tool Off/Ask/On.
   - qbot's own gateway already does the custody job: it holds tokens and runs the MCP client. A self-hosted automation server would be a second, larger, less-audited token store.
   - n8n *is* worth it only as a **trigger engine**: polling apps with no push, then calling qbot's gateway webhook. In that case, keep instance-level MCP and workflow authoring turned off.
