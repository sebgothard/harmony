package main

import (
	"context"
	"encoding/json"
	"errors"
	"net"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"

	"go.mau.fi/whatsmeow/types"
)

func TestSender(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("needs the permissions of a Linux socket")
	}
	dir := t.TempDir()
	out := filepath.Join(dir, "out.txt")
	r, err := openReader(filepath.ToSlash(filepath.Join(dir, "m.db")), out, map[string]string{fs.String(): "FS team"},
		func(j types.JID) types.JID { return j }, func(types.JID) string { return "" })
	if err != nil {
		t.Fatal(err)
	}
	defer r.db.Close()
	if err := r.handle(msg(sam, sam, "d1", time.Minute, say("hi"))); err != nil {
		t.Fatal(err)
	}
	var sent []string
	var fail error
	s := &sender{r: r,
		contacts: func(context.Context) (map[types.JID]string, error) { return map[types.JID]string{alex: "Alex\nX"}, nil },
		send: func(_ context.Context, to types.JID, text string) (string, time.Time, error) {
			sent = append(sent, to.String()+": "+text)
			return "s1", now, fail
		}}
	socket := filepath.Join(dir, "s")
	ctx, stop := context.WithCancel(context.Background())
	defer stop()
	if err := os.WriteFile(socket, nil, 0o600); err != nil { // left over from a crash
		t.Fatal(err)
	}
	if err := s.listen(ctx, socket); err != nil {
		t.Fatal(err)
	}
	ask := func(q string) (a response) {
		t.Helper()
		conn, err := net.Dial("unix", socket)
		if err != nil {
			t.Fatal(err)
		}
		defer conn.Close()
		conn.Write([]byte(q + "\n"))
		if err := json.NewDecoder(conn).Decode(&a); err != nil {
			t.Fatal(err)
		}
		return a
	}

	if a := ask(`{}`); len(a.Chats) != 3 {
		t.Errorf("want the contact, the recent DM and the group, got %v", a.Chats)
	}
	if a := ask(`{"find":"ALEX"}`); len(a.Chats) != 1 || a.Chats[0].Name != "Alex X (+4470001)" {
		t.Errorf("find: %v", a)
	}
	if a := ask(`{"id":"` + fs.String() + `"}`); len(a.Chats) != 1 || a.Chats[0].Name != "the group FS team" || a.Sent {
		t.Errorf("name of a group: %v", a)
	}
	for _, q := range []string{`{"id":"` + other.String() + `","text":"x"}`, `{"id":"4479999@s.whatsapp.net","text":"x"}`, `not json`} {
		if a := ask(q); a.Error == "" || a.Sent {
			t.Errorf("%s: want an error, got %v", q, a)
		}
	}
	if len(sent) != 0 {
		t.Fatalf("nothing should be sent yet: %v", sent)
	}
	if a := ask(`{"id":"` + alex.String() + `","text":"one\ntwo"}`); !a.Sent || len(sent) != 1 || sent[0] != alex.String()+": one\ntwo" {
		t.Errorf("send: %v %v", a, sent)
	}
	if err := r.export(now, "connected"); err != nil {
		t.Fatal(err)
	}
	if text, _ := os.ReadFile(out); !strings.Contains(string(text), "Me: one two") {
		t.Errorf("the sent message is missing from the export:\n%s", text)
	}
	fail = errors.New("offline")
	if a := ask(`{"id":"` + alex.String() + `","text":"x"}`); a.Sent || a.Error != "offline" {
		t.Errorf("a failed send: %v", a)
	}
}
