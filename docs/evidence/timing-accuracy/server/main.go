//go:build linux

// A loopback HTTP/1.1 fixture. Record writes in memory, outside the clients.
package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"

	"golang.org/x/sys/unix"
)

const tokens = "abcdefgh"
const trailer = "data: {\"choices\":[],\"usage\":{\"prompt_tokens\":1,\"completion_tokens\":8}}\n\ndata: [DONE]\n\n"

func now() int64 {
	var ts unix.Timespec
	if err := unix.ClockGettime(unix.CLOCK_MONOTONIC, &ts); err != nil {
		panic(err)
	}
	return ts.Nano()
}

func frames(size int) [][]byte {
	var events [][]byte
	for _, token := range tokens {
		prefix := fmt.Sprintf("data: {\"choices\":[{\"delta\":{\"content\":\"%c\"}}],\"pad\":\"", token)
		suffix := "\"}\n\n"
		events = append(events, []byte(prefix+strings.Repeat("x", size-len(prefix)-len(suffix))+suffix))
	}
	return events
}

type stamp struct {
	Prefix int64 `json:"prefix,omitempty"`
	Send   int64 `json:"send"`
	End    int64 `json:"end"`
}

type record struct {
	ID     int     `json:"id"`
	Ready  int64   `json:"ready"`
	Events []stamp `json:"events"`
	Error  string  `json:"error,omitempty"`
}

type gate struct {
	mu       sync.Mutex
	seen     map[int]bool
	capacity int
	open     chan struct{}
}

func newGate(n int) *gate {
	return &gate{seen: make(map[int]bool), capacity: n, open: make(chan struct{})}
}

// Finish all response headers in a wave before emitting any content.
func (g *gate) arrive(id int) error {
	g.mu.Lock()
	defer g.mu.Unlock()
	if g.seen[id] {
		return errors.New("duplicate request")
	}
	g.seen[id] = true
	if len(g.seen) == g.capacity {
		close(g.open)
	}
	return nil
}

type fixture struct {
	width  int
	gates  []*gate
	events [][]byte
	gap    time.Duration
	split  bool
	wg     sync.WaitGroup
	mu     sync.Mutex
	rows   []*record
}

func write(w io.Writer, b []byte) error {
	n, err := w.Write(b)
	if err == nil && n != len(b) {
		return io.ErrShortWrite
	}
	return err
}

func (f *fixture) emit(w io.Writer, r *record) error {
	for _, frame := range f.events {
		wait := f.gap
		if f.split {
			wait -= time.Millisecond
		}
		time.Sleep(wait)
		var event stamp
		if f.split {
			event.Prefix = now()
			if err := write(w, frame[:len(frame)/2]); err != nil {
				return err
			}
			frame = frame[len(frame)/2:]
			time.Sleep(time.Millisecond)
		}
		event.Send = now()
		err := write(w, frame)
		event.End = now()
		r.Events = append(r.Events, event)
		if err != nil {
			return err
		}
	}
	return write(w, []byte(trailer))
}

func (f *fixture) ServeHTTP(w http.ResponseWriter, req *http.Request) {
	f.wg.Add(1)
	defer f.wg.Done()
	r := &record{ID: -2, Events: make([]stamp, 0, len(f.events))}
	defer func() {
		f.mu.Lock()
		f.rows = append(f.rows, r)
		f.mu.Unlock()
	}()
	var body struct {
		Model    string
		Messages []struct{ Role, Content string }
		Stream   bool
	}
	if req.Method != "POST" || req.URL.Path != "/v1/chat/completions" ||
		json.NewDecoder(http.MaxBytesReader(w, req.Body, 8192)).Decode(&body) != nil ||
		!body.Stream || body.Model != "fixture" || len(body.Messages) != 1 || body.Messages[0].Role != "user" {
		r.Error = "unexpected request"
		http.Error(w, r.Error, 400)
		return
	}
	label := body.Messages[0].Content
	id, err := strconv.Atoi(strings.TrimPrefix(label, "case-"))
	if err != nil || label != "case-"+strconv.Itoa(id) || id < -1 || id >= (len(f.gates)-1)*f.width {
		r.Error = "invalid case ID"
		http.Error(w, r.Error, 400)
		return
	}
	r.ID = id
	g := f.gates[0]
	if id >= 0 {
		g = f.gates[1+id/f.width]
	}
	conn, _, err := http.NewResponseController(w).Hijack()
	if err != nil {
		r.Error = err.Error()
		return
	}
	defer conn.Close()
	_ = conn.SetWriteDeadline(time.Now().Add(15 * time.Second))
	length := len(f.events)*len(f.events[0]) + len(trailer)
	headers := fmt.Sprintf("HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nContent-Length: %d\r\nConnection: close\r\n\r\n", length)
	if err := write(conn, []byte(headers)); err != nil {
		r.Error = err.Error()
		return
	}
	r.Ready = now()
	if err := g.arrive(id); err != nil {
		r.Error = err.Error()
		return
	}
	select {
	case <-g.open:
		if err := f.emit(conn, r); err != nil {
			r.Error = err.Error()
		}
	case <-time.After(5 * time.Second):
		r.Error = "wave timeout"
	}
}

func main() {
	width := flag.Int("width", 1, "streams per wave")
	waves := flag.Int("waves", 1, "measured waves")
	size := flag.Int("size", 100, "event bytes")
	gap := flag.Int("gap", 5, "target gap in ms")
	split := flag.Bool("split", false, "split each event inside JSON")
	port := flag.Int("port", 27600, "loopback port")
	flag.Parse()
	if *port < 27600 || *port > 27699 || *width < 1 || *width > 2048 || *waves < 1 || *waves > 50 ||
		(*size != 100 && *size != 4096) || (*gap != 5 && *gap != 20 && *gap != 50) {
		log.Fatal("invalid fixture configuration")
	}
	f := &fixture{width: *width, events: frames(*size), gap: time.Duration(*gap) * time.Millisecond, split: *split, gates: []*gate{newGate(1)}}
	for range *waves {
		f.gates = append(f.gates, newGate(*width))
	}
	l, err := net.Listen("tcp4", fmt.Sprintf("127.0.0.1:%d", *port))
	if err != nil {
		log.Fatal(err)
	}
	srv := http.Server{Handler: f, ReadTimeout: 10 * time.Second}
	go func() {
		if err := srv.Serve(l); err != nil && !errors.Is(err, http.ErrServerClosed) {
			log.Fatal(err)
		}
	}()
	fmt.Println("ready")
	_, _ = io.Copy(io.Discard, os.Stdin)
	if err := srv.Shutdown(context.Background()); err != nil {
		log.Fatal(err)
	}
	f.wg.Wait()
	if err := json.NewEncoder(os.Stdout).Encode(f.rows); err != nil {
		log.Fatal(err)
	}
}
