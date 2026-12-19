// Command streamperf replays HTTP and in-memory OpenAI event streams through
// the actual measurement parser. Stream generation is outside all timers.
package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"math"
	"net/http"
	"net/http/httptest"
	"os"
	"runtime"
	"runtime/pprof"
	"slices"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/simon-jd/velaserve/internal/openai"
)

const concurrency = 32
const streams = 16384
const frames = 256

type sample struct {
	body []byte
	cuts []int
}

func input(id, size int) sample {
	var b bytes.Buffer
	var cuts []int
	fmt.Fprintf(&b, ": heartbeat\n\ndata: {\"choices\":[{\"delta\":{\"role\":\"assistant\"}}]}\n\n")
	for i := 0; i < frames; i++ {
		phrase := []string{"execution", " 東京", " step", " \nitem", "correct", " data", "42", "!"}[(i+id)%8]
		if size > 0 {
			phrase = strings.Repeat("The next request arrives at the remote server. ", size/47+1)[:size-8] + fmt.Sprintf("%08d", id*frames+i)
		}
		raw, err := json.Marshal(phrase)
		if err != nil {
			panic(err)
		}
		fmt.Fprintf(&b, "data: {\"id\":\"chatcmpl-%04d\",\"object\":\"chat.completion.chunk\",\"created\":1770000000,\"model\":\"chat\",\"choices\":[{\"index\":0,\"delta\":{\"content\":%s},\"finish_reason\":null}]}\r\n\r\n", id, raw)
		if i%16 == 0 {
			cuts = append(cuts, b.Len())
		}
	}
	fmt.Fprintf(&b, "data: {\"choices\":[],\"usage\":{\"prompt_tokens\":%d,\"completion_tokens\":256,\"prompt_tokens_details\":{\"cached_tokens\":256}}}\n\ndata: [DONE]\n\n", 1024+id)
	return sample{body: b.Bytes(), cuts: append(cuts, b.Len())}
}

type latency struct{ elapsed, ttft int64 }

func quantiles(ns []int64) []float64 {
	slices.Sort(ns)
	var out []float64
	for _, p := range []float64{.5, .95, .99, .999} {
		out = append(out, float64(ns[int(math.Ceil(float64(len(ns))*p))-1])/1e6)
	}
	return out
}
func main() {
	mode := flag.String("mode", "http", "http, memory or large")
	profile := flag.String("cpu", "", "optional CPU profile")
	sha := flag.String("sha", "", "source revision")
	flag.Parse()
	size := 0
	switch *mode {
	case "http", "memory":
	case "large":
		size = 4096
	default:
		panic("unsupported mode")
	}
	samples := make([]sample, concurrency)
	digest := sha256.New()
	for i := range samples {
		samples[i] = input(i, size)
		digest.Write(samples[i].body)
	}
	var endpoint string
	client := &http.Client{Transport: &http.Transport{MaxIdleConns: concurrency, MaxIdleConnsPerHost: concurrency}, Timeout: 30 * time.Second}
	if *mode == "http" {
		server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			id, err := strconv.Atoi(r.URL.Path[1:])
			if err != nil || id < 0 || id >= len(samples) {
				http.Error(w, "sample", 400)
				return
			}
			w.Header().Set("Content-Type", "text/event-stream")
			s := samples[id]
			offset := 0
			for _, end := range s.cuts {
				if _, err := w.Write(s.body[offset:end]); err != nil {
					return
				}
				w.(http.Flusher).Flush()
				offset = end
			}
		}))
		defer server.Close()
		endpoint = server.URL
		defer client.CloseIdleConnections()
	}
	run := func(n int) []latency {
		results := make([]latency, n)
		var group sync.WaitGroup
		start := make(chan struct{})
		for worker := 0; worker < concurrency; worker++ {
			group.Add(1)
			go func() {
				defer group.Done()
				<-start
				for k := worker; k < n; k += concurrency {
					id := (k + k/concurrency) % len(samples)
					begin := time.Now()
					var r io.Reader
					var resp *http.Response
					if endpoint != "" {
						var err error
						resp, err = client.Get(endpoint + "/" + strconv.Itoa(id))
						if err != nil {
							panic(err)
						}
						if resp.StatusCode != 200 {
							panic(resp.StatusCode)
						}
						r = resp.Body
					} else {
						r = bytes.NewReader(samples[id].body)
					}
					got, err := openai.ReadStream(r, openai.StreamOptions{StartedAt: begin, DiscardText: true})
					if resp != nil {
						if _, e := io.Copy(io.Discard, r); e != nil {
							panic(e)
						}
						if e := resp.Body.Close(); e != nil {
							panic(e)
						}
					}
					if err != nil || got.Text != "" || got.PromptTokens != uint64(1024+id) || got.OutputTokens != frames || got.CachedTokens == nil || *got.CachedTokens != 256 || got.FirstTokenAt == nil || got.CompletedAt.IsZero() || got.TTFT < 0 || got.Latency < got.TTFT {
						panic(fmt.Sprintf("invalid stream %d %+v %v", id, got, err))
					}
					results[k] = latency{time.Since(begin).Nanoseconds(), got.TTFT.Nanoseconds()}
				}
			}()
		}
		close(start)
		group.Wait()
		return results
	}
	run(concurrency * 4)
	runtime.GC()
	var f *os.File
	if *profile != "" {
		var err error
		f, err = os.Create(*profile)
		if err != nil {
			panic(err)
		}
		if err := pprof.StartCPUProfile(f); err != nil {
			panic(err)
		}
	}
	var a, b runtime.MemStats
	runtime.ReadMemStats(&a)
	begin := time.Now()
	l := run(streams)
	wall := time.Since(begin).Seconds()
	runtime.ReadMemStats(&b)
	if f != nil {
		pprof.StopCPUProfile()
		if err := f.Close(); err != nil {
			panic(err)
		}
	}
	if *profile != "" {
		runtime.GC()
		mem, err := os.Create(*profile + ".alloc")
		if err != nil {
			panic(err)
		}
		if err = pprof.Lookup("allocs").WriteTo(mem, 0); err != nil {
			panic(err)
		}
		if err = mem.Close(); err != nil {
			panic(err)
		}
	}
	run(concurrency * 2)
	times, ttfts := make([]int64, streams), make([]int64, streams)
	for i, v := range l {
		times[i] = v.elapsed
		ttfts[i] = v.ttft
	}
	err := json.NewEncoder(os.Stdout).Encode(map[string]any{
		"mode": *mode, "sha": *sha, "profile": f != nil, "dataset_sha256": fmt.Sprintf("%x", digest.Sum(nil)),
		"go": runtime.Version(), "os": runtime.GOOS, "arch": runtime.GOARCH, "procs": runtime.GOMAXPROCS(0),
		"clients": concurrency, "streams": streams, "frames": frames, "ms": quantiles(times), "ttft_ms": quantiles(ttfts),
		"seconds": wall, "streams_per_s": streams / wall, "alloc_bytes_per_stream": float64(b.TotalAlloc-a.TotalAlloc) / streams,
		"allocations_per_stream": float64(b.Mallocs-a.Mallocs) / streams, "gc_cycles": b.NumGC - a.NumGC, "gc_pause_ms": float64(b.PauseTotalNs-a.PauseTotalNs) / 1e6,
	})
	if err != nil {
		panic(err)
	}
}
