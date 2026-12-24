"""A fake model provider on loopback: OpenAI-compatible, plus the Ollama, LM Studio and llama.cpp
questions the probe asks, and the Anthropic Messages stream. No real model: it answers from
`FakeLLM`'s fields; `script` gives one answer per round of a turn."""

import asyncio
import json
from dataclasses import dataclass, field

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse


@dataclass
class FakeLLM:
    models: list[str] = field(default_factory=lambda: ["fake-small", "fake-big"])
    tools: dict[str, bool] = field(default_factory=dict)  # model to "has native tools"
    context: dict[str, int] = field(default_factory=dict)  # model to its context size
    vision: dict[str, bool] = field(default_factory=dict)  # model to "can look at pictures"
    key: str | None = None  # when set, calls must carry this bearer key
    models_shape: str = "data"  # "data" or "models" (the list's key)
    reports_usage: bool = True
    fail_chat: bool = False  # chat answers 500
    stall: bool = False  # chat never answers
    redirect_to: str | None = None  # /v1/models answers a redirect there
    reply: str = "Hello from the fake model."
    tool_call: dict | None = None  # {"name":..., "arguments": {...}} for a native tool answer
    # One answer per streamed round, taken in order: {"text": str, "calls": [{"name",
    # "arguments"}], "cut": bool (the stream stops with no end)}, or a function of the request
    # body that returns one (a model that acts on what it read); empty: `reply` every time.
    script: list[dict] = field(default_factory=list)
    loaded: dict[str, int] = field(
        default_factory=dict
    )  # Ollama /api/ps: model -> context in memory
    seen: list[dict] = field(default_factory=list)  # every request: path, auth, host, body

    def app(self) -> FastAPI:
        api, llm = FastAPI(), self

        def note(request: Request, body=None) -> None:
            llm.seen.append({"path": request.url.path, "auth": request.headers.get("authorization"),
                             "host": request.headers.get("host"), "body": body})  # fmt: skip
            said = request.headers.get("authorization") or request.headers.get("x-api-key")
            if llm.key is not None and said not in (f"Bearer {llm.key}", llm.key):
                raise HTTPException(401, "bad key")

        def next_round(body: dict) -> dict:
            turn = llm.script.pop(0) if llm.script else {"text": llm.reply}
            return turn(body) if callable(turn) else turn

        @api.get("/v1/models")
        async def models(request: Request):
            note(request)
            if llm.redirect_to:
                return RedirectResponse(llm.redirect_to, status_code=302)
            rows = [{"id": m, "object": "model"} for m in llm.models]
            return {llm.models_shape: rows}

        @api.post("/api/show")
        async def show(request: Request):
            body = await request.json()
            note(request, body)
            name = body["model"]
            return {
                "capabilities": [
                    "completion",
                    *(["tools"] if llm.tools.get(name) else []),
                    *(["vision"] if llm.vision.get(name) else []),
                ],
                "model_info": {"llama.context_length": llm.context.get(name, 4096)},
            }

        @api.get("/api/ps")
        async def running(request: Request):
            note(request)
            return {"models": [{"model": m, "context_length": n} for m, n in llm.loaded.items()]}

        @api.get("/api/v1/models")
        async def lmstudio(request: Request):
            note(request)
            return {"models": [{"type": "llm", "key": m, "max_context_length": llm.context.get(m, 8192),
                                "loaded_instances": [{"id": f"{m}:1", "config": {"context_length": llm.loaded[m]}}]
                                if m in llm.loaded else [],
                                "capabilities": {"trained_for_tool_use": llm.tools.get(m, False)}}
                               for m in llm.models]}  # fmt: skip

        @api.get("/props")
        async def props(request: Request):
            note(request)
            return {"default_generation_settings": {"n_ctx": 16384},
                    "chat_template_caps": {"supports_tools": True}}  # fmt: skip

        @api.post("/v1/chat/completions")
        async def chat(request: Request):
            body = await request.json()
            note(request, body)
            if llm.stall:
                await asyncio.sleep(3600)
            if llm.fail_chat:
                return JSONResponse({"error": "boom"}, status_code=500)
            usage = {"prompt_tokens": 12, "completion_tokens": 7} if llm.reports_usage else None
            message: dict = {"role": "assistant", "content": llm.reply}
            if llm.tool_call:
                message["tool_calls"] = [{"id": "call_1", "type": "function", "function": {
                    "name": llm.tool_call["name"],
                    "arguments": json.dumps(llm.tool_call["arguments"])}}]  # fmt: skip
            if not body.get("stream"):
                answer = {"choices": [{"message": message, "finish_reason": "stop"}]}
                return {**answer, **({"usage": usage} if usage else {})}

            turn = next_round(body)

            async def stream():
                await asyncio.sleep(turn.get("delay", 0))
                if turn.get("error"):  # an OpenAI-style server that fails mid-stream
                    yield f"data: {json.dumps({'error': {'message': 'boom'}})}\n\n"
                    yield "data: [DONE]\n\n"
                    return
                if turn.get("big"):  # one line past the reader's limit
                    yield "data: " + "x" * 300_000 + "\n\n"
                for word in (turn.get("text") or "").split(" "):
                    if word:
                        chunk = {"choices": [{"delta": {"content": word + " "}}]}
                        yield f"data: {json.dumps(chunk)}\n\n"
                for i, call in enumerate(turn.get("calls") or []):
                    args = json.dumps(call["arguments"])
                    half = len(args) // 2  # arguments arrive in pieces, as real models send them
                    first = {
                        "index": i,
                        "id": f"call_{i}",
                        "type": "function",
                        "function": {"name": call["name"], "arguments": args[:half]},
                    }
                    rest = {"index": i, "function": {"arguments": args[half:]}}
                    for tc in (first, rest):
                        if turn.get("no_index"):  # Gemini's endpoint: whole calls, no index
                            tc = {k: v for k, v in tc.items() if k != "index"}
                            if tc is rest or "id" not in tc:
                                tc.pop("id", None)
                        yield f"data: {json.dumps({'choices': [{'delta': {'tool_calls': [tc]}}]})}\n\n"
                if turn.get("cut"):
                    return
                end = {"choices": [{"delta": {}, "finish_reason": turn.get("finish", "stop")}]}
                yield f"data: {json.dumps({**end, **({'usage': usage} if usage else {})})}\n\n"
                yield "data: [DONE]\n\n"

            return StreamingResponse(stream(), media_type="text/event-stream")

        @api.post("/v1/messages")
        async def messages(request: Request):
            body = await request.json()
            note(request, body)
            if llm.fail_chat:
                return JSONResponse({"type": "error"}, status_code=500)
            turn = next_round(body)

            def event(data: dict) -> str:
                return f"event: {data['type']}\ndata: {json.dumps(data)}\n\n"

            async def stream():
                usage = {"input_tokens": 12, "output_tokens": 0} if llm.reports_usage else {}
                yield event({"type": "message_start", "message": {"usage": usage}})
                first = 0
                if turn.get("thinking"):
                    first = 1
                    yield event({"type": "content_block_start", "index": 0,
                                 "content_block": {"type": "thinking", "thinking": "", "signature": ""}})  # fmt: skip
                    for delta in ({"type": "thinking_delta", "thinking": turn["thinking"]},
                                  {"type": "signature_delta", "signature": "sig-1"}):  # fmt: skip
                        yield event({"type": "content_block_delta", "index": 0, "delta": delta})
                    yield event({"type": "content_block_start", "index": 1,
                                 "content_block": {"type": "redacted_thinking", "data": "hidden"}})  # fmt: skip
                    first = 2
                yield event(
                    {
                        "type": "content_block_start",
                        "index": first,
                        "content_block": {"type": "text", "text": ""},
                    }
                )
                for word in (turn.get("text") or "").split(" "):
                    if word:
                        yield event(
                            {
                                "type": "content_block_delta",
                                "index": first,
                                "delta": {"type": "text_delta", "text": word + " "},
                            }
                        )
                for i, call in enumerate(turn.get("calls") or [], start=first + 1):
                    yield event(
                        {
                            "type": "content_block_start",
                            "index": i,
                            "content_block": {
                                "type": "tool_use",
                                "id": f"toolu_{i - first}",
                                "name": call["name"],
                                "input": {},
                            },
                        }
                    )
                    yield event(
                        {
                            "type": "content_block_delta",
                            "index": i,
                            "delta": {
                                "type": "input_json_delta",
                                "partial_json": json.dumps(call["arguments"]),
                            },
                        }
                    )
                if turn.get("cut"):
                    return
                done = {"output_tokens": 7} if llm.reports_usage else {}
                delta = {"stop_reason": turn["finish"]} if turn.get("finish") else {}
                yield event({"type": "message_delta", "delta": delta, "usage": done})
                yield event({"type": "message_stop"})

            return StreamingResponse(stream(), media_type="text/event-stream")

        return api
