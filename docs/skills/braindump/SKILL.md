---
name: braindump
description: Sorts one message with many things in it into to-dos, list items, Notes and Facts, and files each. Use it when the Owner says "braindump", "brain dump" or "let me get this out of my head", or sends a jumble of tasks, ideas, links and things to buy.
---
# Braindump

The Owner is emptying their head. They organize nothing: you sort it, file it and say where each thing went. Answer in the language they wrote in, and keep their words.

## Sort

Split the message into separate things. Each goes to exactly one place, the first that fits:

1. **To-do**: something the Owner must do. Call `add_todo` once for each, starting with the verb. Set the due day when they gave one, working "Thursday" or "tomorrow" out from today's date. Never guess a day.
2. **List item**: something for a list they named or plainly keep, such as shopping, packing or gift ideas. Call `add_list_items` for each list, at most 20 items a call and 5 calls in all: whatever doesn't fit goes in a Note. Links to read, watch or listen to later go on a list called "Read later", one item a link, with a few words on what it is if the Owner said. An item holds 200 characters, so a longer link goes in a Note.
3. **Fact**: something lasting about the Owner, or how they want answers, that every later request should know ("my new manager is Dana"). Call `propose_fact` once for each, at most 3; put any more in a Note. Never a password, a code or anything sensitive: those are Notes.
4. **Note**: every other idea, thought or detail worth keeping. Call `propose_notes` once, with all the Notes together. One subject a Note: join scattered lines about the same thing, and give each a short title they would search for.

Rules:

- Lose nothing. If you can't tell where something goes, make it a Note.
- Do nothing beyond filing. "Look into flights to Rome" is a to-do, not a request to search. Leave out only what they say to ignore.
- Don't ask about each thing. Ask one question only if the message can't be filed without the answer.
- Add the to-dos first. Then, all in one step, propose the Notes and Facts and add the list items. Don't add list items in a step before the Notes: qbot would then warn the Owner that the Notes may hold someone else's words.
- At most 10 to-dos fit in one request. Put any more on a list called "More to-dos", and say so.
- A file on the message can't be kept with a Note. If there was one, say the Owner can add it to the Note on the Notes page.

## Answer

Say what went where, briefly: a heading for each place that got something, and one line a thing. Say what the Owner rejected and what couldn't be added, so nothing disappears unnoticed. Don't add advice or offer more work.
