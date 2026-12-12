// Compiled against the pinned chat backend by prepare.py.
mod backends;
mod error {
    pub type Result<T> = std::result::Result<T, std::convert::Infallible>;
}

use std::sync::OnceLock;
use std::time::{Duration, Instant};

use backends::{RequestFuncInput, RequestFuncOutput, openai_chat::OpenAIChatBackend};
use serde_json::json;

#[global_allocator]
static GLOBAL: mimalloc::MiMalloc = mimalloc::MiMalloc;

fn clock(which: libc::clockid_t) -> i64 {
    let mut ts = libc::timespec { tv_sec: 0, tv_nsec: 0 };
    // SAFETY: ts points to a writable timespec for this call.
    assert_eq!(unsafe { libc::clock_gettime(which, &mut ts) }, 0);
    ts.tv_sec * 1_000_000_000 + ts.tv_nsec
}

static EPOCH: OnceLock<(Instant, i64)> = OnceLock::new();

fn calibrate() -> (i64, Instant, i64) {
    (0..32).map(|_| {
        let a = clock(libc::CLOCK_MONOTONIC);
        let at = Instant::now();
        let b = clock(libc::CLOCK_MONOTONIC);
        (b - a, at, a + (b - a) / 2)
    }).min_by_key(|item| item.0).unwrap()
}

fn monotonic_ns(at: Instant) -> i64 {
    let (base, ns) = *EPOCH.get().unwrap();
    ns + at.duration_since(base).as_nanos() as i64
}

async fn request(port: i32, client: reqwest::Client, id: i32) -> (i32, RequestFuncOutput) {
    let input = RequestFuncInput {
        api_url: format!("http://127.0.0.1:{port}/v1/chat/completions"),
        model: "fixture".to_string(),
        prompt_len: 1,
        output_len: 8,
        messages: Some(json!([{"role":"user", "content":format!("case-{id}")}])),
        ..Default::default()
    };
    let out = OpenAIChatBackend.send_request(&input, &client).await.unwrap();
    (id, out)
}

#[tokio::main]
async fn main() {
    let args: Vec<i32> = std::env::args().skip(1).map(|s| s.parse().unwrap()).collect();
    let [port, width, waves, period] = args[..] else { panic!("expected four arguments") };
    let client = reqwest::Client::builder()
        .pool_max_idle_per_host((width as usize).max(256))
        .timeout(Duration::from_secs(15))
        .tcp_keepalive(Duration::from_secs(60))
        .tcp_nodelay(true)
        .http1_only()
        .no_proxy()
        .build().unwrap();

    let (bound, at, ns) = calibrate();
    EPOCH.set((at, ns)).unwrap();
    let mut outputs = vec![request(port, client.clone(), -1).await];
    let mut tasks = Vec::new();
    let before = clock(libc::CLOCK_PROCESS_CPUTIME_ID);
    let base = tokio::time::Instant::now();
    for wave in 0..waves {
        if wave != 0 {
            tokio::time::sleep_until(base + Duration::from_millis((wave * period) as u64)).await;
        }
        for slot in 0..width {
            tasks.push(tokio::spawn(request(port, client.clone(), wave * width + slot)));
        }
    }
    for task in tasks {
        outputs.push(task.await.unwrap());
    }
    let cpu = clock(libc::CLOCK_PROCESS_CPUTIME_ID) - before;
    let (after, end, now) = calibrate();
    let rows: Vec<_> = outputs.into_iter().map(|(id, out)| {
        let error = if out.success { String::new() } else { format!("request failed {}", out.error) };
        json!({
            "id": id, "start": (out.start_time * 1e9).round() as i64,
            "ttft": out.ttft, "itl": out.itl, "tokens": out.output_tokens,
            "text": out.generated_text, "error": error
        })
    }).collect();
    println!("{}", json!({
        "rows":rows, "cpu_ns":cpu, "bracket_ns":bound.max(after),
        "drift_ns":now - monotonic_ns(end)
    }));
}
