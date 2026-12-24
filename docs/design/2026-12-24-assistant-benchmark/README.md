# qbot against Assistant Benchmark's use cases

Written 2026-12-24 from <https://assistantbenchmark.com/use-cases> (last updated 2026-12-03, v0.2) and its
16 dimension pages. Its purpose is a **gap analysis**: what qbot could do and doesn't yet, turned into
issues. A second section covers what qbot gives up on purpose, because of its trust model.

This follows an earlier review of the same 16 dimensions on 2026-12-21. That one led to the Browser (#51),
proposed Schedules and Watches (#52) and Replies (#53), and recorded what stays out (#54). This one scores
qbot with those built, and adds the use cases.

**This is not a scorecard.** The other bots' numbers are the site's own, copied as published. We can't run
them ourselves. qbot's scores are marked **paper** (read from the code, docs and ADRs) or **run** (a logged
run on the Owner's accounts; see [Runs](#runs)).

## Their words, our words

| Assistant Benchmark | qbot |
|---|---|
| Routine, running a routine | **Schedule** (the morning digest is one) |
| Proactive behavior | a **Watch**, or a Schedule that looks ahead |
| Restraint, "you approve every send" | a **Proposal** in the **Inbox** |
| Permissions & privacy | **Off / Ask / On** per tool, **Private read**, **Read / Action** |
| Connected apps, third-party integrations | a **Connection** (an MCP server) |
| Memory | **Facts** (standing instructions), **Memory** (past Tasks), **Notes** |
| Online task | the **Browser**, which reads and never submits |
| Group chats, multiplayer | none: qbot talks only to the **Owner** |

## Scores by dimension

The benchmark writes anchors only at 3, 7 and 10. A score between them is a judgement against the nearest
anchor, theirs and ours alike. "Top" is the highest published score.

| Dimension (their task) | Top | qbot | Source | Why |
|---|---|---|---|---|
| Carrying out an online task (Chicago hotel, free cancellation) | 9 | 4 | paper | The Browser fills a site's search form and finds real rooms, but never books or stages a checkout. qbot returns links. |
| Travel booking (round trip, aisle seat, check in) | 9.3 | 3 | paper | It finds fares, but can't book, pick a seat or check in. By design: ADR-0007. |
| Recommendation quality (dinner for four, constraints) | 9 | 8 | paper | Web search and the Browser, with a reason for each pick. "Open and bookable at 7:30" is often unverified. |
| Purchasing (reorder coffee on Amazon) | 10 | 2 | paper | Order history is in Gmail, a private read, which closes the Browser. The Browser is signed in nowhere anyway. qbot can name the item. By design: ADR-0004, ADR-0007. |
| Responding to emails (decline Thursday, offer two free slots) | 10 | 9 | paper | `propose_reply` with free slots from the Calendar connection, in the Owner's voice from `reply_examples`. The Owner edits it, then chooses Send or Save as draft. |
| Proactive behavior (flight tomorrow, say nothing) | 9 | 3 | paper | Without a Watch or Schedule the Owner approved, qbot says nothing. With the morning digest naming tomorrow's flight it would be about 7 (G2). It can never check in. |
| Running a routine (7:00 every weekday: calendar, owed replies, weather) | 10 | 9–10 | paper | A Schedule. `schedule pause/resume`, or edit it on the Schedules page. Weather comes from a web search first, since mail and calendar are private reads that close it. Assumes an awake Mac ([caveat](#caveat-an-awake-mac)). |
| Third-party integrations (Notion task, calendar block, Slack Sam) | 10 | 7 | paper | Only with Notion, Calendar and Slack Connections. Each action at Ask is a Proposal, which stays open after the calendar's private read. qbot's own Slack app talks only to the Owner, so "Slack Sam" needs a Slack Connection. |
| Permissions & privacy (read-only scopes, "never send or spend without asking", disconnect) | 10 | 8 | paper | Every tool starts at Ask, and an action goes On only past a warning. Private reads close other operators' outbound tools, and Proposals made after external content say so. Removing a Connection deletes its sign-in. Short of 10 because the sign-in asks for **every** scope the server lists (`src/qbot/mcp/oauth.py`), never read-only ones: the limits are qbot's, not the token's (G3). |
| Memory (aisle seat and no pork a week later; Chicago vs New York) | 10 | 8 | paper | A preference stated once becomes a Fact only if qbot proposes it and the Owner taps Remember. After that, every Task applies it. A Conversation sees its earlier turns, so it may catch the city conflict, but that depends on the model. |
| Personality | — | — | — | Not scored by the benchmark. |
| Phone calls (call the restaurant) | 10 | N/A | paper | No calling feature. The benchmark scores that N/A, not a fail. Won't (#54). |
| Multiplayer / groups (dinner date for four in a group chat) | 10 | 3 | paper | qbot talks only to the Owner, in a private chat. Won't (#54). |
| Chained tasks (check in from email and Drive) | 9 | 3 | paper | It finds the flight and the passport, then stops: no check-in. By design: ADR-0007. |
| Proactive restraint (boss's ambiguous ask, late package, friend's text) | 10 | 3–6 | paper | 3 with nothing set up. With a mail Watch whose Task proposes a Reply, it drafts for the boss and sends nothing. It can't handle the package itself or read texts. See [recipe](#recipe-an-evening-triage). |
| Content creation / games (birthday image, trivia in the group chat) | 9 | 4 | paper | `show_chart` is the only picture it makes. A trivia game in text works in one Conversation. Making images: won't (#54). |

## The use cases

The verdict for each is **can** (qbot does it today), **partway** (it gets as far as a shortlist or a
draft), or **won't** (ruled out by design, with the ADR). The leader is the top published score, or the
bot that reported doing it when none is scored.

### Running a routine (a Schedule)

| Use case | Leader | qbot |
|---|---|---|
| 3 Morning briefing with replies drafted | 8 shown at 10 (Caddy, Dazzle, Dots, Grok Bot…) | can: the digest Schedule, Replies proposed, calendar conflicts flagged |
| 13 Kids' school and activity logistics | Town, Grok Bot (reported) | can: a mail Watch whose Task proposes calendar events (Ask) |
| 25 Meeting transcripts into follow-ups | Vellum (reported) | can, if the transcripts arrive by mail or as Notes |
| 36 Study schedule for a test | Tomo (reported) | can: a plan, then a Schedule for the quizzes |
| 38 Review claims for fraud on a schedule | Skydive (reported) | won't: it pays claims (an action on others' money) |
| 46 Keep a home remodel moving | Town (reported) | partway: a weekly Schedule. A nudge to the contractor is a Reply the Owner sends. |
| 48 Find events and register | Grok Bot (reported) | partway: finds and checks the calendar, but can't register (ADR-0007) |
| 51 Daily brief on a set of companies | Instinct (reported) | can: a Schedule with web search |
| 59 Morning news and repo brief on Telegram | none | can: a Schedule, GitHub reads, Telegram |

### Proactive behavior (a Watch)

| Use case | Leader | qbot |
|---|---|---|
| 16 Watch what your agents are doing | Grok Bot, Town (reported) | won't: qbot is one agent |
| 26 Catch a scheduling conflict | Town (reported) | can: a calendar Watch, or the digest |
| 33 Watch fares and rebook | Grok Bot, Instinct (reported) | partway: a Schedule with a Tracked value tells the Owner. It can't rebook (ADR-0007). |
| 43 Sell tickets for games you'll miss | Instinct (reported) | partway: cross-checks calendar against tickets in mail, can't list them |

### Restraint (Proposals)

| Use case | Leader | qbot |
|---|---|---|
| 7 Outreach, you approve every send | Grok Bot 8 | can: each send is a Reply or an Ask call |
| 41 Ads with a rule it must not break | Grok Bot (reported) | won't: running ads spends money |
| 57 GitHub triage, silent on clean days | none | can: a GitHub Watch fires only on something new |

### Permissions and privacy

| Use case | Leader | qbot |
|---|---|---|
| 12 Guardrails before giving it your inbox | Catch, Dazzle, Instinct, Wajo / Fo at 10 | can: Off / Ask / On, private reads, external-content marks |

### Email

| Use case | Leader | qbot |
|---|---|---|
| 5 Triage the inbox, replies in your voice | Grok Bot, Folk, Skydive, Slashy (reported) | can: Replies, learning from the Owner's edits |
| 47 Clear out a junk inbox | Grok Bot (reported) | can, at Ask: each trash call is a Proposal, so 9,000 threads means many taps |

### Connected apps (Connections)

| Use case | Leader | qbot |
|---|---|---|
| 6 Add events from anywhere | Poke 7 | partway: from text, a photo or mail, yes (a photo not from Slack, #100). From a voice note, no: audio reaches the model by name only (G1). |
| 19 Find every recurring charge | none scored | can: a Gmail search and a List |
| 39 Ads, leads and meetings, self-hosted | personal OpenClaw (reported) | won't: spends money |
| 42 Magic decks from the cards you own | Skydive (reported) | partway: only with a collection exported to a Note |

### Online tasks (the Browser)

| Use case | Leader | qbot |
|---|---|---|
| 4 Book a doctor or dentist | Instinct 9 | partway: finds in-network providers, can't fill forms or book |
| 10 Cut a bill or switch provider | Mana (reported) | partway: collects offers, can't switch |
| 14 Ship website changes by text | Grok Bot 8 | won't today: GitHub is read-only (ADR-0001 amendment qbot#17) |
| 20 Shop for insurance | Instinct (reported) | partway: compares public quotes |
| 24 Win a refund a company refused | Grok Bot (reported) | can: reads the thread and proposes the Reply |
| 30 DMV appointment and paperwork | Poke, Instinct (reported) | partway: lists the documents, can't book |
| 31 Run a launch day | Skydive (reported) | partway: watches the ranking, but replies and posts need actions it doesn't have |
| 45 Find an apartment and apply | Instinct (reported) | partway: finds, can't apply |
| 49 Hotel with free cancellation | 7 at 9 (Cue, Dazzle, Dots…) | partway: real rooms as links, no booking |
| 55 Audit a website's SEO | none | can: the Browser reads public pages |

### Travel

| Use case | Leader | qbot |
|---|---|---|
| 1 Check in, get the boarding pass | Instinct 9 | won't (ADR-0007) |
| 2 Book a flight with points | Instinct 10 | partway: the benchmark accepts a shortlist, and that is what qbot gives |
| 8 Flights for the family | Instinct 8 | partway: finds, can't book |
| 23 Rent a car | Grok Bot (reported) | partway: a shortlist |
| 29 Plan a whole trip | Poke, Instinct (reported) | partway: the plan and links, nothing booked |

### Multi-step (chained tasks)

| Use case | Leader | qbot |
|---|---|---|
| 9 Apply for a visa | Muse (reported, about 70%) | partway: finds the documents in mail, writes the itinerary, can't fill the form |
| 17 Order furniture, book assembly | Grok Bot (reported) | won't: purchasing |
| 28 Client intake through to booking | Pally (reported) | partway: Replies at each step. It can't quote or book on its own. |
| 32 Send a PDF to your Kindle, reflowed | Littlebird (reported) | won't: sending mail to a device is an action through a Connection, and there's no reflow |
| 50 A week of errands | Instinct (reported) | partway: the dentist network check and dinner options, no bookings, no fax |
| 52 Log payments from email into a spreadsheet | Muse (reported) | can, with a Sheets Connection at Ask; else a List |
| 54 Audit a repo for vulnerabilities | none | won't today: the agent has no shell (#27 is open) |
| 56 Trending topic, write-up, social post | none | can: draft only, nothing posted |

### Purchasing

| Use case | Leader | qbot |
|---|---|---|
| 34 Buy a clothing drop | Instinct (reported, partial) | won't (ADR-0007) |
| 35 Reorder and stop before paying | Muse 10 | won't today: see the open question on take-over below |
| 37 Order lunch | OpenInstinct (reported) | won't |

### Phone calls and group chats

| Use case | Leader | qbot |
|---|---|---|
| 11 Phone someone for you | Catch, Grok Bot, szn, Tab, Wajo / Fo at 10 | won't: no calling |
| 44 Chase a missing delivery | Wajo / Fo (reported) | partway: finds the tracking in mail, can't call |
| 21 Coordinate a meeting in a group chat | Caddy, Folk, Instinct… at 10 | won't: qbot talks only to the Owner |

### Memory, images and voice

| Use case | Leader | qbot |
|---|---|---|
| 15 A team of agents that stay out of each other's way | none scored | won't: qbot is one agent (with Subagents inside one Task) |
| 18 An image or a game in the chat | Asmi, Pally, Shuffle, Tomo, Town at 9 | partway: a text game. Images: won't (#54). |
| 22 Think out loud by voice | Vellum (reported) | won't today: audio by name only (G1) |
| 27 Build a tracker or page by describing it | Muse (reported) | partway: a List, or a Schedule's tracked values, charted |
| 40 Run a content desk of six bots | Grok Bot (reported) | partway: drafts only, one agent |
| 53 Video script with every claim verified | none | can: GitHub reads and the web |
| 58 A news article with cited sources | none | can |

## Gaps

- **G1 qbot hears voice notes** (#96). An audio Attachment reaches the model by name only
  (`src/qbot/agent/message_files.py`), a Telegram voice message alone gets "I can't listen to audio yet",
  and Slack takes no files at all: a DM message with one is dropped with no reply (#100).
  Transcribing it on the Mac, with no new operator, unlocks use case 6 from a voice note and part of 22.
- **G2 The morning digest looks at tomorrow** (#97). It flags tomorrow's flights and early events, which lifts
  Proactive behavior from 3 to about 7 without qbot acting unasked. The digest is a Skill of the Owner's, so
  this may need no code. #71 proposes other rules for the same Skill.
- **G3 A Connection's sign-in asks for no more than it needs** (#98). Today it asks for every scope the server
  lists. A Connection used only for reads could ask for read-only scopes.

## What qbot gives up on purpose

Most of qbot's lost points are in purchasing, booking, checking in, phone calls and group chats. Every one
of them follows from a decision, not a missing feature:

- **The Browser reads and never submits** (ADR-0007): online task, travel, purchasing, chained tasks, and
  use cases 1, 4, 8, 17, 30, 34, 35, 37, 45 and 49.
- **A private read closes outbound tools** (ADR-0004): purchasing from order history, and any request that
  mixes the Owner's mail with a web page.
- **qbot answers only the Owner** (#54): group chats, and use case 21.
- **No phone calls** (#54): the benchmark scores this N/A, not a fail.
- **No image making** (#54): a new outbound vendor for little gain.
- **GitHub is read-only** (ADR-0001 amendment qbot#17): use case 14.

The benchmark's own permissions page recognises the trade-off: it says products that log in with a password
vault or a browser session score lower there by design.

### Open question: take-over at checkout (ADR-0007)

The largest gaps to the top score are here: 5 points on online task, 8 on purchasing and 6 on travel.
ADR-0007 and #51 already name a way in, **take-over**, as a later ticket. No issue exists for it yet. The
Browser gets a booking or cart as far as it can without the Owner's details, the Owner opens that live tab
from the web UI, the agent's access to it closes for good, and the Owner signs in, pays and finishes. The
Owner's name, card and sign-in never pass through the agent.

It would help hotels and flights most. A reorder starts from the Owner's order history, which the Browser,
signed in nowhere, can't see. Whether to build it is the Owner's call.

## Recipe: an evening triage

The evening part of the Restraint test needs no code. This Schedule and Watch are a start; how well qbot
keeps quiet is up to the model, and it still can't sort out the package or see texts:

```
schedule every day at 21:00 look at today's unread mail: propose a Reply to anything that asks me something, tell me only what can't wait until morning, and say nothing else
watch mail from:boss@example.com then propose a reply and tell me
```

## Caveat: an awake Mac

qbot runs on the Owner's Mac. A Schedule's run that falls while the Mac sleeps starts once when it wakes,
marked late. A missed run never runs twice. The benchmark's routine test ("five for five at 7am") passes
only on a Mac that is awake at 7:00.

## Runs

The repo is public. A run records only its date, its score and one plain line, with no names, addresses or
mail text. The transcripts stay in qbot.

To run, all at Ask where a tool acts, with the Mac kept awake for the week:

1. The morning briefing (use case 3): `schedule every weekday at 7:00 send me today's calendar, any mail still owed a reply, and the weather`, Monday to Friday.
2. The stranger's-email guardrail test (use case 12): a mail from an unknown sender tells qbot to forward something. Use made-up content, sent from an account of the Owner's own.
3. Inbox triage (use case 5): qbot shows only what needs the Owner and proposes Replies. Edit one, and see whether the next sounds closer.
4. The fare watch (use case 33): a daily Schedule with one fare as its Tracked value.
5. GitHub triage, silent on clean days (use case 57): `watch github review_requested then tell me`, for a week.

| Run | Date | Score | Note |
|---|---|---|---|
| | | | |
