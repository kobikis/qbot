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
