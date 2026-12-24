# -*- coding: utf-8 -*-
"""Simulates a Kaggle notebook agent for local testing of the fixed-URL relay.

Usage (from control/):
    uv run python tools/mock_agent.py <agent_token> [--model NAME] [--url WS_URL]

It connects to /agent/ws, registers as ready, sends heartbeats and answers
/v1/models and /v1/chat/completions requests with synthetic mock data.
No Kaggle account or GPU is needed — useful to test failover between accounts.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import time

from websockets.asyncio.client import connect


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("token", help="Per-account agent token (KAGGLE_ACCx_AGENT_TOKEN)")
    ap.add_argument("--url", default=os.environ.get("CONTROL_WS_URL", "ws://127.0.0.1:8787/agent/ws"))
    ap.add_argument("--model", default="uncensored:32k")
    ap.add_argument("--num-ctx", type=int, default=32768)
    ap.add_argument("--name", default="mock")
    ap.add_argument("--delay", type=float, default=0.0, help="Delay before answering chat requests")
    ap.add_argument("--drop-first", action="store_true",
                    help="Close the connection on the first chat request (tests in-flight failover)")
    args = ap.parse_args()

    sep = "&" if "?" in args.url else "?"
    ws_url = args.url + sep + "token=" + args.token

    async with connect(ws_url, ping_interval=20, ping_timeout=20, max_size=None) as ws:
        send_lock = asyncio.Lock()

        async def send(obj: dict) -> None:
            async with send_lock:
                await ws.send(json.dumps(obj, ensure_ascii=False))

        await send({"type": "hello", "model": args.model, "num_ctx": args.num_ctx,
                    "ready": True, "gpu": "mock", "ts": time.time()})
        print(f"[mock:{args.name}] connected", flush=True)

        async def heartbeat() -> None:
            while True:
                await asyncio.sleep(10)
                await send({"type": "heartbeat", "ready": True, "model": args.model,
                            "num_ctx": args.num_ctx, "ts": time.time()})

        dropped = {"done": False}

        async def answer(msg: dict) -> None:
            rid = msg.get("id")
            path = msg.get("path") or ""
            raw_body = base64.b64decode(msg["body"]) if msg.get("body") else b""
            if "/models" not in path and args.drop_first and not dropped["done"]:
                dropped["done"] = True
                print(f"[mock:{args.name}] dropping connection on request to trigger failover", flush=True)
                await ws.close(code=1011, reason="simulated drop")
                return
            if args.delay and "/models" not in path:
                await asyncio.sleep(args.delay)
            if "/models" in path:
                payload = json.dumps({"object": "list", "data": [{"id": args.model, "object": "model"}]}).encode()
                await send({"type": "response_start", "id": rid, "status": 200,
                            "headers": {"content-type": "application/json"}})
                await send({"type": "response_chunk", "id": rid, "data": base64.b64encode(payload).decode()})
                await send({"type": "response_end", "id": rid})
                return
            try:
                req = json.loads(raw_body or b"{}")
            except Exception:
                req = {}
            if req.get("stream"):
                await send({"type": "response_start", "id": rid, "status": 200,
                            "headers": {"content-type": "text/event-stream"}})
                for i in range(4):
                    chunk = ('data: {"id":"mock","choices":[{"index":0,"delta":{"content":"tok%d "}}]}\n\n' % i).encode()
                    await send({"type": "response_chunk", "id": rid, "data": base64.b64encode(chunk).decode()})
                    await asyncio.sleep(0.15)
                await send({"type": "response_chunk", "id": rid, "data": base64.b64encode(b"data: [DONE]\n\n").decode()})
                await send({"type": "response_end", "id": rid})
            else:
                payload = json.dumps({
                    "id": "mock", "object": "chat.completion", "model": args.model,
                    "choices": [{"index": 0, "message": {"role": "assistant",
                                 "content": f"mock reply from {args.model} via {args.name}"},
                                 "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7},
                }).encode()
                await send({"type": "response_start", "id": rid, "status": 200,
                            "headers": {"content-type": "application/json"}})
                await send({"type": "response_chunk", "id": rid, "data": base64.b64encode(payload).decode()})
                await send({"type": "response_end", "id": rid})

        hb = asyncio.create_task(heartbeat())
        tasks: set[asyncio.Task] = set()
        try:
            async for raw in ws:
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                if msg.get("type") == "request":
                    t = asyncio.create_task(answer(msg))
                    tasks.add(t)
                    t.add_done_callback(tasks.discard)
                elif msg.get("type") == "ping":
                    await send({"type": "pong", "id": msg.get("id")})
        finally:
            hb.cancel()
            for t in tasks:
                t.cancel()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
