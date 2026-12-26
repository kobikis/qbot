# What the Owner is owed on a Surface: one record, one rule for sending again

Slack and Telegram each worked out what to send (answers, Proposals, Skill offers, decisions made elsewhere, a Schedule's runs) and each had its own rule for a message that didn't get through. Slack logged it and never tried again. Telegram sent an answer again but dropped a Proposal, and forgot a Schedule's run after an hour. Decided 2026-12-26 (qbot#152): `qbot.surfaces.delivery` works out what is due for every Surface, and there is one rule.

- **The Surface can't be reached** (the network, a timeout, too many messages, its own error, a token it doesn't take now): the message is sent again a minute later, and so on until it gets through, also after a restart. There is no age limit.
- **The Surface refuses the message:** the Owner is told there that it is in qbot's own chat or Inbox. It isn't sent again.
- **One record.** `surface_tasks` and `surface_messages` hold where each Task answers and what was sent, for both Surfaces. A Surface only sends what it is handed and says which of the two happened. Its progress messages stay its own.
- **Which Proposals.** Telegram is one private chat with the Owner, so it shows every waiting Proposal, wherever it was asked. Slack shows only those of Tasks that answer there, since others may read a channel.

**Considered options.**
- *Never send twice:* rejected. A message that timed out may have arrived, so sending again can show it twice. A rare duplicate costs the Owner less than an answer or a Proposal that never comes. Deciding a Proposal twice does nothing the second time.
- *Give up after a while:* rejected. A Mac that was offline overnight would lose the morning digest.

**Consequences.** Telegram's earlier rows were copied (migration `0029`); a run that had already ended by then and that Telegram never sent counts as sent, so the upgrade sends no old ones. The old tables, `telegram_tasks` and `telegram_posts`, are gone (migration `0031`, qbot#154).
