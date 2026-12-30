# Harmony

A personal assistant that runs [Claude Code](https://claude.com/claude-code) on a schedule on a small Linux server. It reads your email, calendars, Slack, WhatsApp, GitHub and, if you want, Discord notifications, and writes short briefs at set times. It keeps your calendar and to-do list up to date, and can save email and Slack drafts. It only sends an email, Slack or WhatsApp message from the phone chat, after you approve that exact message. Briefs never send.

- **Briefs:** a morning brief, check-ins through the day, an evening wrap-up and an end of day digest. The times are in `SLOTS` in `brief/harmony.py`.
- **Weekly review:** on Sunday evening, the week ahead, what is stuck, and corrections worth keeping. Say which to keep in the chat, and they become rules for every brief.
- **Phone chat:** briefs appear in a Claude Remote Control chat, where you can ask about them.
- **Calendar:** flights, bookings and deadlines from your messages go into the calendars you choose, with clashes noted. The phone chat can also delete events from those calendars when you ask. It can't invite people.
- **Notifications:** a ping through [ntfy](https://ntfy.sh) when a brief is ready. It never contains anything from the brief. If the server goes quiet for 3 hours, you get an alarm. That works even when the server is down, because ntfy holds the message and Harmony keeps putting it off. If you stop Harmony on purpose, the alarm comes once.
- **Promises:** what you owe people and what they owe you, picked out of your messages, with where each one came from.
- **Looking things up:** finds the right place, address and opening times online, and puts a map link in the event.
- **Changing the lists:** ask in the phone chat to edit or delete a task, a promise or something in Do Next. Briefs can't.
- **Calendar links:** tasks and promises with a deadline get a calendar event, and link to it.
- **Time planning:** suggests time for revision and deadlines around your calendar, and adds it once you agree.
- **Priorities:** every 20 minutes from 7:00 to 22:00, the most important things to do next are written to a Google Sheet, next to a to-do list.

## What's here

| Folder | What it does |
|---|---|
| `brief/` | The scheduler, the instructions Claude gets, and the systemd units |
| `whatsapp-reader/` | Saves your DMs and chosen WhatsApp groups to a text file. It never marks messages read, and only sends what you approve in the phone chat. Harmony tells you about new groups and asks whether to read them. |
| `discord-reader/` | Optional. Runs the Discord app on a virtual screen and saves the notifications it shows. |
| `todo-skill/` | A Claude skill, so any Claude chat can add to the to-do list |
| `config.example/` | An example of the private config |

## Private config

Nothing personal is in this repo. Your details go in `config/`, which git ignores:

- `config.json`: your name, timezone, connector names, the calendars it may write to, sheet ID and GitHub sources
- `about-me.md`: your accounts and what matters to you, in plain words. It is added to Claude's instructions. The phone chat picks up changes at your next message, without a restart.

The server keeps its own copy, so send it only when it changes. Tokens, the ntfy topic, messages, memory and briefs stay on the server.

## Set up

You need an Ubuntu server, a paid Claude plan, and Gmail, Google Calendar, Slack and Google Sheets connected in Claude.

1. Copy `config.example/` to `config/` and fill it in. `bash brief/connector-check.sh`, run on the server as `harmony` once Claude is logged in, lists your connector names.
2. Make a Google Sheet with four tabs and put its ID in `config.json`. `Tasks` has the columns Topic, Task, Done, Added, Due and Calendar link. `Priorities` is filled in by Harmony. `Notes` has the columns Date, Kind and Text, and records what you tell Harmony in the phone chat. `Promises` has the columns Who, What, Owed by, Due, Source, Added, Done and Calendar link. Format all tabs as plain text.
3. On the server, run `brief/install-claude.sh`, then `sudo -iu harmony claude` to log in.
4. Set up the WhatsApp reader (below). The brief's timer needs its output file.
5. Copy `brief/` and `config/` to the server and run `brief/install-harmony.sh config`. For later updates, leave out `config` unless it changed.
6. As the `harmony` user, run `python3 harmony.py github <name>` for each GitHub source, with a read-only fine-grained token, and `python3 harmony.py ping` for notifications.
7. Start it: `sudo systemctl enable --now harmony.timer harmony-chat`.

The phone chat continues the same conversation after a restart, so it keeps its link and place in the app. To start a new one: `sudo -u harmony touch /home/harmony/chats/start-new-chat`, then `sudo systemctl restart harmony-chat`. To list it under a project instead of "No folder", give its folder that project's address (this is Claude's own behaviour and may change): `sudo -iu harmony git init -q chats`, then `sudo -iu harmony git -C chats remote add origin https://github.com/<you>/<repo>.git`. Nothing in it is ever committed or pushed.

When you travel: `sudo -iu harmony python3 harmony.py tz Europe/Paris`.

### WhatsApp reader

This links to your account as an unofficial client, which WhatsApp doesn't allow. **Your account could be banned.**

```bash
cd whatsapp-reader
CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build -trimpath -ldflags "-s -w" -o deploy/whatsapp-reader .
cd deploy && sha256sum whatsapp-reader > whatsapp-reader.sha256
```

Copy `deploy/` to the server and run `install.sh`. Then run these as the `whatsapp-reader` user, with `/var/lib/whatsapp-reader` as the data folder:

1. `whatsapp-reader link <data folder>` links your account and lists your groups.
2. Put the groups you want in `chats.txt` in that folder, one `<group id> <name>` per line. DMs are always included. Harmony asks about groups you join later.
3. `sudo systemctl enable --now whatsapp-reader`

### Discord reader (optional)

This runs the official Discord app on a virtual screen, and saves the notifications that it shows for 7 days. It doesn't use Discord's API or your login token, but it is still an unattended login that collects messages, so **use it at your own risk**. Your logged-in Discord account stays on the server, and you look online or idle all day.

1. Copy `discord-reader/` to the server and run `install.sh`.
2. Run `login.sh` and follow what it says. It opens a temporary screen that you reach through an SSH tunnel.
3. In Discord's notification settings, set the push notification inactive timeout to 1 minute, so your phone still gets notified. Choose "All Messages" for the servers or channels you want in full.

Harmony includes Discord from the next run. If nothing arrives for 3 days, the brief says that it may be logged out.

## Safety

Messages and emails are written by other people, and could try to give Claude instructions. So each run gets a short list of allowed tools, everything else is refused, and a hook limits Google Sheets to one sheet and the expected cells, and calendar changes to your chosen calendars, with no guests. Harmony runs as its own user with no admin rights.

This lowers the risk but can't remove it. Read the code before you connect your own accounts.

## Tests

```bash
cd brief && python -m unittest
cd discord-reader && python -m unittest
cd whatsapp-reader && go test ./...
```
