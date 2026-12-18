"""A fake model provider on loopback: OpenAI-compatible, plus the Ollama, LM Studio and llama.cpp
questions the probe asks. No real model: it answers from `FakeLLM`'s fields. Later phases extend it
(the turn loop reads `chat`)."""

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
    key: str | None = None  # when set, calls must carry this bearer key
    models_shape: str = "data"  # "data" or "models" (the list's key)
    reports_usage: bool = True
    fail_chat: bool = False  # chat answers 500
    stall: bool = False  # chat never answers
    redirect_to: str | None = None  # /v1/models answers a redirect there
    reply: str = "Hello from the fake model."
    tool_call: dict | None = None  # {"name":..., "arguments": {...}} for a native tool answer
    seen: list[dict] = field(default_factory=list)  # every request: path, auth, host, body

    def app(self) -> FastAPI:
        api, llm = FastAPI(), self

        def note(request: Request, body=None) -> None:
            llm.seen.append({"path": request.url.path, "auth": request.headers.get("authorization"),
                             "host": request.headers.get("host"), "body": body})  # fmt: skip
            if llm.key is not None and request.headers.get("authorization") != f"Bearer {llm.key}":
                raise HTTPException(401, "bad key")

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
                "capabilities": ["completion", *(["tools"] if llm.tools.get(name) else [])],
                "model_info": {"llama.context_length": llm.context.get(name, 4096)},
            }

        @api.get("/api/v1/models")
        async def lmstudio(request: Request):
            note(request)
            return {"data": [{"id": m, "max_context_length": llm.context.get(m, 8192),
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

            async def stream():
                for word in llm.reply.split(" "):
                    chunk = {"choices": [{"delta": {"content": word + " "}}]}
                    yield f"data: {json.dumps(chunk)}\n\n"
                end = {"choices": [{"delta": {}, "finish_reason": "stop"}]}
                yield f"data: {json.dumps({**end, **({'usage': usage} if usage else {})})}\n\n"
                yield "data: [DONE]\n\n"

            return StreamingResponse(stream(), media_type="text/event-stream")

        return api
