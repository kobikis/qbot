"""Facts (qbot#11): short facts or standing instructions the Owner writes, in their order, given
to every Task last in its system prompt (`qbot.facts.prompt`). They are the Owner's own words, so
reading them isn't a private read (ADR-0004). The agent may only propose one, or a change to one
(`propose_fact`)."""
