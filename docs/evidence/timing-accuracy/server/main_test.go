//go:build linux

package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"strings"
	"testing"
)

func TestScript(t *testing.T) {
	for _, size := range []int{100, 4096} {
		events := frames(size)
		if len(events) != 8 {
			t.Fatal("event count")
		}
		for i, b := range events {
			if len(b) != size || !bytes.HasPrefix(b, []byte("data: ")) || !bytes.HasSuffix(b, []byte("\n\n")) || json.Valid(b[6:size/2]) {
				t.Fatal("framing or complete first fragment")
			}
			var frame struct {
				Choices []struct{ Delta struct{ Content string } }
			}
			if json.Unmarshal(b[6:], &frame) != nil || len(frame.Choices) != 1 || frame.Choices[0].Delta.Content != tokens[i:i+1] {
				t.Fatal("content")
			}
		}
		for _, split := range []bool{false, true} {
			w := &writer{}
			r := &record{}
			f := fixture{events: events, split: split}
			if err := f.emit(w, r); err != nil {
				t.Fatal(err)
			}
			wantWrites := 9
			if split {
				wantWrites = 17
			}
			if w.writes != wantWrites || len(r.Events) != 8 || w.String() != string(bytes.Join(events, nil))+trailer || strings.Count(w.String(), "[DONE]") != 1 {
				t.Fatal("incomplete script")
			}
			for _, s := range r.Events {
				if s.Send <= 0 || s.End < s.Send || (s.Prefix != 0) != split || s.Prefix > s.Send {
					t.Fatal("bad write stamps")
				}
			}
		}
	}
}

type writer struct {
	bytes.Buffer
	writes int
}

func (w *writer) Write(b []byte) (int, error) {
	w.writes++
	return w.Buffer.Write(b)
}

func TestGateAndErrors(t *testing.T) {
	g := newGate(2)
	if g.arrive(1) != nil || g.arrive(1) == nil {
		t.Fatal("duplicate")
	}
	select {
	case <-g.open:
		t.Fatal("early open")
	default:
	}
	if g.arrive(0) != nil {
		t.Fatal("missing member")
	}
	select {
	case <-g.open:
	default:
		t.Fatal("gate closed")
	}
	f := fixture{events: frames(100)}
	r := &record{}
	if err := f.emit(shortWriter{}, r); !errors.Is(err, io.ErrShortWrite) || len(r.Events) != 1 {
		t.Fatal("short write lost")
	}
}

type shortWriter struct{}

func (shortWriter) Write([]byte) (int, error) { return 0, nil }
