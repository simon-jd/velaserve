package openai

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"os"
	"strings"
	"testing"
	"testing/iotest"
	"time"
)

// The comparison script compiles this same test at each source revision.
// Include exact failure diagnostics, partial observations and the full body.
func TestStreamCorpus(t *testing.T) {
	if os.Getenv("STREAM_CORPUS") != "1" {
		t.Skip("opt in through scripts/compare-streams.sh")
	}
	hash := sha256.New()
	values := []string{`null`, `""`, `"message"`, `"\u0000\r\n"`, `"🦉"`, `"\ud800"`, `"\q"`, `[]`, `true`, `-1`, `{"a":1}`, `"x","content":null`, `"x","content":""`, `"msg","CONTEnt":1`, `"\u00ff"`, `"` + strings.Repeat("a", 8096) + `"`}
	count := 0
	for _, lhs := range values {
		for _, rhs := range values {
			for _, suffix := range []string{"", "data: [DONE]\n\n", "data: {broken}\n\n", "data: {\"error\":{\"message\":\"busy\"}}\n\n"} {
				for _, discard := range []bool{false, true} {
					start := time.Unix(100, 0).UTC()
					clock := &sequenceClock{times: []time.Time{start.Add(time.Millisecond), start.Add(2 * time.Millisecond), start.Add(3 * time.Millisecond), start.Add(4 * time.Millisecond)}}
					body := "data: {\"usage\":{\"prompt_tokens\":7,\"completion_tokens\":2}}\n\n" +
						fmt.Sprintf("data: {\"choices\":[{\"delta\":{\"content\":%s}},{\"text\":%s}]}\r\n\r\n", lhs, rhs) + suffix
					out, err := ReadStream(iotest.HalfReader(strings.NewReader(body)), StreamOptions{StartedAt: start, Clock: clock, DiscardText: discard})
					if err := json.NewEncoder(hash).Encode([]any{out, fmt.Sprint(err)}); err != nil {
						t.Fatal(err)
					}
					count++
				}
			}
		}
	}
	fmt.Printf("CORPUS %d %x\n", count, hash.Sum(nil))
}
