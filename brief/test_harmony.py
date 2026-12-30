import http.client
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from datetime import datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

os.environ["HARMONY_CONFIG"] = str(Path(__file__).resolve().parent.parent / "config.example/config.json")
import harmony  # noqa: E402

MPM, LON = ZoneInfo("Africa/Maputo"), ZoneInfo("Europe/London")
MONDAY = datetime(2026, 12, 28, 16, 30, tzinfo=MPM)
HEAD = "WhatsApp messages, last 7 days. All times UTC.\nUpdated: {}\nStatus: {}\nThese messages...\n"


def export(body, updated="2026-12-28 14:28", status="connected"):
    return HEAD.format(updated, status) + body


def claude(reply, servers=tuple(harmony.CONNECTORS), error=False):
    events = [{"type": "system", "subtype": "init", "mcp_servers": [{"name": s, "status": "connected"} for s in servers]},
              {"type": "result", "result": reply, "is_error": error}]
    return subprocess.CompletedProcess([], 0, "\n".join(map(json.dumps, events)), "")


class HarmonyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        patch = mock.patch.object(harmony, "HOME", self.home)
        patch.start()
        self.addCleanup(patch.stop)
        harmony.write("instructions.md", "RULES")
        harmony.write("whatsapp.txt", export("\n## Team 26/27\n2026-12-28 09:00 Al: motor ordered\n\n## DM: Sam\n2026-12-28 10:00 Sam: free later?\n"))

    def go(self, kind, result, now=MONDAY):
        with mock.patch.object(harmony.subprocess, "run", side_effect=[result]) as called:
            return harmony.run(kind, now, now), called

    def test_schedule_follows_local_time(self):
        for hhmm, kind in {(7, 30): "morning", (10, 34): "check-in", (16, 30): "check-in", (18, 30): "wrap-up",
                           (20, 30): "digest", (7, 35): None, (10, 29): None, (12, 30): None}.items():
            for tz in (MPM, LON, ZoneInfo("Asia/Kathmandu")):
                self.assertEqual(harmony.due(datetime(2026, 12, 28, *hhmm, tzinfo=tz)), kind)
        self.assertIsNone(harmony.due(datetime(2026, 12, 27, 7, 30, tzinfo=LON)))  # Sunday
        self.assertEqual(harmony.due(datetime(2026, 12, 27, 20, 30, tzinfo=LON)), "digest")
        self.assertEqual(harmony.due(datetime(2027, 1, 3, 18, 30, tzinfo=LON)), "review")  # Sundays only, in place of the wrap-up
        self.assertEqual(harmony.due(datetime(2027, 1, 2, 18, 30, tzinfo=LON)), "wrap-up")
        self.assertEqual(harmony.next_run(datetime(2027, 1, 2, 20, 30, tzinfo=LON)), "review at Sunday 18:30")
        self.assertLessEqual({kind for _, kind, _ in harmony.SLOTS}, set(harmony.TASKS))
        self.assertEqual(harmony.next_run(MONDAY), "wrap-up at Monday 18:30")
        self.assertEqual(harmony.next_run(datetime(2027, 1, 1, 20, 30, tzinfo=LON)), "wrap-up at Saturday 18:30")

    def test_run_saves_and_only_shows_new_messages_next_time(self):
        brief, called = self.go("check-in", claude("<brief>\nMeeting at 18:00\n</brief>\n<memory>\nMeeting is Mondays\n</memory>"))
        self.assertEqual(brief, "Meeting at 18:00")
        prompt = called.call_args.kwargs["input"]
        self.assertIn("Mon 2026-12-28 11:00 Al: motor ordered", prompt)  # shown in local time
        self.assertIn("01-Team-26-27.txt: Team 26/27 (1 messages)", prompt)
        self.assertIn("motor ordered", (self.home / "chats/01-Team-26-27.txt").read_text(encoding="utf-8"))
        self.assertEqual(harmony.read("memory.md"), "Meeting is Mondays\n")
        # A message that arrives late, with an old time, still counts as new.
        harmony.write("whatsapp.txt", export("\n## Team 26/27\n2026-12-27 08:00 Bo: late one\n2026-12-28 09:00 Al: motor ordered\n"))
        prompt = harmony.build_prompt("check-in", MONDAY, "x", MONDAY)[0]
        self.assertIn("late one", prompt)
        self.assertNotIn("motor ordered", prompt)
        self.assertIn("Meeting is Mondays", prompt)

    def test_details_come_from_the_config(self):
        harmony.write("about-me.md", "Likes trains.\n")
        for file in ("instructions.md", "chat-instructions.md", "priorities.md"):
            harmony.write(file, (Path(harmony.__file__).parent / file).read_text(encoding="utf-8"))
            text = harmony.template(file)
            for part in ("Alex", "Likes trains."):
                self.assertIn(part, text)
            self.assertNotRegex(text, r"\{(name|sheet|about|calendars)\}")
        self.assertIn("YOUR_SPREADSHEET_ID", harmony.template("instructions.md"))
        self.assertEqual(harmony.repo_list(harmony.GITHUB["work"]), "orgs/example-org/repos?sort=pushed&per_page=100")
        self.assertEqual(harmony.repo_list(harmony.GITHUB["personal"]), "user/repos?affiliation=owner&sort=pushed&per_page=100")

    def test_chat_files_refresh_between_briefs(self):
        with mock.patch.object(harmony, "due", return_value=None), mock.patch.object(harmony, "priorities_due", return_value=False):
            harmony.main([])
        self.assertIn("01-Team-26-27.txt: Team 26/27 (1 messages)", harmony.read("chats/whatsapp-index.md"))
        self.assertEqual(harmony.read("whatsapp-seen.txt"), "")  # still new for the next brief
        harmony.write("whatsapp.txt", "")
        with mock.patch.object(harmony, "due", return_value=None), mock.patch.object(harmony, "priorities_due", return_value=False):
            harmony.main([])
        self.assertIn("Updated: never\nProblem: WhatsApp reader: missing", harmony.read("chats/whatsapp-index.md"))

    def test_starts_early_and_pings_on_time(self):
        def go(start, finish):
            """Run the timer at `start`, with the brief ready at `finish`. Returns what happened, in order."""
            events = []
            with mock.patch.object(harmony, "datetime", wraps=datetime) as clock, \
                    mock.patch.object(harmony, "run", side_effect=lambda *a: events.append(a) or "x"), \
                    mock.patch.object(harmony, "deliver", side_effect=lambda b: events.append("chat") or True), \
                    mock.patch.object(harmony, "ping", side_effect=lambda *a: events.append("ping") or True), \
                    mock.patch.object(harmony.time, "sleep", side_effect=events.append):
                clock.now.side_effect = [start, finish]
                harmony.main([])
            return events
        harmony.write("timezone.txt", "Africa/Maputo")
        start = MONDAY.replace(minute=25, second=1)
        self.assertEqual(go(start, MONDAY.replace(minute=27)), [("check-in", start, MONDAY), "chat", 180, "ping"])
        self.assertEqual(go(start, MONDAY.replace(minute=33))[2], 0)  # late: send at once
        self.assertEqual(go(MONDAY, None), [])  # the tick at the scheduled time doesn't start a second one
        prompt = harmony.build_prompt("check-in", start, "x", MONDAY)[0]
        self.assertIn("gets this at 16:30", prompt)
        self.assertIn("Next run: wrap-up at Monday 18:30", prompt)

    def test_quiet_only_when_allowed_and_healthy(self):
        nothing = claude("<brief>NOTHING</brief><memory>m</memory>")
        self.assertIsNone(self.go("check-in", nothing)[0])
        self.assertFalse((self.home / "briefs").exists())
        self.assertEqual(self.go("digest", nothing)[0], "Nothing needs you.")
        no_calendar = claude("<brief>NOTHING</brief><memory>m</memory>", servers=["claude.ai Gmail"])
        self.assertIn("Heads up: work Gmail didn't load; Google Calendar didn't load; Slack didn't load; Google Sheets didn't load.", self.go("check-in", no_calendar)[0])
        for bad in (export("", status="STOPPED, needs attention: logged out"), export("", updated="2026-12-28 09:00"), ""):
            harmony.write("whatsapp.txt", bad)
            self.assertIn("Heads up: WhatsApp", self.go("check-in", nothing)[0])

    def test_failure_is_reported_and_nothing_is_lost(self):
        harmony.write("memory.md", "keep me\n")
        for bad in (claude("limit reached", error=True), claude("no tags"), subprocess.CompletedProcess([], 1, "", "not logged in"),
                    subprocess.TimeoutExpired("claude", 600)):
            self.assertIn("check-in run failed", self.go("check-in", bad)[0])
        self.assertEqual(harmony.read("memory.md"), "keep me\n")
        self.assertEqual(harmony.read("whatsapp-seen.txt") + harmony.read("last-run.txt"), "")

    def test_busy_chat_is_shortened(self):
        lines = "".join(f"2026-12-28 09:{i:02} Al: message {i}\n" for i in range(50))
        harmony.write("whatsapp.txt", export("\n## Flat\n" + lines))
        prompt = harmony.build_prompt("check-in", MONDAY, "", MONDAY)[0]
        self.assertIn("(10 earlier new messages are in 01-Flat.txt)", prompt)
        self.assertNotIn("message 9\n", prompt)
        self.assertIn("message 49", prompt)

    def test_only_safe_tools_are_allowed(self):
        self.assertEqual({t.split("__")[-1] for t in harmony.ALLOWED},
                         {"search_threads", "get_thread", "create_draft", "list_calendars", "list_events", "create_event", "update_event", "slack_list_user_channels",
                          "slack_read_channel", "slack_read_thread", "slack_search_public_and_private", "slack_read_user_profile", "slack_send_message_draft"})
        self.assertFalse(set(harmony.ALLOWED) & set(harmony.DENIED))
        _, called = self.go("digest", claude("<brief>x</brief><memory>m</memory>"))
        args = called.call_args.args[0]
        self.assertEqual(args[args.index("--tools") + 1], "Read,WebSearch")
        denied = args[args.index("--disallowedTools") + 1].split(",")
        for gmail in ("mcp__claude_ai_Gmail__", "mcp__claude_ai_Gmail_1a2b3c4d__"):
            for tool in ("send_message", "reply", "forward", "trash_message", "trash_thread"):
                self.assertIn(gmail + tool, denied)

    def fake_github(self, pushes, compare=None):
        repo = {"full_name": "Team/DCDC", "default_branch": "main", "pushed_at": "2026-12-28T13:00:00Z", "private": False}
        old = repo | {"full_name": "Team/Old", "pushed_at": "2026-01-01T00:00:00Z"}
        diff = {"html_url": "LINK", "total_commits": 1, "commits": [{"commit": {"author": {"name": "Al"}, "message": "Fix\nfuse"}}],
                "files": [{"status": "modified", "filename": "a.kicad_pcb", "additions": 2, "deletions": 1}]}
        def get(path, token):
            self.assertNotIn("Old", path)
            if path.startswith("orgs/"):
                return [repo, old]
            if path.startswith("user/"):
                return [repo | {"full_name": "alex-example/Wiki"}]
            if "/activity" in path:
                return pushes
            self.compared = path
            if isinstance(compare, Exception):
                raise compare
            return diff
        harmony.write("github-token.txt", "TOKEN")
        patch = mock.patch.object(harmony, "github_get", side_effect=get)
        patch.start()
        self.addCleanup(patch.stop)

    def push(self, at, who="al", before="b" * 40, after="c" * 40):
        return {"ref": "refs/heads/dev", "timestamp": at, "activity_type": "push", "actor": {"login": who}, "before": before, "after": after}

    def test_github_reports_new_pushes_by_others_once(self):
        self.fake_github([self.push("2026-12-28T13:00:00Z"), self.push("2026-12-24T13:00:00Z", "bo"), self.push("2026-12-28T13:00:00Z", "alex-example")])
        new, problem = harmony.github(MONDAY)
        self.assertIsNone(problem)
        self.assertIn("Team/DCDC, branch dev: push by al, Mon 2026-12-28 15:00", new)
        self.assertIn("LINK\n- commit by Al: Fix fuse\n- modified a.kicad_pcb (+2 -1)", new)
        self.assertNotIn("by bo", new)
        week = harmony.read("chats/github.md")
        self.assertIn("by bo", week)
        self.assertNotIn("alex-example", week)
        self.assertNotIn("TOKEN", week + new)
        self.go("check-in", claude("<brief>x</brief><memory>m</memory>"))
        self.assertEqual(harmony.github(MONDAY)[0], "None.")

    def test_github_branches_and_failures(self):
        self.fake_github([self.push("2026-12-28T13:00:00Z", before="0" * 40)])
        harmony.github(MONDAY)
        self.assertIn("compare/main...ccc", self.compared)
        self.fake_github([self.push("2026-12-28T13:00:00Z", after="0" * 40)])
        self.assertNotIn("LINK", harmony.github(MONDAY)[0])
        self.fake_github([self.push("2026-12-28T13:00:00Z")], urllib.error.HTTPError("", 404, "gone", {}, None))
        self.assertIn("no longer available", harmony.github(MONDAY)[0])
        self.fake_github([self.push("2026-12-28T13:00:00Z")], urllib.error.HTTPError("", 401, "expired", {}, None))
        brief, _ = self.go("check-in", claude("<brief>NOTHING</brief><memory>m</memory>"))
        self.assertIn("GitHub (work) couldn't be read (HTTP Error 401", brief)
        self.assertEqual(harmony.read("github-seen.txt"), "")  # so the next run covers these pushes

    def test_personal_repos_include_own_pushes(self):
        self.fake_github([self.push("2026-12-28T13:00:00Z", "alex-example")])
        self.assertEqual(harmony.github(MONDAY)[0], "None.")
        harmony.write("github-token-personal.txt", "TOKEN2")
        new, _ = harmony.github(MONDAY)
        self.assertIn("alex-example/Wiki, branch dev: push by alex-example", new)
        self.assertNotIn("Team/", new)

    def test_token_is_checked_before_saving(self):
        self.fake_github([self.push("2026-12-28T13:00:00Z")])
        (self.home / "github-token.txt").unlink()
        with mock.patch.object(harmony.getpass, "getpass", return_value="NEW"):
            with self.assertRaises(SystemExit):  # sees public repos only
                harmony.main(["github", "work"])
            self.assertEqual(harmony.read("github-token.txt"), "")
            private = {"full_name": "Team/X", "private": True}
            with mock.patch.object(harmony, "github_get", side_effect=[[private], [self.push("x")], {}]):
                harmony.main(["github", "work"])
        self.assertEqual(harmony.read("github-token.txt"), "NEW\n")

    def test_github_retries_a_cut_off_reply(self):
        cut = http.client.IncompleteRead(b"")
        with mock.patch.object(harmony.time, "sleep"), mock.patch.object(harmony.urllib.request, "urlopen") as opened:
            opened.side_effect = [cut, io.BytesIO(b"[1]")]
            self.assertEqual(harmony.github_get("x", "t"), [1])
            harmony.write("github-token.txt", "TOKEN")
            opened.side_effect = [cut] * 3
            self.assertIn("GitHub (work) couldn't be read", harmony.github(MONDAY)[1])

    def test_chat_refuses_all_but_its_list_and_asks_before_sending(self):
        (self.home / "chats").mkdir()
        with mock.patch.object(harmony.os, "chdir"), mock.patch.object(harmony.os, "execvpe") as started:
            harmony.chat()
        args = started.call_args.args[1]
        self.assertEqual(args[args.index("--permission-mode") + 1], "default")
        denied = args[args.index("--disallowedTools") + 1].split(",")
        self.assertEqual(set(harmony.DENIED) - set(denied), {*harmony.SENDS, harmony.DELETE} - {"mcp__whatsapp__send_message"})
        self.assertEqual(json.loads(args[args.index("--mcp-config") + 1])["mcpServers"]["whatsapp"]["args"][1:], ["whatsapp"])
        self.assertFalse(set(args[args.index("--allowedTools") + 1].split(",")) & set(harmony.SENDS))
        self.assertIn(harmony.SHEETS + "update_spreadsheet", denied)
        self.assertIn("guard chat || exit 2", args[args.index("--settings") + 1])
        self.assertEqual(json.loads(args[args.index("--settings") + 1])["hooks"]["PreToolUse"][0]["matcher"], ".*")
        briefs = harmony.limits("get_values", "append_values")
        self.assertNotIn("whatsapp", str(briefs))  # briefs don't even have these tools
        self.assertLessEqual(set(harmony.SENDS) - {"mcp__whatsapp__send_message"}, set(briefs[briefs.index("--disallowedTools") + 1].split(",")))

    def test_restarted_chat_goes_on_unless_its_link_is_gone(self):
        def options():
            with mock.patch.object(harmony.os, "chdir"), mock.patch.object(harmony.os, "execvpe") as started:
                harmony.chat()
            return started.call_args.args[1]
        harmony.write("chats/new-instructions.md", "x")
        self.assertNotIn("--continue", options())
        self.assertEqual(harmony.read("chats/new-instructions.md"), "")
        harmony.write(".claude/projects/" + harmony.re.sub(r"[^A-Za-z0-9]", "-", str(self.home / "chats")) + "/a.jsonl", "{}")
        harmony.write("chats/new-instructions.md", "x")
        self.assertIn("--continue", options())
        self.assertEqual(harmony.read("chats/new-instructions.md"), "x")  # the old conversation has read it, so it must stay current
        screens, box = ["Previous session is unavailable\n───\n❯ ", ""], "───\n❯ "
        def tmux(args, **_):
            out = (screens.pop(0) if screens else box + harmony.LINE * ("typed" in done)) if "capture-pane" in args else ""
            done.extend(["killed"] * ("kill-session" in args) + ["typed"] * ("-l" in args))
            return mock.Mock(stdout=out, returncode=0)
        done = []
        with mock.patch.object(harmony.subprocess, "run", side_effect=tmux), mock.patch.object(harmony.time, "sleep"):
            self.assertTrue(harmony.deliver("Brief"))
        self.assertEqual(done, ["killed", "typed"])
        self.assertNotIn("--continue", options())
        self.assertIn("--continue", options())  # only once

    def decide(self, tool, args):
        """What the chat's check says about a call: "ask: <question>", "no: <reason>" or "yes"."""
        call, out, err = io.StringIO(json.dumps({"tool_name": tool, "tool_input": args})), io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stdin", call), mock.patch.object(sys, "stdout", out), mock.patch.object(sys, "stderr", err):
            try:
                harmony.main(["guard", "chat"])
            except SystemExit as stop:
                self.assertEqual(stop.code, 2)
                return "no: " + err.getvalue().strip()
        if not out.getvalue():
            return "yes"
        answer = json.loads(out.getvalue())["hookSpecificOutput"]
        return f"{answer['permissionDecision']}: {answer['permissionDecisionReason']}"

    def test_sending_asks_and_names_the_recipient(self):
        gmail, work, slack, _ = harmony.SENDS
        mail = {"to": ["al@example.com"], "subject": "Hi", "body": "Text"}
        self.assertEqual(self.decide(gmail, mail), "ask: Send this email from personal Gmail to al@example.com?")
        self.assertEqual(self.decide(work, mail | {"cc": ["bo@example.com"], "replyThreadId": "t"}),
                         "ask: Send this email from work Gmail to al@example.com, copying bo@example.com?")
        for bad in ({"draftId": "d"}, mail | {"bcc": ["x@example.com"]}, mail | {"attachments": []}, mail | {"htmlBody": "x"},
                    mail | {"to": []}, mail | {"to": "al@example.com"}, mail | {"to": [1]}, mail | {"body": " "}, {}):
            self.assertTrue(self.decide(gmail, bad).startswith("no: "), bad)
        message = {"channel_id": "D1", "message": "Hello"}
        self.assertIn("List the channel first", self.decide(slack, message))
        listed = {"result": "## My Channels\n\n### #general\n- **ID:** C1\n- **Type:** Public Channel\n\n### DM with Al Example\n- **ID:** D1\n- **User ID:** U1\n"}
        for reply in (listed, [{"type": "text", "text": json.dumps(listed)}]):
            harmony.write("slack-names.json", "{}")
            harmony.slack_names({"tool_response": reply})
            self.assertEqual(json.loads(harmony.read("slack-names.json")), {"C1": "#general", "D1": "DM with Al Example"})
        self.assertEqual(self.decide(slack, message), "ask: Send this on Slack to DM with Al Example?")
        self.assertEqual(self.decide(slack, message | {"channel_id": "C1", "thread_ts": "1.2"}), "ask: Send this on Slack to #general, in a thread?")
        for bad in (message | {"channel_id": "U1"}, message | {"message": ""}, message | {"draft_id": "d"}):
            self.assertTrue(self.decide(slack, bad).startswith("no: "), bad)

    def test_whatsapp_asks_and_passes_on_what_was_approved(self):
        asked = []
        def reader(**request):
            asked.append(request)
            if request.get("id") == "stranger":
                raise ValueError("not one of the chats")
            return {"chats": [{"id": "447@s.whatsapp.net", "name": "Al (+447)"}], "sent": "text" in request}
        with mock.patch.object(harmony, "whatsapp", side_effect=reader):
            send, args = "mcp__whatsapp__send_message", {"chat_id": "447@s.whatsapp.net", "message": "Hi"}
            self.assertEqual(self.decide(send, args), "ask: Send this on WhatsApp to Al (+447)?")
            self.assertEqual(asked, [{"id": "447@s.whatsapp.net"}])  # asking never carries the text, so it can't send
            for bad in (args | {"chat_id": "stranger"}, args | {"chat_id": ""}, args | {"message": " "}, args | {"x": 1}, {}):
                self.assertTrue(self.decide(send, bad).startswith("no: "), bad)
            self.assertEqual(self.decide("mcp__whatsapp__find_chat", {"name": "al"}), "yes")
            calls = [{"method": "initialize", "params": {"protocolVersion": "1"}}, {"method": "tools/list"},
                     {"method": "tools/call", "params": {"name": "find_chat", "arguments": {"name": "al"}}},
                     {"method": "tools/call", "params": {"name": "send_message", "arguments": args}},
                     {"method": "tools/call", "params": {"name": "send_message", "arguments": args | {"chat_id": "stranger"}}}]
            lines = [json.dumps(c | {"id": i}) for i, c in enumerate(calls)] + ['{"method": "notifications/initialized"}']
            with mock.patch.object(sys, "stdout", io.StringIO()) as out:
                harmony.whatsapp_tools(lines)
        replies = [json.loads(line)["result"] for line in out.getvalue().splitlines()]
        self.assertEqual(len(replies), 5)
        self.assertEqual({t["name"] for t in replies[1]["tools"]}, {"find_chat", "send_message"})
        self.assertEqual(replies[2]["content"][0]["text"], "447@s.whatsapp.net: Al (+447)")
        self.assertEqual(replies[3]["content"][0]["text"], "Sent to Al (+447)")
        self.assertTrue(replies[4]["isError"])
        self.assertEqual(asked[-2], {"id": "447@s.whatsapp.net", "text": "Hi"})

    def test_chat_never_asks_about_anything_else(self):
        chats = self.home / "chats"
        gmail = harmony.GMAILS[0]
        for tool, args in (("Read", {"file_path": str(chats / "latest-brief.md")}), ("ToolSearch", {}), ("WebSearch", {"query": "x"}), (gmail + "search_threads", {}),
                           (harmony.SLACK + "send_message_draft", {}), (harmony.CALENDAR + "list_events", {})):
            self.assertEqual(self.decide(tool, args), "yes", tool)
        for tool, args in (("Read", {"file_path": str(self.home / "memory.md")}), ("Read", {"file_path": str(chats / "../memory.md")}), ("Bash", {}),
                           (gmail + "reply", {}), (gmail + "forward", {}), (harmony.SLACK + "schedule_message", {}), ("mcp__other__thing", {}),
                           (harmony.SHEETS + "update_spreadsheet", {}), (harmony.DELETE, {}),
                           (harmony.CALENDAR + "create_event", {"calendarId": "someone else"})):
            self.assertTrue(self.decide(tool, args).startswith("no: "), tool)

    def test_running_chat_is_told_about_new_instructions(self):
        harmony.write("chat-instructions.md", "Rules. {about}")
        harmony.write("about-me.md", "Likes trains.")
        with mock.patch.object(harmony.os, "chdir"), mock.patch.object(harmony.os, "execvpe") as started:
            harmony.chat()
        args = started.call_args.args[1]
        command = json.loads(args[args.index("--settings") + 1])["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
        self.assertTrue(command.endswith(" || true"))
        start = command.split()[3]
        self.assertIsNone(harmony.news(start))
        harmony.write("about-me.md", "Likes boats.")
        told = harmony.news(start)
        self.assertIn("read new-instructions.md", told)
        self.assertEqual(harmony.read("chats/new-instructions.md"), "Rules. Likes boats.")
        self.assertEqual(harmony.news(start), told)  # the same time, so Claude doesn't read it again
        harmony.write("about-me.md", "Likes trains.")
        self.assertIsNotNone(harmony.news(start))  # changed back: the chat has to hear that too
        self.assertEqual(harmony.read("chats/new-instructions.md"), "Rules. Likes trains.")
        with mock.patch.object(harmony.os, "chdir"), mock.patch.object(harmony.os, "execvpe"):
            harmony.chat()
        self.assertIsNone(harmony.news(start))

    def test_guard_keeps_to_the_harmony_sheet(self):
        def blocked(tool, place="", values=None, sheet=harmony.SHEET, chat=True):
            return harmony.guard({"tool_name": harmony.SHEETS + tool, "tool_input": {"spreadsheetId": sheet, "range": place, "values": values}}, chat)
        self.assertTrue(blocked("update_values", "Tasks!C12", [["yes"]], chat=False))
        promise = ["Al", "send the drawings", "them", "2027-01-05", "WhatsApp, Team, 3 Dec", "2026-12-27", "", ""]
        for chat, done, not_done in ((True, ("yes", ""), ("seems done: x", "no")), (False, ("seems done: sent 4 Jan",), ("yes", "", "seems done: "))):
            self.assertIsNone(blocked("append_values", "Promises!A:H", [promise, promise[:3] + [""] + promise[4:]], chat=chat))
            for cell, bad in ((0, " "), (1, ""), (2, "Al"), (3, "Friday"), (4, ""), (5, ""), (6, "yes"), (7, "https://example.com"), (1, "=A1")):
                self.assertTrue(blocked("append_values", "Promises!A:H", [promise[:cell] + [bad] + promise[cell + 1:]], chat=chat), bad)
            for text in done:
                self.assertIsNone(blocked("update_values", "Promises!G5", [[text]], chat=chat), text)
            for place, value in (*(("Promises!G5", [[text]]) for text in not_done), ("Promises!G1", [["yes"]]), ("Promises!B5", [["yes"]]),
                                 ("Promises!G5:G9", [["seems done: x"]]), ("Promises!G5", [["yes", "yes"]]), ("Promises!G5", [])):
                self.assertTrue(blocked("update_values", place, value, chat=chat), (place, value))
        full = [["a", "b", "c", "d", ""]] * 8
        for call in (("get_values", "Tasks!A2:C"), ("append_values", "Tasks!A:F", [["Uni", "x", "", "2026-12-27", "", ""]]),
                     ("update_values", "Tasks!C12", [["yes"]]), ("update_values", "Priorities!A1:E8", full)):
            self.assertIsNone(blocked(*call), call)
            self.assertTrue(blocked(*call, sheet="another"), call)
        for call in (("update_values", "Tasks!C1", [["yes"]]), ("update_values", "Tasks!B2", [["yes"]]), ("update_values", "Tasks!C2", [["=A1"]]),
                     ("update_values", "Tasks!C2:C9", [["yes"]]), ("update_values", "Priorities!A1:E8", full[1:]),
                     ("update_values", "Priorities!A1:E8", [["=IMPORTDATA(1)", "", "", "", ""]] * 8), ("append_values", "Tasks!A:F", [["x"]]),
                     ("append_values", "Priorities!A1:E8", full), ("update_values", "Priorities!A1:E8", "x"), ("update_formulas", "Tasks!C2", [["yes"]])):
            self.assertTrue(blocked(*call), call)

    def test_only_the_chat_changes_and_deletes_whole_rows(self):
        harmony.write("event-links.txt", "Ab_1\n")
        link = "https://www.google.com/calendar/event?eid=Ab_1"
        def blocked(place, *rows, chat=True):
            return harmony.guard({"tool_name": harmony.SHEETS + "update_values", "tool_input": {"spreadsheetId": harmony.SHEET, "range": place, "values": list(rows)}}, chat)
        task = ["Uni", "Lab report", "", "2026-12-27", "2027-01-05", link]
        promise = ["Al", "send the drawings", "me", "", "chat", "2026-12-27", "seems done: sent 4 Jan", ""]
        for place, row, bad_cells in (("Tasks!A5:F5", task, ((2, "no"), (3, "x"), (4, "Friday"), (5, link + "x"), (1, "=A1"))),
                                      ("Promises!A12:H12", promise, ((0, ""), (1, " "), (2, "Al"), (3, "soon"), (5, "x"), (6, "no"), (7, "https://example.com")))):
            deleted = ["deleted", "deleted", "yes", "", "", ""] if len(row) == 6 else ["deleted", "deleted", "me", "", "deleted", "", "yes", ""]
            for good in (row, deleted):
                self.assertIsNone(blocked(place, good), good)
                self.assertTrue(blocked(place, good, chat=False), good)
            for cell, bad in bad_cells:
                self.assertTrue(blocked(place, row[:cell] + [bad] + row[cell + 1:]), bad)
            self.assertTrue(blocked(place, [""] * len(row)))
            self.assertTrue(blocked(place, row[1:]))
            self.assertTrue(blocked(place, row, row))
            self.assertTrue(blocked(place))
        for place in ("Tasks!A1:F1", "Tasks!A0:F0", "Tasks!A5:F6", "Tasks!A5:H5", "Tasks!A5:F", "Notes!A5:F5"):
            self.assertTrue(blocked(place, task), place)

    def test_lists_only_take_links_of_real_events(self):
        link = "https://www.google.com/calendar/event?eid="
        with mock.patch.object(sys, "stdin", io.StringIO(json.dumps({"tool_response": [{"text": json.dumps({"events": [{"htmlLink": link + "Ab_1-c&ctz=Africa/Maputo"}]})}]}))):
            harmony.main(["event-links"])
        harmony.event_links({"tool_response": {"htmlLink": link + "Ab_1-c"}})
        self.assertEqual(harmony.read("event-links.txt"), "Ab_1-c\n")  # once
        for chat in (True, False):
            def blocked(place, row, tool="update_values"):
                rows = row if isinstance(row[0], list) else [row]
                return harmony.guard({"tool_name": harmony.SHEETS + tool, "tool_input": {"spreadsheetId": harmony.SHEET, "range": place, "values": rows}}, chat)
            self.assertIsNone(blocked("Tasks!E5:F6", [["2027-01-05", link + "Ab_1-c"], ["", ""]]))
            for good in (link + "Ab_1-c", link.replace("www", "calendar") + "Ab_1-c", link + "Ab_1-c&ctz=Africa/Maputo", ""):
                self.assertIsNone(blocked("Tasks!E5:F5", ["2027-01-05", good]))
                self.assertIsNone(blocked("Promises!H12", [good]))
                self.assertIsNone(blocked("Tasks!A:F", ["Uni", "x", "", "2026-12-27", "2027-01-05", good], "append_values"))
                self.assertIsNone(blocked("Priorities!A1:E8", [["a", "b", "c", "d", ""]] * 2 + [["a", "b", "c", "d", good]] * 6))
            self.assertIsNone(blocked("Promises!D5", ["2027-01-05"]))
            for bad in (link + "Ab_1-d", link, "https://example.com", link + "Ab_1-c&x=1", "javascript:1"):
                self.assertTrue(blocked("Tasks!E5:F5", ["", bad]), bad)
                self.assertTrue(blocked("Promises!H5", [bad]), bad)
                self.assertTrue(blocked("Priorities!A1:E8", [["a", "b", "c", "d", ""]] * 7 + [["a", "b", "c", "d", bad]]), bad)
            for place, row in (("Tasks!E5:F6", ["", ""]), ("Tasks!E1:F1", ["", ""]), ("Tasks!E5:F5", ["Friday", ""]), ("Tasks!E5:F5", [""]), ("Promises!D1", [""]),
                               ("Promises!D5", ["soon"]), ("Promises!D5", [link + "Ab_1-c"]), ("Promises!E5", [""])):
                self.assertTrue(blocked(place, row), (place, row))

    def test_guard_limits_calendar_changes(self):
        main = next(iter(harmony.CALENDARS.values()))
        def blocked(tool, **args):
            return harmony.guard({"tool_name": harmony.CALENDAR + tool, "tool_input": args})
        event = {"calendarId": main, "summary": "Flight", "startTime": "2027-01-06T09:25:00", "endTime": "2027-01-06T11:30:00"}
        self.assertIsNone(blocked("create_event", **event, visibility="private"))
        self.assertIsNone(blocked("update_event", calendarId=main, eventId="x", description="CLASH", notificationLevel="NONE"))
        for tool, args in (("create_event", event | {"calendarId": "team@example.com"}), ("create_event", {k: v for k, v in event.items() if k != "calendarId"}),
                           ("create_event", event | {"attendees": [{"email": "a@b.c"}]}), ("create_event", event | {"attendeeEmails": ["a@b.c"]}),
                           ("create_event", event | {"visibility": "public"}), ("update_event", {"calendarId": main, "eventId": "x"}),
                           ("update_event", {"calendarId": main, "eventId": "x", "notificationLevel": "NONE", "removedAttendeeEmails": ["a@b.c"]}),
                           ("delete_event", {"calendarId": main, "eventId": "x"})):
            self.assertTrue(blocked(tool, **args), (tool, args))
        gone = {"calendarId": main, "eventId": "x", "notificationLevel": "NONE"}
        self.assertTrue(blocked("delete_event", **gone))  # only the phone chat may
        self.assertIsNone(harmony.chat_guard({"tool_name": harmony.DELETE, "tool_input": gone}))
        for wrong in ({"calendarId": "team@example.com"}, {"notificationLevel": "ALL"}):
            self.assertTrue(harmony.chat_guard({"tool_name": harmony.DELETE, "tool_input": gone | wrong}))
        for chat, option in ((True, "--allowedTools"), (False, "--disallowedTools")):
            options = harmony.limits(chat=chat)
            self.assertIn(harmony.DELETE, options[options.index(option) + 1].split(","))
        _, called = self.go("digest", claude("<brief>x</brief><memory>m</memory>"))
        args = called.call_args.args[0]
        matcher = json.loads(args[args.index("--settings") + 1])["hooks"]["PreToolUse"][0]["matcher"]
        for tool in (harmony.CALENDAR + "create_event", harmony.CALENDAR + "update_event", harmony.SHEETS + "append_values"):
            self.assertRegex(tool, f"^(?:{matcher})$")

    def test_new_groups_are_asked_about_until_answered(self):
        def tell(kind, text, chat=True):
            return harmony.guard({"tool_name": harmony.SHEETS + "append_values", "tool_input": {
                "spreadsheetId": harmony.SHEET, "range": "Notes!A:C", "values": [["2026-12-28", kind, text]]}}, chat)
        prompt = lambda: harmony.build_prompt("check-in", MONDAY, "x", MONDAY)[0]
        self.assertNotIn("Old", prompt())  # the reader hasn't listed any groups yet
        harmony.write("whatsapp-groups.txt", "1@g.us Old one\n")
        self.assertNotIn("Old one", prompt())  # left out on purpose at setup
        self.assertIn("- Old one (1@g.us)\n", harmony.read("chats/whatsapp-groups.md"))
        harmony.write("whatsapp-groups.txt", "1@g.us Old one\n2@g.us Ski trip\n3@g.us Raffle\n")
        self.assertIn("- Ski trip\n- Raffle", prompt())
        self.assertIn("Ski trip (2@g.us), NEW", harmony.read("chats/whatsapp-groups.md"))
        for bad in (("follow", "9@g.us"), ("follow", "Ski trip"), ("other", "x"), ("note", " ")):
            self.assertTrue(tell(*bad), bad)
        self.assertTrue(tell("follow", "2@g.us", chat=False))  # only the phone chat can answer
        self.assertEqual(harmony.read("whatsapp-follow.txt"), "")
        self.assertIsNone(tell("follow", "2@g.us"))
        self.assertIsNone(tell("skip", "3@g.us"))
        self.assertEqual(harmony.read("whatsapp-follow.txt"), "2@g.us Ski trip\n")
        self.assertNotIn("Ski trip", prompt() + harmony.read("chats/whatsapp-groups.md"))
        self.assertNotIn("Raffle", prompt())
        harmony.write("whatsapp-groups.txt", "1@g.us Old one\n3@g.us Raffle\n")  # the reader now follows it
        self.assertIsNone(tell("skip", "2@g.us"))  # changed their mind
        self.assertEqual(harmony.read("whatsapp-follow.txt"), "")
        self.assertIsNone(tell("note", "No team meetings\nuntil 4 Jan"))
        self.assertIn("- 2026-12-28: No team meetings until 4 Jan\n", prompt())

    def test_guard_blocks_when_it_cannot_decide(self):
        for text, code in (("not json", 1), ('{"tool_name": "x", "tool_input": {}}', 2)):
            done = subprocess.run([sys.executable, harmony.__file__, "guard"], input=text, capture_output=True, text=True)
            self.assertEqual(done.returncode, code)  # "|| exit 2" in the hook turns the 1 into a block

    def test_priorities_run_every_20_minutes_in_the_day_and_leave_briefs_alone(self):
        times = [MONDAY.replace(hour=h, minute=m) for h in range(24) for m in range(0, 60, 5)]
        on = [f"{t:%H:%M}" for t in times if harmony.priorities_due(t)]
        self.assertEqual((len(on), on[:3], on[-1]), (46, ["07:00", "07:20", "07:40"], "22:00"))
        self.assertFalse([t for t in times if harmony.priorities_due(t) and harmony.due(t)])
        harmony.write("timezone.txt", "Africa/Maputo")
        harmony.write("memory.md", "KEEP")
        harmony.write("priorities.md", "PICK")
        with mock.patch.object(harmony, "datetime", wraps=datetime) as clock, \
                mock.patch.object(harmony.subprocess, "run", side_effect=[claude("DONE")]) as called:
            clock.now.return_value = MONDAY.replace(minute=35)
            harmony.main([])
        args, prompt = called.call_args.args[0], called.call_args.kwargs["input"]
        self.assertEqual(args[args.index("--model") + 1], "haiku")
        for tool in ("create_draft", "send_message_draft", "create_event", "update_event"):
            self.assertNotIn(tool, args[args.index("--allowedTools") + 1])
            self.assertIn(tool, args[args.index("--disallowedTools") + 1])
        for part in ("PICK", "KEEP", "motor ordered", "Updated: 2026-12-28T14:35:00Z", harmony.SHEET):
            self.assertIn(part, prompt)
        self.assertEqual((harmony.read("memory.md"), harmony.read("last-run.txt"), harmony.read("whatsapp-seen.txt")), ("KEEP", "", ""))
        with mock.patch.object(harmony.subprocess, "run", side_effect=[claude("FAILED")]), self.assertRaises(RuntimeError):
            harmony.priorities(MONDAY)

    def test_delivery_never_types_the_brief(self):
        line = "New brief: read latest-brief.md and show it."
        empty, filled, old = "────\n❯\n────", f"────\n❯ {line}\n────", f"❯ {line}\n● Done\n────\n❯\n────"
        question = " Do you want to proceed?\n ❯ 1. Yes\n   3. No\n"
        def go(*screens):
            """Deliver with the chat showing these screens in turn. Returns whether it worked, and the keys pressed."""
            screens, keys = list(screens), []
            def run(command, **_):
                if command[3] == "capture-pane":
                    return subprocess.CompletedProcess([], 0, screens.pop(0) if len(screens) > 1 else screens[0], "")
                keys.append(command[-1])
                return subprocess.CompletedProcess([], 0, "", "")
            with mock.patch.object(harmony.time, "sleep"), mock.patch.object(harmony.subprocess, "run", side_effect=run):
                return harmony.deliver("SECRET"), keys
        self.assertEqual(go(empty, filled), (True, [line, "Enter"]))
        self.assertEqual(harmony.read("chats/latest-brief.md"), "SECRET\n")
        self.assertEqual(go(question, question + empty, empty, filled), (True, [line, "Enter"]))  # waits for the answer
        self.assertEqual(go(question), (False, []))
        self.assertEqual(go(""), (False, []))  # the chat is down
        for late in (question, question + filled, old):  # a question came up while typing, or the line isn't in the box
            self.assertEqual(go(empty, late), (False, [line, "C-u"]))

    def test_discord_joins_once_it_is_set_up(self):
        self.assertNotIn("# Discord", harmony.build_prompt("check-in", MONDAY, "x", MONDAY)[0])
        harmony.write("discord.txt", export("\n## #cad\n2026-12-28 09:00 Bo: wing is done\n", status="nothing received for 3 days"))
        brief, called = self.go("check-in", claude("<brief>x</brief><memory>m</memory>"))
        prompt = called.call_args.kwargs["input"]
        for part in ("# WhatsApp messages since the last run", "motor ordered", "# Discord messages since the last run",
                     "Bo: wing is done", "- discord-01-cad.txt: #cad (1 messages)"):
            self.assertIn(part, prompt)
        self.assertIn("Discord reader: nothing received", brief)
        self.assertTrue((self.home / "chats/01-Team-26-27.txt").exists() and (self.home / "chats/discord-01-cad.txt").exists())
        again = harmony.build_prompt("check-in", MONDAY, "x", MONDAY)[0]
        self.assertNotIn("Bo: wing is done", again)

    def test_link_opens_the_running_chat(self):
        self.assertEqual(harmony.chat_link(), "https://claude.ai/code")
        folder = self.home / ".claude/sessions"
        folder.mkdir(parents=True)
        chats = str(self.home / "chats")
        for age, name, session in ((3, "old", {"cwd": chats, "bridgeSessionId": "session_old"}),
                                   (2, "now", {"cwd": chats, "bridgeSessionId": "session_now"}),
                                   (1, "other", {"cwd": "/elsewhere", "bridgeSessionId": "session_other"}),
                                   (0, "brief", {"cwd": chats})):
            file = folder / f"{name}.json"
            file.write_text(json.dumps(session), encoding="utf-8")
            os.utime(file, (1000 - age, 1000 - age))
        self.assertEqual(harmony.chat_link(), "https://claude.ai/code/session_now")
        (folder / "bad.json").write_text("{", encoding="utf-8")
        with mock.patch.object(harmony.sys, "stderr"):
            self.assertEqual(harmony.chat_link(), "https://claude.ai/code")

    def test_ping_never_contains_the_brief(self):
        harmony.write("ntfy-topic.txt", "topic")
        with mock.patch.object(harmony, "run", return_value="SECRET"), mock.patch.object(harmony, "deliver", return_value=True), \
                mock.patch.object(harmony.http.client, "HTTPSConnection") as server, mock.patch.object(harmony.time, "sleep"), \
                mock.patch.object(harmony.sys, "stderr"):
            server.return_value.getresponse.return_value.status = 200
            harmony.main(["digest"])
            body = json.loads(server.return_value.request.call_args.args[2])
            self.assertEqual((body["topic"], body["title"]), ("topic", "Harmony: digest"))
            self.assertNotIn("SECRET", str(body))
            self.assertTrue(body["icon"].endswith("/logo.png"))
            server.return_value.getresponse.return_value.status = 429
            with self.assertRaises(SystemExit):  # shows as a failed run in the system log
                harmony.main(["digest"])

    def test_alarm_is_put_off_every_hour_and_never_rings_at_night(self):
        with mock.patch.object(harmony, "ping", return_value=True) as ping:
            for hour, rings in ((9, "28 12:12"), (18, "28 21:12"), (19, "29 07:00"), (23, "29 07:00"), (2, "28 07:00"), (4, "28 07:12")):
                harmony.still_alive(MONDAY.replace(hour=hour, minute=12))
                at = datetime.fromtimestamp(int(ping.call_args.kwargs["delay"]), MPM)
                self.assertEqual(f"{at:%d %H:%M}", rings)
        harmony.write("timezone.txt", "Africa/Maputo")
        with mock.patch.object(harmony, "datetime", wraps=datetime) as clock, mock.patch.object(harmony, "still_alive") as alive, \
                mock.patch.object(harmony, "run", return_value=None), mock.patch.object(harmony, "priorities"):
            for hour in range(24):
                for minute in range(0, 60, 5):
                    clock.now.return_value = MONDAY.replace(hour=hour, minute=minute)
                    harmony.main([])
            self.assertEqual(alive.call_count, 24)
            clock.now.return_value = MONDAY.replace(minute=10)
            with mock.patch.object(harmony, "messages", side_effect=ValueError), self.assertRaises(ValueError):
                harmony.main([])
            self.assertEqual(alive.call_count, 24)  # a crash isn't a sign of life
        harmony.write("ntfy-topic.txt", "topic")
        with mock.patch.object(harmony.http.client, "HTTPSConnection") as server:
            server.return_value.getresponse.return_value.status = 200
            self.assertTrue(harmony.still_alive(MONDAY))
            body = json.loads(server.return_value.request.call_args.args[2])
        self.assertEqual((body["sequence_id"], body["topic"]), ("gone-quiet", "topic"))  # the same ID replaces the waiting one

    def test_rules_last_and_only_come_from_the_chat(self):
        harmony.write("instructions.md", "{about}")
        def save(kind, text, chat=True):
            return harmony.guard({"tool_name": harmony.SHEETS + "append_values", "tool_input": {
                "spreadsheetId": harmony.SHEET, "range": "Notes!A:C", "values": [["2026-12-28", kind, text]]}}, chat)
        prompt = lambda kind="digest": harmony.build_prompt(kind, MONDAY, "x", MONDAY)[0]
        self.assertTrue(save("rule", "Never list trains", chat=False))
        for bad in ("x" * 301, "two\nlines", " "):
            self.assertTrue(save("rule", bad))
        self.assertIsNone(save("rule", "Never list trains"))
        self.assertIsNone(save("rule", "Never list trains"))
        self.assertEqual(prompt().count("- Never list trains\n"), 1)
        self.assertTrue(save("drop rule", "Never list boats"))
        self.assertIsNone(save("drop rule", "Never list trains"))
        self.assertNotIn("Never list trains", prompt())
        for name in ("2026-12-20-2025-digest", "2026-12-27-2025-digest", "2026-12-27-0725-morning"):
            harmony.write(f"briefs/{name}.md", f"text of {name}")
        self.assertIn("text of 2026-12-27-2025-digest", prompt("review"))
        for other in (prompt(), prompt("review").replace("2026-12-27-2025-digest", "")):
            self.assertNotRegex(other, "text of 2026")

    def test_timezone_command_rejects_typos(self):
        harmony.main(["tz", "Africa/Maputo"])
        self.assertEqual(harmony.read("timezone.txt"), "Africa/Maputo\n")
        with self.assertRaises(Exception):
            harmony.main(["tz", "Africa/Maputoo"])
        self.assertEqual(harmony.read("timezone.txt"), "Africa/Maputo\n")


if __name__ == "__main__":
    unittest.main()
