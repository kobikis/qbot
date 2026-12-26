# Claude by routing and a monthly limit, never a subscription token

The Owner pays for Claude through an Anthropic API key. To keep that bill small (qbot#37, decided 2026-12-19), qbot runs most work on a cheap **routine model** and only harder requests on a stronger one, and it stops spending at a **monthly limit** on top of each Task's budget.

**Routing.** A Task's model is chosen once, when its first run starts; its later runs reuse it.
- Schedules and Watches run on the routine model (Haiku 5.5 by default).
- A request from the Owner runs on the Claude model they named, if they named one: a message starting `haiku:`, `sonnet:` or `opus:` (the prefix is taken off what the agent sees), or the Chat page's picker, which each Conversation remembers. Otherwise the app asks the routine model one short question about the message alone: routine, or harder (multi-step planning, long writing, careful analysis)? "Harder" runs on the model for harder requests (Sonnet 5.6 by default); anything else on the routine model. If the question fails, the request runs on the model for harder requests: a wrong guess costs money, not a bad answer.
- With the same model set for both, the question isn't asked: either answer would name that model.
- An everyday request of the Owner's (routine, or unasked) runs at **medium effort**, so it is answered sooner. A harder request, one that names its model, and a Schedule's or a Watch's Task run at full effort: high on Sonnet, whose own default dropped from high (5.5) to medium (5.6), and the model's own default on the others. So with one model for both, a request that needs more thought gets it by naming the model (`sonnet: …`).
- The question is asked by the app, with its own Anthropic client and the Owner's key, like Settings → Model's key check. It never goes through the agent (ADR-0001), and only the Owner's words go in it. What it costs is added to that Task's cost.
- A request routed to the model for harder requests hands its **Subagents** the routine model (amendment below).
- On Ollama, nothing is routed, and a Claude model named for a request is refused.

**The monthly limit** ($10 by default, $1 to $500) counts every Task's estimated cost, the routing question included, for the Tasks started since the 1st in the Owner's time zone. Once that reaches the limit, a new Task on Claude ends at once, before any model call, saying so and when the month turns. A running Task's budget at the gateway is the smaller of its own budget and what the month has left, and a Task stopped by the month's limit says so. Ollama costs nothing, so it neither counts nor stops. The cost is the gateway's estimate from Anthropic's list prices, so the limit is a guard, not the bill: Tasks running side by side each see what the others had spent when they started, and can together go a little past it.

**Why not a Claude subscription.** A Claude Pro or Max subscription would have cost a flat fee, but qbot refuses its tokens (`sk-ant-oat…`) and only takes an API key. Anthropic accepts subscription tokens only from Claude Code, and its docs bar third-party products from offering claude.ai login or using those credentials. qbot is such a product: its own app and gateway would carry the token. So Settings → Model refuses one in words, and never stores or repeats it.

**Amendment (qbot#69, 2026-12-25): Subagents run on the routine model.** A Subagent does the bulk reading (mail threads, web pages, search results) and hands back a short report, so on a harder request the stronger model reasons and the routine one reads.
- It applies to a request the routing sent to the model for harder requests, also when the routing question failed. The Subagent runs at full effort, as a Schedule's Task does.
- When the Owner **named the model** (`opus: …`, or the picker), the Subagents run on that model too: the Owner asked for it, for the whole request.
- A Task on the routine model, and one on Ollama, is on one model as before.
- Both models are fixed when the Task's first run starts, and its later runs reuse them.
- The gateway forwards a Task's calls for these two models and refuses any other. It can't tell the agent's calls from its Subagent's, and needn't: each call is priced at the model it ran on, and both count against the Task's one budget and the monthly limit.
- The line under the answer names the model that answered, not the Subagents'.
- The cost: a weaker model now reads the mail and pages, so it may miss more, and may be easier to mislead by what they say. What qbot may do with what it read is held by the gateway (ADR-0001, ADR-0004) and the Owner's approvals (ADR-0003), whichever model reads. A request that needs the stronger model for its reading gets it by naming the model.
- A Subagent is a thread of its own, so no thinking crosses between the two models (qbot#47).

**Not done:** a button to answer again with the stronger model; it may follow.

**Amendment (2026-12-26): a Schedule may have a model of its own.** The morning digest needs a model that follows long rules, and the other Schedules don't: one routine model for all made the Owner choose between a weak digest and paying the stronger model's price for everything.
- The Owner picks it on the Schedules page: one of Claude's models, or the routine model, which stays the default. Neither qbot nor words in chat can set it.
- It counts as naming the model: the run and its Subagents are on it, at full effort, and the routing question isn't asked.
- A change takes effect on the next run. On Ollama the pick waits: runs use the local model, rather than fail as a request naming a Claude model does, since nobody is there to ask again.
- The Task budget and the monthly limit hold it like any other Task.
