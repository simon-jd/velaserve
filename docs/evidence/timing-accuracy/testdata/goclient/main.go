// Built only with the two observation hooks in prepare.py.
package main

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/simon-jd/velaserve/internal/bench"
	"github.com/simon-jd/velaserve/internal/evidence"
	"golang.org/x/sys/unix"
)

func clock(which int32) int64 {
	var ts unix.Timespec
	if err := unix.ClockGettime(which, &ts); err != nil {
		panic(err)
	}
	return ts.Nano()
}

// The benchmark stores UTC instants. Sample their offset from Linux monotonic
// time outside the measured wave. Keep the tightest bracket.
func calibrate() (int64, int64) {
	var offset int64
	best := int64(1 << 62)
	for range 32 {
		a := clock(unix.CLOCK_MONOTONIC)
		wall := time.Now().UnixNano()
		b := clock(unix.CLOCK_MONOTONIC)
		if b-a < best {
			best = b - a
			offset = a + best/2 - wall
		}
	}
	return offset, best
}

type row struct {
	ID     int       `json:"id"`
	Start  int64     `json:"start"`
	TTFT   float64   `json:"ttft"`
	ITL    []float64 `json:"itl"`
	Tokens uint64    `json:"tokens"`
	Text   string    `json:"text"`
	Error  string    `json:"error"`
}

func request(h *http.Client, url string, id int, offset int64) row {
	out := row{ID: id, ITL: make([]float64, 0, 7)}
	var prev time.Time
	var text strings.Builder
	client := bench.Client{Endpoint: url, HTTPClient: h, Observe: func(at time.Time, content string) {
		if !prev.IsZero() {
			out.ITL = append(out.ITL, at.Sub(prev).Seconds())
		}
		prev = at
		text.WriteString(content)
	}}
	group, err := client.RunGroup(context.Background(), bench.GroupRequest{
		RunID: "timing", Arm: evidence.ArmLoadAwareP2P, Model: "fixture",
		CommonPrefix: "case-", Suffixes: []string{strconv.Itoa(id)}, MaxTokens: 8, MaxWidth: 1, Timeout: 15 * time.Second,
		Cell: evidence.BenchmarkCell{
			Repetition: 1, PrefixRegime: "fixture", PrefixTokens: 1, OutputRegime: "short", MaxTokens: 8,
			LoadRegime: evidence.LoadModerate, CacheState: "cold", Transport: "tcp", EPPReplicas: 1,
		},
	})
	if err != nil {
		out.Error = err.Error()
		return out
	}
	c := group.Children[0]
	if c.DispatchedAt != nil {
		out.Start = c.DispatchedAt.UnixNano() + offset
	}
	out.TTFT = c.TTFTSeconds
	out.Tokens = c.OutputTokens
	out.Text = text.String()
	if c.Outcome != evidence.OutcomeSuccess {
		out.Error = "request failed " + c.Failure
	}
	return out
}

func number(n int) int {
	x, err := strconv.Atoi(os.Args[n])
	if err != nil {
		panic(err)
	}
	return x
}

func main() {
	url := fmt.Sprintf("http://127.0.0.1:%d/v1/chat/completions", number(1))
	width, waves, period := number(2), number(3), time.Duration(number(4))*time.Millisecond
	h := &http.Client{Transport: &http.Transport{Proxy: nil, MaxIdleConnsPerHost: width}}
	offset, bound := calibrate()
	rows := make([]row, 1+width*waves)
	rows[0] = request(h, url, -1, offset)
	var wg sync.WaitGroup
	before := clock(unix.CLOCK_PROCESS_CPUTIME_ID)
	base := time.Now()
	for wave := range waves {
		time.Sleep(time.Until(base.Add(time.Duration(wave) * period)))
		for slot := range width {
			id := wave*width + slot
			wg.Go(func() { rows[1+id] = request(h, url, id, offset) })
		}
	}
	wg.Wait()
	cpu := clock(unix.CLOCK_PROCESS_CPUTIME_ID) - before
	final, after := calibrate()
	if err := json.NewEncoder(os.Stdout).Encode(map[string]any{
		"rows": rows, "cpu_ns": cpu, "bracket_ns": max(bound, after), "drift_ns": final - offset,
	}); err != nil {
		panic(err)
	}
}
