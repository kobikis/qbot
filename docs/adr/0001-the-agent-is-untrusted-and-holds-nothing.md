# The agent runs in a container that holds no secrets and no data

qbot is two parts:
- **The qbot app:** a trusted Python process on the Mac. It runs the UI, Slack, Telegram, schedules, watches, the Inbox and the database, and it holds every secret in the macOS Keychain.
- **The qbot agent:** deepagents plus qbot's tools, in a Docker container. The container holds no token and no Owner data. Its only route out is the **gateway**, a port of the app that only the agent's Docker network reaches. The gateway adds the credentials to each allowed call: the model, MCP servers, GitHub, web pages.

**Why:** the agent reads text strangers write (mail, web pages, issues, MCP results), and no model reliably tells data from instructions. That makes the agent the place a prompt injection acts, so we assume it can be taken over at any moment. Private data plus untrusted content plus a way out is the "lethal trifecta" (Simon Willison). The split means a hijacked agent has no token to steal and no route out except what the gateway already allows. deepagents itself runs the model, tools and MCP clients in one process and "trusts the LLM". Its docs recommend keeping tokens in a proxy outside, which is this gateway.

## Considered options
- **One process holding the tokens:** simpler, but any tool or library bug could leak a token to whoever wrote the last email.
- **A separate gateway process:** as in software-factory's Assistant (its ADR-0004). It's folded into the app here, because both are trusted and one less process is one less thing to keep alive.

## Consequences
- **Two moving parts:** Docker Desktop must run, and the agent image is rebuilt on each release. The image carries a label with its code hash, so a stale image is detected.
- **A dead container loses nothing.** Tasks queue and resume (ADR-0002).
- **No shell or code execution in the agent.** If one is added later, the container is its sandbox, and its network needs its own rule.

Origin: software-factory ADR-0004 and its amendments (gateway, container), and the grilling record in `docs/design/2026-12-19-split/`.

## Amendment (qbot#4): how the agent reaches the gateway, and only the gateway

On Docker Desktop for macOS a container can't be given a network that ends at one Mac port, and the Mac can't
listen on a Docker network. So the route and the right to use it are two separate things.

**The route (no general egress).**
- The gateway is a second listening socket of the app process, `127.0.0.1:3180` (`QBOT_GATEWAY_PORT`). The one
  server sends each request to the gateway or to the UI by the port its socket accepted it on (never by a
  header), so the gateway isn't served on 3100 and the UI isn't served on 3180.
- The agent's container is on `qbot-agent`, a Docker network made `--internal`: it has no route out at all, not
  to the internet and not to the Mac. qbot refuses to start the agent if that network exists without being
  internal.
- A relay container (`qbot-agent-relay`, the agent's own image, locked down the same way) is on `qbot-agent`
  under the alias `qbot-gateway`, and on its own egress network. It passes TCP from `qbot-gateway:8080` to
  `host.docker.internal:<gateway port>` and nowhere else; Docker Desktop delivers that to the Mac's loopback.
- The container gets no env, no mount and no published port. A tmpfs `/tmp` is its only writable place.

**The right to use it (other local processes can't act as the agent).** Any process on the Mac, and any other
container, can open `127.0.0.1:3180`, so being able to connect proves nothing.
- Each Task gets its own key: 256 random bits, written only to the container's stdin (never its env, arguments
  or files), and revoked when the Task ends. The ticket's per-boot key became a per-Task key: a leaked key then
  dies with its Task, and the key fixes what the caller may touch (its own Task's checkpoints, its own models,
  its own tool-call counts).
- The gateway also refuses a caller that isn't on loopback, a `Host` other than `qbot-gateway`, and anything a
  browser sends (`Origin` or `Sec-Fetch-*`), so a web page or a DNS-rebinding name can't use it even if it knew
  a key.
- The UI's own guard (ADR-0005 amendment) still refuses `host.docker.internal` and every other non-local host
  name. It wasn't loosened for the agent: the agent never needs the UI, and the relay reaches the gateway's port
  only.

**The model call** goes through the gateway too: the agent's Anthropic client has the gateway as its base URL
and the Task's key as its "API key". The gateway forwards only the Messages API, for the Task's model
or its Subagents' (ADR-0006), never with `mcp_servers`, and swaps the key for the Owner's from the Keychain;
it never follows a redirect.

**Tests and dev** run the same agent code in-process (no Docker), calling the gateway's app with no socket
through the same checks. One CI job builds the image and runs a smoke Task in it against a fake model server
(`make agent-image`, `make agent-smoke`); its probe checks that the agent's network reaches the gateway and
nothing else. On Linux (CI), `host-gateway` isn't the host's loopback, so the smoke test alone adds a forwarder
on the host to the loopback gateway; the gateway itself is unchanged.

**The image** holds the agent's code and its locked dependencies only, built from `docker/agent.Dockerfile`
with an ignore file that lets nothing else in. It is labelled with a hash of that code, and qbot refuses a
stale image with "Rebuild it with `make agent-image`".

## Amendment (qbot#5): Ollama through the gateway, and the budget held there

**The model a Task runs on** is chosen by the app when the Task starts (Settings → Model) and fixed in its
grant: Claude (a listed model, and another for its Subagents on a harder request, ADR-0006) or a model on
Ollama. A key for a Task on Claude can't reach Ollama, and one
for a Task on Ollama can't reach Claude.

**Ollama** is reached only through the gateway, like Claude. The gateway forwards `POST /ollama/api/chat`,
for the Task's own model only, to the Ollama address the app put in the grant: plain http on this Mac's
loopback, checked when the Owner saved it. It forwards nothing else of Ollama's API (no pull, push or delete)
and never a cloud model (by its name, and the app checks Ollama's own details of the model before the Task
starts). The agent never learns the address. Its context size (`num_ctx`) comes from the app too, since
deepagents can't learn it from Ollama.

**The per-Task budget is enforced at the gateway, not in the agent.** The gateway reads the token counts in
each answer Claude sends back (before the agent sees them), prices them from Anthropic's list prices, and
refuses the Task's next model call once the estimate reaches the budget. A hijacked agent can't skip or
reset it: it holds neither the counts nor the key. A Task may go over its budget by at most one model call,
so the line it ends with says what it spent. Ollama's calls are counted in tokens and cost nothing.

## Amendment (qbot#17): GitHub through the gateway, read only

**GitHub is reached only through the gateway, like the model.** The agent calls qbot's `github_*`
gateway tools; the app reads the Owner's token from the Keychain on each call and sends the request
itself. The agent never holds a GitHub token and can't name a URL.

- **The token is fine-grained**, for the repos the Owner picks. Settings → GitHub checks a pasted
  token by reading only (whose it is, which repos, what it can read), never by writing, and refuses
  a classic token, which reaches every repo.
- **An allow-list in the app** (`qbot.github.allow_list`) names every path qbot sends to GitHub:
  search, an issue or pull request with its comments, reviews and files, commits, check runs,
  statuses, Actions runs and contents, in a repo named `owner/name`. qbot sends only GETs, follows no
  redirects, and refuses any other path before it is sent.
- **Notifications use a second token alone**, a classic token with only the `notifications` scope
  (GitHub's notifications API takes no fine-grained token). qbot sends it only to `/notifications`,
  and refuses an answer that shows the token can do more.
- **What GitHub returns is external content and a private read**: issue and pull request text is
  written by strangers. Each tool marks its Task as having read external content before it answers,
  and is outbound to github.com, so GitHub closes after a private read held by anyone else (ADR-0004
  amendment qbot#14).
- Commenting or opening issues, each approved by the Owner, comes later as Proposal kinds.

## Amendment (qbot#96): the Owner's recordings are opened in a container, and heard on the Mac

**A recording is opened where it can reach nothing.** Audio decoders are written in C and read whatever a
file says it is, so a crafted file would strike there. Each recording gets a container of its own
(`qbot-hearing`), locked down as the agent's is and with no network at all: the file goes in on stdin and
plain samples come out on stdout, five minutes of them at most.

**The words are written down by a process on the Mac**, outside Docker, because containers can't use the
Mac's graphics chip: in a container the same recordings took 11 to 39 seconds, on the chip 1 to 3. That
process runs as the Owner's user, so it isn't contained; what makes that acceptable is that it is given
nothing but samples (any bytes at all are valid ones), and none of the app's env or secrets. Its Python
packages are pinned by hash in an environment of their own, so none reaches the app or the agent's image, and
its models are pinned by revision and SHA-256. No transcription service hears the Owner.

- **Only what the Owner recorded counts as their words**: in Slack a clip Slack marks as recorded there, by
  the Owner; in Telegram a voice message that wasn't forwarded; in web chat the Record button. An audio file
  is someone else's voice as far as qbot knows, and is not heard.
- **What is said is a question, never a chat command.** A word heard wrong must not save, change or delete
  anything by itself. Slack and Telegram show what was heard; web chat puts it in the question box, for the
  Owner to fix and send. Anything the Task then proposes waits for approval as always.
- **Two models, chosen by language**, since no one model writes both well: ivrit.ai's got 8% of Hebrew words
  wrong where OpenAI's got 20%, but writes English in Hebrew letters (34% wrong against 2.4%). A small model
  picks the language first.

## Amendment: a container waits for the next Task

Starting a container and importing the agent's code took about 2 of the first seconds of every Task, so the
app starts one ahead (`qbot.container.spare`). It changes nothing a Task may reach:

- **It is the same container**, locked down the same way, started from the same image and stopped where the
  agent reads its Task on stdin. While it waits it holds no key and none of the Owner's words.
- **Tasks still never share one.** A spare is taken once and runs that Task alone; the next one is started
  after it.
- **It is used only if it can be trusted**: still running, holding today's agent code, and at most 30 minutes
  old. Otherwise it is removed and the Task starts its own, as before.

It costs about 150 MB of memory in Docker while it waits.
