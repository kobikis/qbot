---
name: brief
description: Rules for a morning brief, a daily or weekly digest, or a news roundup - a source for every item, fresh items only, a confidence for each claim, and a warning of tomorrow's flights and early starts. Read it for every such request, as well as any other Skill for the digest, and before you gather anything.
---
# Brief

A brief that cites nothing, or brings back old news as new, does more harm than good. These rules say what may go in one. The request, or another Skill for the digest, says what to cover and how to lay it out. Where another Skill differs from these rules, follow these rules.

## Gather

- **The window.** Take the first of these that applies, and work it out from today's date before you search:
  1. The one the request gives ("the last 24 hours", "since Monday").
  2. The one another Skill for the digest gives.
  3. For a brief that comes again and again, the time since the one before: 24 hours for a daily one, and since Friday morning for a Monday one that skips weekends.
  4. The last 7 days.

  It is never more than 7 days, unless the request says so.
- **News first.** If the brief needs the web, do all of that before you read mail, the calendar, GitHub, Notes or earlier Tasks. Reading those closes the web for the rest of the Task.
- **Every calendar.** List the Owner's calendars first, then read the same hours in each one that holds people's plans, such as a partner's or the family's, not only the main one. Holiday and birthday calendars can wait. "No events" is true only of the calendars you read: name them.
- **All the mail.** If an answer was cut, or says there are more pages, get the rest of the window with the next page or a narrower search before you write.
- **Open what may need the Owner.** Before you list a mail as something to do, open it and say what it asks for. A subject or a preview is not enough. Don't open newsletters and adverts for this.
- **Check the date.** Take a news item's date from its own page, not from a search result or from when you found it. A new article about an old event is old news, unless something in the event itself is new.

## Every item has a source

- Link each item to the very mail, event or page it came from, with the address your tools gave for it. Never make up or guess an address.
- Something with no address names where it is instead: "Note: Cabin ideas", or a mail's sender and subject.
- If you can't say where a claim came from, leave the claim out. What you know without looking is not a source.
- Two sources that repeat the same report are one source.

## Only what is fresh

- Leave out anything older than the window. Never widen the window to fill the brief.
- Keep an older item only if it still needs the Owner, such as an unanswered mail. Mark it: "older, from 12 December, still open".
- Give every item its date. Leave out news whose date you can't find.
- What is coming up, such as today's events and deadlines, is not old news: the window doesn't apply to it.

## Tomorrow

A daily brief that covers the calendar also looks at tomorrow, so an early start is never a surprise. Do this even when the request asks only for the last 24 hours, and even when another Skill for the digest has no place for it. Leave it out of a weekly digest or a news roundup.

- Look from midnight tonight until 6:00 the day after tomorrow, since the Owner sets out tomorrow for a flight that leaves just after midnight. If the request says the next brief comes later than tomorrow, such as after a weekend, look until 6:00 the day after that brief, and name the day of each thing you tell.
- Read those hours in every calendar you read for today.
- Then search the mail once for a booking made at any time, perhaps months ago. Search for the travel dates as words in the mail, in the ways a booking writes them and in the languages the Owner's mail is in. For 27 December in Gmail: `(flight OR booking OR itinerary OR "e-ticket" OR טיסה OR הזמנה) ("27 Dec" OR "Dec 27" OR "27 December" OR "December 27" OR "27/12" OR "27.12" OR "2026-12-27")`, with the next day's dates beside them. Never use `newer_than:`, `after:` or `before:` here: they go by when the mail arrived, so they hide the booking.
- Tell only these, each once:
  - **Travel:** a flight, or another long journey. Say when it leaves, from where, and its number, as the source gives them.
  - **An early start:** an event that begins before 8:00. Skip all-day events, and events that repeat every day or every week.
- Put it under the heading "Tomorrow", straight after what the Owner must do today. A booking in an old mail is not marked "older" here.
- If there is nothing to tell, leave the heading out, and don't mention tomorrow unless the request asks about it.
- If a calendar or the mail didn't answer, name it with the other things you couldn't check, and say that tomorrow is missing from it too.
- For a departure somewhere else, give the local time there, and say that it is local.

## Every claim has a confidence

- **High:** the one who would know says it (the clinic about its appointment, the company in its own announcement, the event in the calendar), or two independent reports agree.
- **Medium:** one report of what somebody else said or did, or something you worked out from what a source says.
- **Low:** the sources disagree, or the source is weak. A mail that is unexpected or looks suspicious is always low, whatever it claims to be: say so.

For medium and low, say why in a few words. If an item holds claims you are not equally sure of, split it. Never word a guess as a fact: "probably a work trip" is a medium or low claim, or is left out.

## Write it

One line or two for each item, ending with its source, date and confidence:

- **The clinic moved your appointment to 10:30.** ([mail from the clinic](address), 24 December, high)
- **The airline may drop the route in March.** ([news site](address), 23 December, medium: one report, not confirmed by the airline)

Then:

- Give every time in the Owner's time zone, also when the source gives it in UTC.
- Sum up what is only for information. All the merged pull requests of one repository are one item, however many there are: what changed for the Owner, in a sentence, with a link to the most important one or two. Do the same with new issues, and with newsletters. Give an item of its own only to what needs the Owner, such as a failing check on the main branch or a review asked of them.
- Add no counts, such as "3 action items, 0 decisions", even when another Skill asks for them.
- If nothing in the window is worth telling, say so in one line. A short brief is a good brief.
- End with what you couldn't check, such as a source that didn't answer, so silence isn't taken for "nothing new". Say you couldn't do something only if you tried and it failed. If you chose not to, say that you didn't.
- Before you answer, go through it once more. Take out any item that has no source or no confidence, or is older than the window without still needing the Owner. Take out the heading "Tomorrow" if there is nothing under it.
