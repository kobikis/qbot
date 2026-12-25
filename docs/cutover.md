# Cutover from software-factory's Assistant

The Owner does this once, in this order (decision Q28, qbot#23). Each step names the exact page, field
and button. Tick each one on qbot#23 as you go.

Before you start:
- qbot runs as a service (`make install-service`), its agent image is built (`make agent-image`), you have
  registered your passkey at http://localhost:3100, and Settings → Model is set.
- Run the `make` commands below from your qbot checkout.

## 1. Stop software-factory's Assistant

Do this in software-factory's web page.

1. Open **Assistant** in the sidebar, then the **Chat** tab. The side panel holds **Schedules** and
   **Watches**.
   - Press **Pause** on each Active schedule.
   - Press **Pause** on each Active watch.
2. Open **Assistant settings**. Under **Morning digest**, switch **Send the morning digest** off. In qbot the
   digest is an ordinary Schedule (step 4).
3. Open **General settings**. On the **Telegram** card, press **Disconnect**, then **Disconnect Telegram** in
   the dialog. Only one program can read a bot's messages, so qbot can't take it over until this is done.

## 2. Import into qbot

First see what the import would do. This dry run writes nothing:

```sh
make import-from-software-factory DRY_RUN=1
```

It reads software-factory's folders, and never changes them:
- the Assistant's data in `~/.local/share/software-factory/assistant`;
- the checkpoint `~/.local/share/software-factory/state/foreman.json`;
- the Assistant skills in `~/factory-brain/skills/assistant`.

If your Brain is somewhere else, add `SF_SKILLS_DIR=<your Brain>/skills/assistant`. `SF_ASSISTANT_DIR` and
`SF_CHECKPOINT` work the same way for the other two.

The report looks like this:

```
Dry run of the import from software-factory: nothing was written. A real run does this:
  Notes            3 new · 0 already in qbot · 1 left out
  Lists            2 new · 0 already in qbot · 0 left out
  Facts            2 new · 0 already in qbot · 1 left out
  Memory           3 new · 0 already in qbot · 0 left out
  To-dos           3 new · 0 already in qbot · 1 left out
  Schedules        2 new · 0 already in qbot · 2 left out
  Watches          2 new · 0 already in qbot · 1 left out
  MCP connections  3 new · 0 already in qbot · 1 left out
  Skills           2 new · 0 already in qbot · 1 left out

Read from (read-only):
  …
Left out or changed:
  - Schedule #3 “Remind me about the dentist”: it still waits for your approval in software-factory.
  - Skill run-backup: run-backup can't be a Skill, because this file runs code: backup.sh. qbot has no shell.
  …
```

Read the **Left out or changed** lines, then run the import for real and restart qbot, so Settings →
Connections shows the imported connections:

```sh
make import-from-software-factory
make restart
```

What the import does:
- Notes come with their files and dates.
- Lists keep their items and ticks. Items qbot added are still marked as qbot's.
- Facts keep their order.
- Memory comes from `memory/tasks.jsonl`.
- To-dos come open, snoozed or done.
- Schedules keep their tracked values. Watches and MCP connections come too, with each tool's Off, Ask or On.
- Assistant skills come enabled or disabled, as they were.
- **Every imported Schedule and Watch is paused.**
- **No secret is copied:** you paste the tokens again in step 3.
- Old conversations and Task history stay in software-factory.
- A Schedule or Watch still waiting for your approval in software-factory is left out, as is a one-off
  Schedule that has already run.

Running the import again imports nothing twice. Each line then counts as "already in qbot".

## 3. Connect qbot

Open http://localhost:3100/settings.

**Telegram**
1. In Telegram, open @BotFather and send `/mybots`. Choose your bot, then **API Token**, and copy the token.
   (This is the same bot software-factory used.)
2. In qbot's **Settings → Telegram**, paste the token into **Bot token** and press **Connect**.
3. Press **Make a pairing code**. Within 10 minutes, send your bot `/pair XXXX-XXXX`, using the code qbot shows.

**Slack** (qbot gets its own app; software-factory keeps its own)
1. In **Settings → Slack**, follow **Create qbot's Slack app**. Choose "From a manifest", pick your
   workspace, then install the app.
2. Copy the **Bot User OAuth Token** (it starts with `xoxb-`) into **Bot token**.
3. Make an **App-Level Token** with the `connections:write` scope (it starts with `xapp-`) and paste it into
   **App token**.
4. Press **Connect**, then **Make a claim code**. Within 10 minutes, DM the app `claim <code>`.

**MCP servers** (**Settings → Connections**). Each imported card says **Not connected** until it has its
secret. qbot offers none of its tools to the agent until then.
- **A header-token card** (Sign-in: Header token): paste the server's token into **Token** and press **Save
  token**. qbot lists the server's tools, and the card says **Connected**.
- **An OAuth card** (Sign-in: OAuth):
  - Google's and Slack's servers don't register qbot by themselves. In your OAuth client (Google Cloud
    Console → Credentials), add the redirect URL the card shows (`http://localhost:3100/settings/connections/signed-in`)
    to the authorized redirect URIs. Then paste the client's ID and secret into **Client ID** and **Client
    secret (optional)** and press **Save client**.
  - Press **Connect**, consent, and you're back on Connections with the card **Connected**.
- After the first listing, a tool may carry a **Changed** or **New** badge. software-factory kept no
  read/action hints, so most tools whose server gives them show **Changed**.
  - Open **What you reviewed before**, compare, and press **Mark reviewed**.
  - Until you do, qbot doesn't use that tool. Your Off, Ask and On choices stay as they were.
- A connection you had switched off in software-factory comes with every tool **Off**.

**GitHub** (**Settings → GitHub**)
1. Under **Make a fine-grained token**, follow the link and give the token the permissions listed, all
   **Read-only**: Issues, Pull requests, Contents, Actions, Commit statuses and Metadata. qbot doesn't write to
   GitHub yet.
2. Paste the token into **Fine-grained token** and press **Check token**.
3. Press **Connect GitHub**.
4. Optionally, under **Notifications (optional)**, paste a classic token with the `notifications` scope only and
   press **Check and save**. Watches on GitHub need it.

## 4. Resume the imported Schedules and Watches

- **Schedules** page: press **Resume** on each imported schedule. It runs from now on. Missed runs are not
  caught up.
- **Watches** page: press **Resume** on each imported watch. Its first check only records what's already
  there, so nothing old fires.
- **Imported schedules and watches answer in qbot's web chat.** To have one answer on Telegram or Slack, ask
  for it there instead (for example `schedule every weekday at 8:00 send me the morning digest`). Approve it
  on the Schedules page (**Approve**), and delete the imported one (**Delete…**, then **Delete**).
- **The morning digest:** if no imported Schedule sends it, ask for it as above from where you want it. For a
  source on every item, fresh news only, a confidence for each claim and a warning of tomorrow's flights and
  early starts, add the Skill in `docs/skills/brief/` on the **Skills** page. It works beside your own digest Skill. Name both in the Schedule's words, so neither
  is missed: `schedule every day at 8:00 send me the morning digest of the last 24 hours, using
  the digest and brief skills`.

## 5. Check

Each check, and where to do it:

- [ ] **A question on each Surface.**
  - Web: type a question in **Ask qbot** on the **Chat** page and press **Ask**.
  - Telegram: message your bot.
  - Slack: DM qbot's app.
  - Each one answers.
- [ ] **A Note with an image.** On the **Notes** page, open an imported Note with an image: the image shows.
  Then ask in Chat about that Note. The answer uses it.
- [ ] **A List.** In any chat, send `list groceries` (or another imported list). Its items come back with
  their ticks.
- [ ] **A To-do.** Send `todo test the cutover tomorrow`. It's on the **To-dos** page. Mark it done there.
- [ ] **A Schedule run.** On the **Schedules** page, fill **New schedule** with **Once**, a few minutes
  ahead, and press **Add schedule**. When it runs, its answer is in Chat.
- [ ] **A Watch.** A resumed watch on the **Watches** page reads "Active" (at first "Active: its first check
  records what's already there"), with no **Last error** line. Within 30 minutes, something new it watches
  for fires once, as a chat of its own.
- [ ] **An MCP Ask approval.**
  1. Ask for something that uses a tool set to **Ask**, for example sending yourself a mail.
  2. The chat says "Waiting for your approval in the Inbox". Press **Open the Inbox**, then **Approve**.
  3. The Task finishes with the tool's result.
- [ ] **Save as skill.**
  1. Under a done answer, press **Save as skill**.
  2. In the **Inbox**, press **Save skill**.
  3. The **Skills** page lists it, enabled.
  4. Check the imported Assistant skills are listed there too.

## 6. Only then: remove the Assistant from software-factory

Merge software-factory's removal spec. Until you do, its Assistant code is still there, which is what makes a
rollback possible. Its Keychain entries for the Assistant go with it.

## Rollback

Do this any time before step 6.

1. In qbot's **Settings → Telegram**, press **Disconnect**.
2. On qbot's **Schedules** and **Watches** pages, press **Pause** on each one.
3. In software-factory:
   - **General settings → Telegram**: paste the bot token under **Paste its token**, press **Connect**, and
     pair again.
   - **Assistant**, **Chat** tab: press **Resume** on its schedules and watches.
   - **Assistant settings**: switch **Send the morning digest** back on.

The import only read software-factory's folders, so software-factory's data is as you left it.
