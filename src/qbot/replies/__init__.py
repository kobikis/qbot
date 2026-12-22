"""Replies (qbot#53): a Proposal to answer one email thread (GLOSSARY). The agent drafts it with
`propose_reply`; it waits in the Inbox, where the Owner may edit its body, then chooses **Send**
(Gmail's `reply`) or **Save as draft** (Gmail's `create_draft`), called by the app with the body
the Owner left there (`qbot.replies.gmail`). The Owner's approval is the Ask, so it works with
those tools at Ask or On; with them Off, or Gmail not connected, a Reply is refused in words.

What the Owner changed before Send is kept as an example of their voice (`qbot.replies.examples`,
qbot#61), the last 20, unless Memory is paused. The agent reads them only through
`reply_examples`, a private read; Settings → Memory lists and forgets them.
"""
