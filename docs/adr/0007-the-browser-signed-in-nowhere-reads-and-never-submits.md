# The Browser: its own container, signed in nowhere, reads and never submits

Many of the Owner's requests (a hotel stay, a fare, a product on a site with no API) need a real browser, and web fetch can't run a site's JavaScript or fill in its search form. Decided 2026-12-21: qbot gets a **Browser** that is signed in nowhere, holds nothing, and only reads. Whatever it finds comes back as links the Owner opens.

- **Its own container.** The app drives the Browser in a locked-down container of its own: no secrets, no Owner data, public HTTPS only (as `qbot.mcp.net`). It never runs in the agent container or in the app's process. A page is hostile input and browsers get exploited, so an exploit must land somewhere that holds nothing (ADR-0001).
- **Small gateway tools.** The agent's own loop drives it through gateway tools (`open_page`, `read_page`, `click`, `fill`, `select`). `read_page` returns the page as a text snapshot of its accessibility tree with numbered elements, never a screenshot. Every step is capped, metered and logged, and what a page says is external content (`qbot.tasks.external_reads`). There is no second model loop with a budget of its own.
- **One Task, one fresh browser.** Each Task gets one tab, and no cookies, cache or storage carry over to another Task. Calls are recorded by their tool-call id, so a resumed Task gets the recorded result back instead of clicking again (a gateway tool must be safe to run twice).
- **Outbound to whoever the page is.** The Browser's tools are outbound with no operator, like web fetch, so the gateway closes them after any private read (ADR-0004). That includes a Conversation that read something private earlier.
- **Off until the Owner turns it on** in Settings → Browser. It is one switch, with no list of allowed sites.

**Considered options.**
- *Signed in with the Owner's logins:* rejected for now. It would reach checkouts and check-ins, but it would put the Owner's sessions within reach of a hijacked agent.
- *Submits forms, each as a Proposal:* rejected while the Browser is anonymous. A booking needs the Owner's name and email, which is a private read going out.
- *Playwright in the app process:* rejected. It would put an exploited browser next to the Keychain and the database.

**Consequences.** The Browser *stages* a purchase or booking but can't finish one: a cart it fills lives in its own session, so the Owner gets deep links, not a checkout. A later ticket may add **take-over**: the Owner opens the live tab from the web UI, the agent's access to it closes for good, and the Owner finishes the job themselves.

## Amendment (qbot#57): the container, its one way out, and the words

**The container** (`qbot-browser`, `make browser-image` from `docker/browser.Dockerfile`) is
Playwright's own image pinned by digest, Playwright's Python client pinned by hash
(`docker/browser/requirements.txt`, kept out of qbot's own dependencies), and one script,
`docker/browser/driver.py`. It is run locked down as the agent is (ADR-0001), field by field in
`qbot.browser.container`: its own non-root user, a read-only root, every capability dropped, no new
privileges, `--init`, memory, CPU and process limits, a `noexec` tmpfs `/tmp` holding the fresh
profile. No env, no mount, no published port. Chromium runs without its own inner sandbox
(Playwright's default in a container): the locked container is the sandbox.

- **Driven over stdio.** The app runs `docker run -i` for each Task and writes one JSON request a
  line on its stdin; the driver answers one line on stdout. No port means nothing but the app can
  drive it. Every answer is parsed strictly with caps, and the driver's own words never reach the
  model: a failure is one of a few words (`timeout`, `unreachable`, `failed`…) that the app words
  itself. A line it can't read, or a container that stops, loses the page.
- **One container per Task**, started on its first `open_page` and removed when the Task ends,
  after 10 idle minutes (a Task waiting in the Inbox holds no Chromium), when it stops answering
  past its load time and a grace, and when the app stops. A Task whose browser was discarded is
  told to open the page again.
- **Its one way out** is the app's filtering proxy (`qbot.browser.proxy`, `127.0.0.1:3181`,
  `QBOT_BROWSER_PROXY_PORT`), reached as the agent reaches the gateway: the container's network,
  `qbot-browser`, is `--internal`, and a relay (`qbot-browser-relay`, the agent's relay in the
  agent's image) on it as `qbot-browser-proxy` passes TCP to the proxy's port on the Mac and
  nowhere else. Chromium sends every connection there, loopback ones too. The proxy allows only
  `CONNECT` to port 443, of a name that looks public and resolves only to public addresses
  (`qbot.mcp.net`'s rule), and connects to the address it checked. A redirect or a script's
  request is a new `CONNECT`, checked afresh, so rebinding a name doesn't get through. It reads
  nothing it passes and adds nothing: it holds no secret.
- **In the browser:** no downloads, no service workers, `window.open` gives nothing and any
  second page is closed, no file is ever chosen for an upload, and a navigation that isn't a GET
  (a posted form) is aborted.
- **The snapshot** is built in the page: headings, links with where they go, buttons, fields
  with their label (before a placeholder) and value, selects with their options, and the text
  between; hidden text (`display`, `visibility`, `opacity`, zero size, moved off the page) is
  never read out. Each name is put on one line, stripped of control characters and cut; the
  whole is cut to 15,000 characters at a line's end, under a header saying it is the site's own
  words and the offset to read on from (`read_page(offset)` reads on without asking the browser
  again).
- **Closing.** Every Browser tool shares one line under the answer when the gateway closes them
  after a private read (`Outbound.closed_line`): "Skipped the Browser: closed after a private
  read. Start a new Conversation to use the Browser."

## Amendment (qbot#60): working a search form, still never submitting

`click(n)`, `fill(n, text)` and `select(n, option)` act on what the Task's last snapshot
numbered, and each answers with the page as it then is.

- **Checked against the last snapshot first**, in the app: a number it doesn't have, `fill` on
  anything but a text field, `select` on anything but a select or with an option it doesn't
  list, are refused in words, and the browser is never asked. A file input and a password field
  are refused outright (the Browser never uploads and is signed in nowhere). A click on a link
  to an address `open_page` would refuse (`http:`, the LAN) is refused the same way; a
  `javascript:` link runs the page's own script, like a button.
- **Never submits.** A form that would be posted is stopped in the page before it goes (a guard
  that runs before the page's own scripts, on the submit event and `form.submit()`), and any
  navigation that isn't a GET is still aborted by the browser itself. A GET form (a search)
  goes, so a results page carries the search in its address: that is the deep link the Owner
  gets. Requests a page's scripts make (`fetch`, often a POST to a search API) are not stopped:
  the Browser holds nothing of the Owner's to send, and blocking them would break most search
  pages. A posted form, a download, a pop-up or a file chooser gets nothing, and the answer says
  the page tried (`Page.blocked`), so the model gives the Owner the link instead.
- **One tab.** A link or form meant for a new window opens in the Task's tab; `window.open`
  gives nothing; any other page is closed.
- **Caps:** 30 page actions a Task, opens and reads included, counted in the database
  (`browser_steps`) before each reaches the browser, so they hold across the Task's runs and a
  restart, and forgotten when it ends. Reading on in the last snapshot (`read_page` with an
  offset) asks the browser nothing and isn't counted. `fill` takes at most 500 characters.
  A field that takes something other than any text is shown with its kind (`textbox (date)`).

## Amendment (qbot#63): a resumed Task never repeats a Browser step

A click can't be undone, so "safe to run twice" (ADR-0002) means the Browser answers a re-run
step as it did the first time, without acting again.

- **The tool-call id reaches the tool.** The agent sends the model's id for each call with it
  (`/tools/call` `call_id`, from LangChain's `ToolRuntime`); the checkpoint holds the call, so a
  resumed Task re-runs the step under way under the same id. Every gateway tool gets it as
  `ToolContext.call_id`; only the Browser uses it so far. The id is the agent's word, so it is
  only ever looked up within its own Task, and checked to be the shape models give them.
- **Each Browser call is recorded** by (Task, id) before it runs, with its tool and arguments,
  and its answer once it has one, a refusal's words included (`browser_calls`). The same id
  again gets that answer back: the browser isn't asked and the 30-action count doesn't move.
  The same id with another tool or other arguments is refused.
- **A step finishes even if the agent stops mid-call:** it and its recording run apart from the
  agent's request, so a replay that arrives while the step is still under way waits for it. One
  recorded as started but never answered was under way when the app stopped: what it did to the
  page isn't known, so the Task's browser (if any) is discarded and the Task is told the page
  was lost.
- **A lost browser** (its container stopped, it sat idle, the app restarted) answers "The page
  was lost, open it again with open_page." for every step until the Task opens a page, which
  starts a fresh browser. A Task that never opened one is told to open one.
- The recording and the count go when the Task ends.

## Amendment: a site's robot check is left alone

Some sites answer an automated browser with a robot check ("Just a moment...", "make sure you're
not a robot") in place of the page. The model read one as a page with no answer on it, and gave up
after a single try with other tools unused.

- **Told apart in the app** (`qbot.browser.robot_check`), by the titles and sentences these pages
  are known to use, in English and Hebrew, and only on a page of at most 2,000 characters. An
  article about robot checks, or a form with an "I'm not a robot" box, isn't taken for one. A kind
  it doesn't know is read as any other page, as before.
- **qbot never tries to pass one.** The site is saying it doesn't want automated visitors. `click`,
  `fill` and `select` on the page are refused, and the Browser doesn't disguise itself.
- **The model is told what to do instead,** above the page's own words: leave this site, use
  another tool or site, and if nothing else has the answer, tell the Owner so with the link.
- A page can pose as a robot check, and gains only that the Task looks elsewhere.
