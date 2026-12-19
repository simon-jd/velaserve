package openai

import (
	"encoding/json"
	"fmt"
	"reflect"
	"strings"
	"testing"
	"time"
)

// The full-text path is the oracle. Failure observations and exact diagnostics
// are part of the API, including the last valid usage before a malformed tail.
func compareModes(t *testing.T, stream string) {
	t.Helper()
	start := time.Unix(100, 0)
	parse := func(discard bool) (StreamResult, string) {
		clock := &sequenceClock{times: []time.Time{start.Add(time.Millisecond), start.Add(2 * time.Millisecond), start.Add(3 * time.Millisecond), start.Add(4 * time.Millisecond)}}
		r, err := ReadStream(strings.NewReader(stream), StreamOptions{Clock: clock, StartedAt: start, DiscardText: discard})
		return r, fmt.Sprint(err)
	}
	want, original := parse(false)
	got, diagnostic := parse(true)
	want.Text = ""
	if !reflect.DeepEqual(got, want) || diagnostic != original {
		t.Fatalf("measurement %+v %q, full %+v %q", got, diagnostic, want, original)
	}
}

func TestPresenceAndFullParsingAgree(t *testing.T) {
	for _, value := range []string{`""`, `null`, `"body"`, `"\ud800"`, `"\u0000"`, `"上游💡"`, `"\n"`, `"\q"`, `3.2`, `[]`, `{"x":1}`, `false`, `"ok","content":null`, `"a","content":""`, `"first","CONTENT":0`, `"sample","Cont\u0065nt":""`, `"x","tool_calls":[{}]`, `"` + strings.Repeat("z", 130000) + `"`} {
		for _, field := range []string{`{"delta":{"content":%s}}`, `{"text":%s}`} {
			event := "data: {\"choices\":[" + fmt.Sprintf(field, value) + "]}\n\n"
			compareModes(t, event+measuredPrefix+"data: [DONE]\n\n")
			compareModes(t, measuredPrefix+event+"data: [DONE]\n\n")
		}
	}
	for _, frame := range []string{`"unknown"`, `{"choices":false}`, `{"choices":[false]}`, `{"choices":[{"delta":4}]}`, `{"error":{"message":"quota"}}`, `{"usage":{"prompt_tokens":"two"}}`, `{"choices":[{"delta":{"content":"x"}}],"choices":[{}]}`, `{"choices":[{"delta":{"content":false}}],"error":{"message":"bad"}}`} {
		compareModes(t, measuredPrefix+"data: "+frame+"\n\ndata: [DONE]\n\n")
	}
}

func FuzzStreamModes(f *testing.F) {
	for _, seed := range []string{measuredPrefix, `{"choices":[{"delta":{"content":"a"}}]}`, `{"choices":[{"text":[]}]}`, `{"usage":{"prompt_tokens":42}}`} {
		f.Add(seed)
	}
	f.Fuzz(func(t *testing.T, s string) {
		compareModes(t, "data: "+s+"\n\n"+measuredPrefix+"data: [DONE]\n\n")
	})
}

func TestMeasurementStoresPresenceOnly(t *testing.T) {
	var f wireFrame[presence]
	payload := []byte(`{"choices":[{"delta":{"content":"` + strings.Repeat("x", 65536) + `"}}]}`)
	if err := json.Unmarshal(payload, &f); err != nil {
		t.Fatal(err)
	}
	if got := f.Choices[0].Delta.Content; got == "" || len(got) > 1 {
		t.Fatal("content copied or missing")
	}
}

type recordingReader struct {
	*strings.Reader
	first int
}

func (r *recordingReader) Read(b []byte) (int, error) {
	if r.first == 0 {
		r.first = len(b)
	}
	return r.Reader.Read(b)
}
func TestMeasurementGrowsFromSmallInitialBuffer(t *testing.T) {
	body := "data: {\"choices\":[{\"delta\":{\"content\":\"" + strings.Repeat("A", 512<<10) + "\"}}]}\n\n" + measuredPrefix + "data: [DONE]\n\n"
	r := &recordingReader{Reader: strings.NewReader(body)}
	got, err := ReadStream(r, StreamOptions{StartedAt: time.Now(), DiscardText: true})
	if err != nil || got.OutputTokens != 2 || got.Text != "" || r.first > 4096 {
		t.Fatalf("first read %d, result %+v, err %v", r.first, got, err)
	}
}
