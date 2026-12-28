package main

import (
	"cmp"
	"context"
	"encoding/json"
	"errors"
	"log"
	"net"
	"os"
	"slices"
	"strings"
	"time"

	"go.mau.fi/whatsmeow/types"
)

// sender answers Harmony's phone chat on a socket. The chat asks the user before every request that has a text.
type sender struct {
	r        *reader
	contacts func(context.Context) (map[types.JID]string, error) // the people saved in the phone's address book
	send     func(ctx context.Context, to types.JID, text string) (id string, at time.Time, err error)
}

type request struct{ Find, ID, Text string }

type chat struct {
	ID   string `json:"id"`
	Name string `json:"name"`
}

type response struct {
	Chats []chat `json:"chats"`
	Sent  bool   `json:"sent"`
	Error string `json:"error,omitempty"`
}

// known lists the only chats that can be written to: followed groups, saved contacts and people with a recent DM.
func (s *sender) known(ctx context.Context) ([]chat, error) {
	people, err := s.contacts(ctx)
	if err != nil {
		return nil, err
	}
	rows, err := s.r.db.QueryContext(ctx, `SELECT DISTINCT chat FROM messages`)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	for rows.Next() {
		var id string
		if err := rows.Scan(&id); err != nil {
			return nil, err
		}
		if jid, err := types.ParseJID(id); err == nil && isDM(jid) && people[jid] == "" {
			people[jid] = s.r.contact(jid)
		}
	}
	if err := rows.Err(); err != nil {
		return nil, err
	}
	var chats []chat
	for jid, name := range people {
		if isDM(jid) {
			// The number tells two people with the same name apart.
			number := "+" + jid.User
			if jid.Server != types.DefaultUserServer {
				number = "number not known"
			}
			chats = append(chats, chat{jid.String(), cmp.Or(oneLine(name), "Not a saved contact") + " (" + number + ")"})
		}
	}
	s.r.mu.Lock()
	for id, name := range s.r.chats {
		chats = append(chats, chat{id, "the group " + name})
	}
	s.r.mu.Unlock()
	slices.SortFunc(chats, func(a, b chat) int { return cmp.Or(cmp.Compare(a.Name, b.Name), cmp.Compare(a.ID, b.ID)) })
	return chats, nil
}

func (s *sender) answer(ctx context.Context, q request) (response, error) {
	chats, err := s.known(ctx)
	if err != nil {
		return response{}, err
	}
	if q.ID == "" {
		find := strings.ToLower(strings.TrimSpace(q.Find))
		chats = slices.DeleteFunc(chats, func(c chat) bool { return !strings.Contains(strings.ToLower(c.Name), find) })
		return response{Chats: chats[:min(len(chats), 30)]}, nil
	}
	i := slices.IndexFunc(chats, func(c chat) bool { return c.ID == q.ID })
	if i < 0 {
		return response{}, errors.New("that isn't one of the chats you can write to")
	}
	found := response{Chats: chats[i : i+1]}
	if q.Text == "" {
		return found, nil
	}
	to, err := types.ParseJID(q.ID)
	if err != nil {
		return response{}, err
	}
	id, at, err := s.send(ctx, to, q.Text)
	if err != nil {
		return response{}, err
	}
	found.Sent = true
	// WhatsApp doesn't deliver our own message back, so save it here for the briefs to see.
	if _, err := s.r.db.Exec(`INSERT OR IGNORE INTO messages VALUES (?,?,?,?,?,?)`, q.ID, id, at.Unix(), "", "Me", hideCodes(oneLine(q.Text))); err != nil {
		log.Print("could not save a sent message: ", err)
	}
	return found, nil
}

func (s *sender) serve(ctx context.Context, conn net.Conn) {
	defer conn.Close()
	ctx, cancel := context.WithTimeout(ctx, 50*time.Second)
	defer cancel()
	conn.SetDeadline(time.Now().Add(time.Minute))
	var q request
	err := json.NewDecoder(conn).Decode(&q)
	var a response
	if err == nil {
		a, err = s.answer(ctx, q)
	}
	if err != nil {
		a = response{Error: err.Error()}
	}
	json.NewEncoder(conn).Encode(a)
}

// listen opens the socket. Only this user and its group can use it.
func (s *sender) listen(ctx context.Context, path string) error {
	if err := os.Remove(path); err != nil && !errors.Is(err, os.ErrNotExist) {
		return err
	}
	l, err := net.Listen("unix", path)
	if err != nil {
		return err
	}
	if err := os.Chmod(path, 0o660); err != nil {
		l.Close()
		return err
	}
	context.AfterFunc(ctx, func() { l.Close() })
	go func() {
		for {
			conn, err := l.Accept()
			if err != nil {
				return // closed
			}
			go s.serve(ctx, conn)
		}
	}()
	return nil
}
