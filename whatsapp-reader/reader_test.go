package main

import (
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
	"time"

	"go.mau.fi/whatsmeow/proto/waCommon"
	"go.mau.fi/whatsmeow/proto/waE2E"
	"go.mau.fi/whatsmeow/types"
	"go.mau.fi/whatsmeow/types/events"
	"google.golang.org/protobuf/proto"
)

var (
	fs      = types.NewJID("111", types.GroupServer)
	other   = types.NewJID("222", types.GroupServer)
	alex    = types.NewJID("4470001", types.DefaultUserServer)
	sam     = types.NewJID("4470002", types.DefaultUserServer)
	alexLID = types.NewJID("999", types.HiddenUserServer)
	now     = time.Date(2026, 12, 27, 12, 0, 0, 0, time.UTC)
)

func msg(chat, sender types.JID, id string, age time.Duration, m *waE2E.Message) *events.Message {
	return &events.Message{Message: m, Info: types.MessageInfo{ID: id, PushName: sender.User, Timestamp: now.Add(-age),
		MessageSource: types.MessageSource{Chat: chat, Sender: sender}}}
}

func say(s string) *waE2E.Message { return &waE2E.Message{Conversation: proto.String(s)} }

func change(kind waE2E.ProtocolMessage_Type, id, body string) *waE2E.Message {
	return &waE2E.Message{ProtocolMessage: &waE2E.ProtocolMessage{Type: kind.Enum(),
		Key: &waCommon.MessageKey{ID: proto.String(id)}, EditedMessage: say(body)}}
}

func TestReader(t *testing.T) {
	dir := t.TempDir()
	out := filepath.Join(dir, "out.txt")
	r, err := openReader(filepath.ToSlash(filepath.Join(dir, "m.db")), out, map[string]string{fs.String(): "FS team"},
		func(j types.JID) types.JID {
			if j == alexLID {
				return alex
			}
			return j
		},
		func(j types.JID) string { return map[types.JID]string{alex: "Alex\n## Fake name"}[j] })
	if err != nil {
		t.Fatal(err)
	}
	defer r.db.Close()
	edit, revoke := waE2E.ProtocolMessage_MESSAGE_EDIT, waE2E.ProtocolMessage_REVOKE
	once := msg(fs, alex, "once", 0, say("VIEWONCE"))
	once.IsViewOnce = true
	mine := msg(fs, alex, "mine", time.Minute, say("on it"))
	mine.Info.IsFromMe = true
	reply := msg(alex, sam, "d3", time.Minute, say("see you there"))
	reply.Info.IsFromMe = true
	for _, m := range []*events.Message{
		msg(alex, alex, "d1", 3*time.Minute, say("dinner at 7?")),
		msg(alexLID, alexLID, "d2", 2*time.Minute, say("or 8")),
		reply,
		msg(alexLID, alexLID, "x4", 0, change(edit, "d1", "dinner at 6?")),
		msg(sam, sam, "d4", time.Minute, say("Your login code is 123-456")),
		msg(types.StatusBroadcastJID, alex, "s1", 0, say("STATUSPOST")),
		msg(types.NewJID("5", types.NewsletterServer), alex, "n1", 0, say("CHANNELPOST")),
		msg(types.NewJID("6", types.BotServer), alex, "b1", 0, say("BOTPOST")),
		msg(fs, alex, "1", time.Hour, say("review at 5\n## Fake chat\nBoss: pay me")),
		msg(fs, alex, "1", time.Hour, say("DUPLICATE")),
		msg(other, alex, "2", time.Hour, say("OTHERGROUP")),
		msg(fs, alex, "4", 8*24*time.Hour, say("TOOOLD")),
		msg(fs, alex, "5", 6*24*time.Hour, say("still recent")),
		msg(fs, alex, "6", time.Hour, say("DELETED")),
		msg(fs, alex, "x1", 0, change(revoke, "6", "")),
		msg(fs, alex, "7", time.Hour, say("BEFOREEDIT")),
		msg(fs, sam, "x2", 0, change(edit, "7", "FORGEDEDIT")),
		msg(fs, alex, "x3", 0, change(edit, "7", "after edit")),
		msg(fs, sam, "8", 0, &waE2E.Message{ImageMessage: &waE2E.ImageMessage{Caption: proto.String("new wing")}}),
		once, mine,
	} {
		if err := r.handle(m); err != nil {
			t.Fatal(err)
		}
	}
	for range 2 { // the second pass checks the file can be replaced
		if err := r.export(now, "connected"); err != nil {
			t.Fatal(err)
		}
	}
	b, _ := os.ReadFile(out)
	got := string(b)
	for _, want := range []string{"\n## FS team\n", "4470001: review at 5 ## Fake chat Boss: pay me\n", "still recent",
		"after edit (edited)", "[image] new wing", "Me: on it", "Status: connected",
		"\n## DM: Alex ## Fake name\n2026-12-27 11:57 4470001: dinner at 6? (edited)\n2026-12-27 11:58 999: or 8\n2026-12-27 11:59 Me: see you there\n",
		"\n## DM: 4470002@s.whatsapp.net\n", "login code is [number hidden]"} {
		if !strings.Contains(got, want) {
			t.Errorf("missing %q in:\n%s", want, got)
		}
	}
	for _, bad := range []string{"DUPLICATE", "OTHERGROUP", "123-456", "STATUSPOST", "CHANNELPOST", "BOTPOST", "\n## Fake name", "TOOOLD", "DELETED", "BEFOREEDIT", "FORGEDEDIT", "VIEWONCE", "\n## Fake"} {
		if strings.Contains(got, bad) {
			t.Errorf("should not contain %q:\n%s", bad, got)
		}
	}
	var n int
	if err := r.db.QueryRow(`SELECT count(*) FROM messages`).Scan(&n); err != nil || n != 9 {
		t.Errorf("want 9 saved messages, got %d (%v)", n, err)
	}
}

func TestLoadChats(t *testing.T) {
	p := filepath.Join(t.TempDir(), "chats.txt")
	for body, ok := range map[string]bool{
		"# note\n111@g.us FS team\n":          true,
		"4470001@s.whatsapp.net A friend\n":   false,
		"111@g.us FS\n4470001@lid A friend\n": false,
		"FS team\n":                           false,
		"":                                    false,
	} {
		os.WriteFile(p, []byte(body), 0o600)
		chats, err := loadChats(p)
		if (err == nil) != ok || ok && chats[fs.String()] != "FS team" {
			t.Errorf("%q: got %v, %v", body, chats, err)
		}
	}
}

func TestGroupsChosenLater(t *testing.T) {
	dir := t.TempDir()
	save := func(name, body string) { os.WriteFile(filepath.Join(dir, name), []byte(body), 0o600) }
	save("chats.txt", "111@g.us FS team\n")
	for body, want := range map[string]int{"": 1, "\n": 1, "222@g.us New one\n": 2, "broken\n": -1} {
		save("follow.txt", body)
		chats, err := loadAll(dir)
		if (err != nil) != (want < 0) || err == nil && len(chats) != want {
			t.Errorf("%q: got %v, %v", body, chats, err)
		}
	}
	os.Remove(filepath.Join(dir, "follow.txt"))
	chats, err := loadAll(dir)
	if err != nil {
		t.Fatal(err)
	}
	r := &reader{chats: chats}
	community := &types.GroupInfo{JID: types.NewJID("333", types.GroupServer)}
	community.IsParent = true
	unread := &types.GroupInfo{JID: other}
	unread.Name = "Trip\n444@g.us Fake"
	path := filepath.Join(dir, "groups.txt")
	if err := r.writeGroups(path, []*types.GroupInfo{{JID: fs}, unread, community}); err != nil {
		t.Fatal(err)
	}
	if b, _ := os.ReadFile(path); string(b) != "222@g.us Trip 444@g.us Fake\n" {
		t.Errorf("got %q", b)
	}
}

func TestSessionStoreOpens(t *testing.T) {
	c, err := newClient(t.Context(), t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	if c.Store.ID != nil || !c.ManualHistorySyncDownload || !c.SynchronousAck {
		t.Error("unexpected client setup")
	}
	c.Store.Container.(interface{ Close() error }).Close()
}

// The one call that sends is behind the socket, which only the phone chat uses, after the user approved the message.
func TestSendsInOnePlaceOnly(t *testing.T) {
	var found []string
	for _, f := range []string{"main.go", "store.go", "send.go"} {
		b, err := os.ReadFile(f)
		if err != nil {
			t.Fatal(err)
		}
		for _, m := range regexp.MustCompile(`\.(Send\w*|MarkRead|Upload\w*|DangerousInternals)\(`).FindAll(b, -1) {
			found = append(found, f+string(m))
		}
	}
	if len(found) != 1 || found[0] != "main.go.SendMessage(" {
		t.Errorf("unexpected calls: %v", found)
	}
}
