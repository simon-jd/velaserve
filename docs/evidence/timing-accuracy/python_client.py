"""Run the pinned bench serve request coroutine without loading a model."""

import asyncio
import json
import os
import sys
import time

import aiohttp

sys.path.insert(0, os.path.join(os.environ["TIMING_DATA"], "chat"))
from endpoint_request_func import ASYNC_REQUEST_FUNCS, RequestFuncInput


async def main(port, width, waves, period):
    if time.get_clock_info("perf_counter").implementation != "clock_gettime(CLOCK_MONOTONIC)":
        raise RuntimeError("requires Linux monotonic perf_counter")

    async def request(i):
        arg = RequestFuncInput(
            prompt="", api_url=f"http://127.0.0.1:{port}/v1/chat/completions",
            prompt_len=1, output_len=8, model="fixture",
            chat_messages=[{"role": "user", "content": f"case-{i}"}],
        )
        out = await ASYNC_REQUEST_FUNCS["openai-chat"](arg, session)
        return {
            "id": i, "start": round(out.start_time * 1e9),
            "ttft": out.ttft, "itl": out.itl, "tokens": out.output_tokens,
            "text": out.generated_text,
            "error": "" if out.success else (out.error or "failed"),
        }

    connector = aiohttp.TCPConnector(
        limit=0, limit_per_host=0, ttl_dns_cache=300, keepalive_timeout=60, ssl=False,
    )
    timeout = aiohttp.ClientTimeout(total=15, ceil_threshold=30)
    async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
        warm = await request(-1)
        tasks = []
        before = time.process_time_ns()
        base = time.monotonic()
        for wave in range(waves):
            if wave:
                await asyncio.sleep(max(0, base + wave * period / 1000 - time.monotonic()))
            for slot in range(width):
                tasks.append(asyncio.create_task(request(wave * width + slot)))
        rows = await asyncio.gather(*tasks)
        cpu = time.process_time_ns() - before
    print(json.dumps({"rows": [warm, *rows], "cpu_ns": cpu}, allow_nan=False))


if __name__ == "__main__":
    os.environ.pop("OPENAI_API_KEY", None)
    asyncio.run(main(*map(int, sys.argv[1:])))
