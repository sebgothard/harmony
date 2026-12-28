// whatsapp-reader saves WhatsApp DMs and messages from chosen groups to a text file. It never marks them read.
// It only sends what Harmony's phone chat passes on, after the user approved that message.
package main

import (
	"cmp"
	"context"
	"errors"
	"fmt"
	"log"
	"os"
	"os/signal"
	"path/filepath"
	"syscall"
	"time"

	"go.mau.fi/whatsmeow"
	"go.mau.fi/whatsmeow/proto/waE2E"
	"go.mau.fi/whatsmeow/store/sqlstore"
	"go.mau.fi/whatsmeow/types"
	"go.mau.fi/whatsmeow/types/events"
	waLog "go.mau.fi/whatsmeow/util/log"
	"google.golang.org/protobuf/proto"
)

func main() {
	if len(os.Args) != 3 {
		log.Fatal("usage: whatsapp-reader link|groups|run <data folder>")
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	var err error
	switch cmd, dir := os.Args[1], os.Args[2]; cmd {
	case "link", "groups":
		err = setup(ctx, dir, cmd == "link")
	case "run":
		err = run(ctx, dir)
	default:
		err = fmt.Errorf("unknown command %q", cmd)
	}
	if err != nil {
		log.Fatal(err)
	}
}

func newClient(ctx context.Context, dir string) (*whatsmeow.Client, error) {
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return nil, err
	}
	path := filepath.ToSlash(filepath.Join(dir, "session.db"))
	store, err := sqlstore.New(ctx, "sqlite", "file:"+path+"?_pragma=foreign_keys(1)&_pragma=busy_timeout(5000)", waLog.Noop)
	if err != nil {
		return nil, err
	}
	device, err := store.GetFirstDevice(ctx)
	if err != nil {
		return nil, err
	}
	c := whatsmeow.NewClient(device, waLog.Stdout("whatsapp", "WARN", false))
	c.SynchronousAck = true            // only acknowledge a message once it is saved
	c.ManualHistorySyncDownload = true // never fetch old messages, which would include private chats
	return c, nil
}

// setup links the account if asked, then prints the groups so they can be copied into chats.txt.
func setup(ctx context.Context, dir string, link bool) error {
	ctx, cancel := context.WithTimeout(ctx, 4*time.Minute)
	defer cancel()
	c, err := newClient(ctx, dir)
	if err != nil {
		return err
	}
	if link == (c.Store.ID != nil) {
		return errors.New("use link for a new account, or groups for one that is already linked")
	}
	var phone string
	if link {
		fmt.Print("Your WhatsApp number with country code, digits only: ")
		if _, err := fmt.Scanln(&phone); err != nil {
			return err
		}
	}
	ready, qr, dead := make(chan struct{}, 1), make(chan struct{}, 1), make(chan string, 1)
	c.AddEventHandler(func(evt any) {
		switch e := evt.(type) {
		case *events.QR, *events.PairCodeRefresh: // after a mistyped code, WhatsApp can ask for a new one
			signalOnce(qr)
		case *events.Connected:
			signalOnce(ready)
		case events.PermanentDisconnect:
			select {
			case dead <- e.PermanentDisconnectDescription():
			default:
			}
		}
	})
	if err := c.ConnectContext(ctx); err != nil {
		return err
	}
	defer c.Disconnect()
	for {
		select {
		case <-qr:
			if !link {
				return errors.New("no longer linked")
			}
			code, err := c.PairPhone(ctx, phone, true, whatsmeow.PairClientChrome, "Chrome (Linux)")
			if err != nil {
				return err
			}
			fmt.Printf("On your phone: Linked devices > Link a device > Link with phone number. Code: %s\n", code)
		case <-ready:
			groups, err := c.GetJoinedGroups(ctx)
			if err != nil {
				return err
			}
			for _, g := range groups {
				fmt.Println(g.JID, oneLine(g.Name))
			}
			if link {
				fmt.Println("Linked. Finishing setup, please wait 30 seconds...")
				select {
				case <-time.After(30 * time.Second):
				case <-ctx.Done():
				}
			}
			return nil
		case why := <-dead:
			return errors.New("WhatsApp disconnected: " + why)
		case <-ctx.Done():
			return ctx.Err()
		}
	}
}

func (r *reader) checkGroups(ctx context.Context, c *whatsmeow.Client, dir string) error {
	ctx, cancel := context.WithTimeout(ctx, time.Minute)
	defer cancel()
	groups, err := c.GetJoinedGroups(ctx)
	if err != nil {
		return err
	}
	return r.writeGroups(filepath.Join(dir, "export", "groups.txt"), groups)
}

func signalOnce(ch chan struct{}) {
	select {
	case ch <- struct{}{}:
	default:
	}
}

func run(ctx context.Context, dir string) error {
	chats, err := loadAll(dir)
	if err != nil {
		return err
	}
	c, err := newClient(ctx, dir)
	if err != nil {
		return err
	}
	if c.Store.ID == nil {
		return errors.New("not linked yet: run link first")
	}
	if err := os.MkdirAll(filepath.Join(dir, "export"), 0o700); err != nil {
		return err
	}
	r, err := openReader(filepath.ToSlash(filepath.Join(dir, "messages.db")), filepath.Join(dir, "export", "whatsapp.txt"), chats,
		func(j types.JID) types.JID {
			if j.Server == types.HiddenUserServer {
				if pn, err := c.Store.LIDs.GetPNForLID(ctx, j); err == nil && !pn.IsEmpty() {
					return pn.ToNonAD()
				}
			}
			return j
		},
		func(j types.JID) string {
			info, err := c.Store.Contacts.GetContact(ctx, j)
			if err != nil {
				return ""
			}
			return cmp.Or(info.FullName, info.FirstName, info.BusinessName, info.PushName)
		})
	if err != nil {
		return err
	}
	defer r.db.Close()
	dead := make(chan string, 1)
	c.AddEventHandlerWithSuccessStatus(func(evt any) bool {
		switch e := evt.(type) {
		case *events.Message:
			if err := r.handle(e); err != nil {
				log.Print("could not save a message: ", err)
				return false // not acknowledged, so WhatsApp delivers it again
			}
		case events.PermanentDisconnect:
			select {
			case dead <- e.PermanentDisconnectDescription():
			default:
			}
		}
		return true
	})
	if err := c.ConnectContext(ctx); err != nil {
		return err
	}
	defer c.Disconnect()
	if folder := os.Getenv("RUNTIME_DIRECTORY"); folder != "" { // set by systemd
		s := &sender{r: r, contacts: func(ctx context.Context) (map[types.JID]string, error) {
			all, err := c.Store.Contacts.GetAllContacts(ctx)
			saved := map[types.JID]string{}
			for jid, info := range all {
				if jid.Server == types.DefaultUserServer && info.FullName != "" {
					saved[jid] = info.FullName
				}
			}
			return saved, err
		}, send: func(ctx context.Context, to types.JID, text string) (string, time.Time, error) {
			sent, err := c.SendMessage(ctx, to, &waE2E.Message{Conversation: proto.String(text)})
			return sent.ID, sent.Timestamp, err
		}}
		if err := s.listen(ctx, filepath.Join(folder, "send.sock")); err != nil {
			return err
		}
	}
	next := time.After(20 * time.Second) // first export soon after starting, then every 5 minutes
	var checked time.Time
	for {
		select {
		case <-next:
			next = time.After(5 * time.Minute)
			if chats, err := loadAll(dir); err != nil {
				log.Print("kept the old list of groups: ", err)
			} else {
				r.mu.Lock()
				r.chats = chats
				r.mu.Unlock()
			}
			if c.IsConnected() && time.Since(checked) > 3*time.Hour {
				checked = time.Now() // also after a failure, so that WhatsApp is never asked often
				if err := r.checkGroups(ctx, c, dir); err != nil {
					log.Print("could not check for new groups: ", err)
				}
			}
			status := "connected"
			if !c.IsConnected() {
				status = "NOT CONNECTED, trying to reconnect. Recent messages may be missing."
			}
			if err := r.export(time.Now(), status); err != nil {
				return err
			}
		case why := <-dead:
			// Exit cleanly so the service stays stopped: retrying after a ban or logout would make things worse.
			log.Print("stopped by WhatsApp: ", why)
			return r.export(time.Now(), "STOPPED, needs attention: "+oneLine(why))
		case <-ctx.Done():
			return nil
		}
	}
}
