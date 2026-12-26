"""One round with a model (spec D5, D7): the OpenAI chat completions stream, the Anthropic Messages
adapter, and prompted tools for models without native ones (a fenced block the server parses;
parsing grants nothing, the loop checks every call). Messages stay in the OpenAI form until here.
Every call goes through `Egress`, so a provider address is checked each time."""

import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import aiohttp

from omnikrux.assistant import chatgpt
from omnikrux.assistant.chatgpt import ProviderDown
from omnikrux.assistant.egress import Egress, EgressRefused
from omnikrux.assistant.files import parts_of
from omnikrux.assistant.models import Provider
from omnikrux.assistant.probe import auth, root_of

MAX_ANSWER = 200_000  # characters of one round; past it the round counts as stopped
MAX_TOKENS = 16000  # Anthropic needs a number
FENCE = "```tool"
_FENCE = re.compile(r"```tool[ \t]*\n")  # not "```tool_code"
HOLD = 12  # a fence may be cut anywhere inside its first characters
PROMPTED = (
    "You have tools. To use one, write exactly this and nothing after it, then wait for the "
    'result:\n```tool\n{"name": "<tool name>", "arguments": {<arguments>}}\n```\n'
    "Use one tool at a time. The tools:\n"
)


@dataclass
class Call:
    id: str
    name: str
    args: Any  # None when the model wrote arguments that are not JSON
    raw: str = ""


@dataclass
class Round:
    text: str = ""
    calls: list[Call] = field(default_factory=list)
    tokens: int | None = None  # reported by the provider; None: estimate
    tokens_out: int = 0  # of those, the ones the model wrote (priced apart, X230)
    stopped: bool = False  # the stream ended before the model finished
    raw: list = field(default_factory=list)  # the provider's own blocks, sent back whole next round


def _json_or_none(raw: str) -> Any:
    try:
        return json.loads(raw) if raw.strip() else {}
    except ValueError:
        return None


def as_prompted(messages: list[dict], tools: list[dict]) -> list[dict]:
    """The history for a model without native tools: calls and results as plain text."""
    out = []
    for m in messages:
        if m["role"] == "assistant" and m.get("tool_calls"):
            blocks = "".join(
                f"\n{FENCE}\n" + json.dumps({"name": c["function"]["name"],
                                             "arguments": _json_or_none(c["function"]["arguments"])})
                + "\n```" for c in m["tool_calls"]
            )  # fmt: skip
            out.append({"role": "assistant", "content": (m.get("content") or "") + blocks})
        elif m["role"] == "tool":
            out.append({"role": "user", "content": f"Tool result:\n{m['content']}"})
        else:
            out.append({"role": m["role"], "content": m["content"]})
    if tools:
        listed = "\n".join(json.dumps(t, ensure_ascii=False) for t in tools)
        last_system = max(i for i, m in enumerate(out) if m["role"] == "system")
        out.insert(last_system + 1, {"role": "system", "content": PROMPTED + listed})
    return out


def parse_prompted(text: str) -> tuple[str, list[Call]]:
    """The text before the first tool block, and the calls in the blocks."""
    head, *blocks = _FENCE.split(text)
    calls = []
    for n, block in enumerate(blocks):
        raw = block.split("```", 1)[0].strip()
        parsed = _json_or_none(raw)
        name = parsed.get("name") if isinstance(parsed, dict) else None
        args = parsed.get("arguments", {}) if isinstance(parsed, dict) else None
        calls.append(Call(f"prompted_{n}", name if isinstance(name, str) else "", args, raw))
    return head.rstrip(), calls


class _Held:
    """Passes text on as it streams, but holds back what may be the start of a tool block."""

    def __init__(self, prompted: bool) -> None:
        self.prompted, self.text, self.sent = prompted, "", 0

    def add(self, piece: str) -> str:
        self.text += piece
        if not self.prompted:
            return self._send(len(self.text))
        if found := _FENCE.search(self.text):
            return self._send(found.start())
        return self._send(max(self.sent, len(self.text) - HOLD))

    def end(self) -> str:
        found = _FENCE.search(self.text)
        return self._send(len(self.text) if not self.prompted or not found else found.start())

    def _send(self, upto: int) -> str:
        piece, self.sent = self.text[self.sent : upto], max(self.sent, upto)
        return piece


async def _lines(response):
    try:
        async for raw in response.content:
            yield raw.decode("utf-8", "replace").rstrip("\r\n")
    except (aiohttp.http_exceptions.LineTooLong, ValueError):  # aiohttp's 128 KB line limit
        raise ProviderDown("The provider sent a line too large to read.") from None


def refused(name: str, status: int) -> str:
    """What a provider's error status means, in words, and what to do (the number stays for support)."""
    if status in (401, 403):
        return f"{name} refused the key (HTTP {status}). Check the key in the OmniKrux assistant settings."
    if status == 404:
        return f"{name} does not know this model or address (HTTP 404). Check the provider in the OmniKrux assistant settings."
    if status == 429:
        return f"{name} is busy or over its own limit (HTTP 429). Wait a minute and ask again."
    if status >= 500:
        return f"{name} had an error on its side (HTTP {status}). Try again in a moment."
    return f"{name} answered HTTP {status}."


async def _openai(egress, p, key, model, messages, tools, held, seconds) -> Round:
    body: dict = {"model": model, "messages": messages, "stream": True,
                  "stream_options": {"include_usage": True}}  # fmt: skip
    if tools:
        body["tools"] = [{"type": "function", "function": t} for t in tools]
    out, calls, finished, last_id, cut = Round(), {}, False, "", False
    url = f"{root_of(p.base_url)}/v1/chat/completions"
    async with egress.open("POST", url, on_network=p.on_network, headers=auth(p.kind, key),
                           json=body, seconds=seconds) as r:  # fmt: skip
        if r.status >= 400:
            raise ProviderDown(refused(p.name, r.status))
        async for line in _lines(r):
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                finished = True
                break
            chunk = _json_or_none(data)
            if not isinstance(chunk, dict):
                continue
            if chunk.get("error"):
                raise ProviderDown(f"{p.name} stopped with an error.")
            if isinstance(usage := chunk.get("usage"), dict):
                out.tokens_out = int(usage.get("completion_tokens") or 0)
                out.tokens = int(usage.get("prompt_tokens") or 0) + out.tokens_out
            for choice in chunk.get("choices") or []:
                delta = choice.get("delta") or {}
                if isinstance(delta.get("content"), str) and (piece := held.add(delta["content"])):
                    yield "text", piece
                for tc in delta.get("tool_calls") or []:
                    # no `index` (Gemini, some proxies): a new id opens a new call, none continues
                    at = tc.get("index")
                    if at is None:
                        new = bool(tc.get("id")) and tc["id"] != last_id
                        at = len(calls) if new or not calls else len(calls) - 1
                    last_id = tc.get("id") or last_id
                    slot = calls.setdefault(at, {"id": "", "name": "", "args": ""})
                    fn = tc.get("function") or {}
                    slot["id"] = tc.get("id") or slot["id"]
                    slot["name"] += fn.get("name") or ""
                    slot["args"] += fn.get("arguments") or ""
                if choice.get("finish_reason"):
                    finished, cut = True, cut or choice["finish_reason"] == "length"
            if len(held.text) > MAX_ANSWER:
                break
    out.stopped = not finished or cut  # cut by the token limit is not a finished answer
    out.calls = [Call(c["id"] or f"call_{i}", c["name"], _json_or_none(c["args"]), c["args"])
                 for i, c in sorted(calls.items())]  # fmt: skip
    yield "round", out


def as_anthropic(messages: list[dict]) -> tuple[str, list[dict]]:
    """The system text and the Messages API turns (tool results as the next user turn)."""
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    turns: list[dict] = []
    for m in messages:
        if m["role"] == "system":
            continue
        if m["role"] == "tool":
            block = {
                "type": "tool_result",
                "tool_use_id": m["tool_call_id"],
                "content": m["content"],
            }
            if turns and turns[-1]["role"] == "user" and isinstance(turns[-1]["content"], list):
                turns[-1]["content"].append(block)
            else:
                turns.append({"role": "user", "content": [block]})
        elif m["role"] == "assistant" and m.get("tool_calls"):
            if m.get("_raw"):  # a thinking model's blocks, whole and in the order it wrote them
                turns.append({"role": "assistant", "content": m["_raw"]})
                continue
            content = [{"type": "text", "text": m["content"]}] if m.get("content") else []
            content += [{"type": "tool_use", "id": c["id"], "name": c["function"]["name"],
                         "input": _json_or_none(c["function"]["arguments"]) or {}}
                        for c in m["tool_calls"]]  # fmt: skip
            turns.append({"role": "assistant", "content": content})
        elif isinstance(m["content"], list):  # a person's message with pictures
            text, pics = parts_of(m["content"])
            turns.append({"role": m["role"], "content": [{"type": "text", "text": text or "."}] + [
                {"type": "image", "source": {"type": "base64", "media_type": t, "data": b}}
                for t, b in pics]})  # fmt: skip
        else:
            turns.append({"role": m["role"], "content": m["content"] or "."})
    return system, turns


async def _anthropic(egress, p, key, model, messages, tools, held, seconds) -> Round:
    system, turns = as_anthropic(messages)
    body: dict = {"model": model, "max_tokens": MAX_TOKENS, "system": system, "messages": turns,
                  "stream": True}  # fmt: skip
    if tools:
        body["tools"] = [{"name": t["name"], "description": t["description"],
                          "input_schema": t["parameters"]} for t in tools]  # fmt: skip
    out, blocks, finished, seen, cut = Round(), {}, False, {}, False
    args: dict[int, str] = {}  # a tool call's arguments, which arrive in pieces
    url = f"{root_of(p.base_url)}/v1/messages"
    async with egress.open("POST", url, on_network=p.on_network, headers=auth(p.kind, key),
                           json=body, seconds=seconds) as r:  # fmt: skip
        if r.status >= 400:
            raise ProviderDown(refused(p.name, r.status))
        async for line in _lines(r):
            if not line.startswith("data:"):
                continue
            event = _json_or_none(line[5:].strip())
            if not isinstance(event, dict):
                continue
            kind = event.get("type")
            usage = (event.get("message") or {}).get("usage") or event.get("usage") or {}
            # message_delta repeats the running totals: keep the latest of each
            seen.update({k: int(usage[k]) for k in ("input_tokens", "output_tokens")
                         if usage.get(k) is not None})  # fmt: skip
            if kind == "content_block_start":
                blocks[event.get("index", 0)] = dict(event.get("content_block") or {})
            elif kind == "content_block_delta":
                delta, at = event.get("delta") or {}, event.get("index", 0)
                block, said = blocks.setdefault(at, {}), delta.get("type")
                if said == "text_delta":
                    block["text"] = (block.get("text") or "") + (delta.get("text") or "")
                    if piece := held.add(delta.get("text") or ""):
                        yield "text", piece
                elif said == "thinking_delta":
                    block["thinking"] = (block.get("thinking") or "") + (
                        delta.get("thinking") or ""
                    )
                elif said == "signature_delta":
                    block["signature"] = delta.get("signature") or ""
                elif said == "input_json_delta":
                    args[at] = args.get(at, "") + (delta.get("partial_json") or "")
            elif kind == "message_delta":
                cut = cut or (event.get("delta") or {}).get("stop_reason") == "max_tokens"
            elif kind == "message_stop":
                finished = True
                break
            elif kind == "error":
                raise ProviderDown(f"{p.name} stopped with an error.")
            if len(held.text) > MAX_ANSWER:
                break
    out.stopped, out.tokens = not finished or cut, sum(seen.values()) or None
    out.tokens_out = seen.get("output_tokens", 0)
    uses = [(i, b) for i, b in sorted(blocks.items()) if b.get("type") == "tool_use"]
    out.calls = [Call(b.get("id") or f"call_{i}", b.get("name") or "",
                      _json_or_none(args.get(i, "")), args.get(i, "")) for i, b in uses]  # fmt: skip
    # With thinking on, the API takes the tool results only after every block of the answer, unchanged.
    if uses and any(b.get("type") in ("thinking", "redacted_thinking") for b in blocks.values()):
        out.raw = [
            {**b, "input": _json_or_none(args.get(i, "")) or {}}
            if b.get("type") == "tool_use"
            else b
            for i, b in sorted(blocks.items())
            if b.get("type") != "text"
            or (b.get("text") or "").strip()  # a blank text block is refused
        ]
    yield "round", out


def as_responses(messages: list[dict]) -> tuple[str, list[dict]]:
    """`instructions` and the Responses `input` array (the whole history; nothing is stored)."""
    instructions = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    items: list[dict] = []
    for m in messages:
        if m["role"] == "tool":
            items.append({"type": "function_call_output", "call_id": m["tool_call_id"],
                          "output": m["content"]})  # fmt: skip
        elif m["role"] == "assistant" and m.get("tool_calls"):
            if m.get("_raw"):  # the turn's own output items, reasoning included, in order
                items.extend(m["_raw"])
                continue
            if m.get("content"):
                items.append({"role": "assistant", "content": m["content"]})
            items += [{"type": "function_call", "call_id": c["id"], "name": c["function"]["name"],
                       "arguments": c["function"]["arguments"]} for c in m["tool_calls"]]  # fmt: skip
        elif isinstance(m["content"], list):
            text, pics = parts_of(m["content"])
            items.append({"role": m["role"], "content": [{"type": "input_text", "text": text or "."}]
                          + [{"type": "input_image", "image_url": f"data:{t};base64,{b}"}
                             for t, b in pics]})  # fmt: skip
        elif m["role"] != "system":
            items.append({"role": m["role"], "content": m["content"] or "."})
    return instructions, items


async def _chatgpt(egress, p, key, model, messages, tools, held, seconds) -> Round:
    """The ChatGPT plan: POST /v1/responses, streamed. `key` is the access token."""
    instructions, items = as_responses(messages)
    body: dict = {"model": model, "instructions": instructions, "input": items, "stream": True,
                  "store": False}  # fmt: skip
    if tools:
        body["tools"] = [{"type": "namespace", "name": "omnikrux",
                          "description": "OmniKrux tools",
                          "tools": [{"type": "function", "strict": False, **t} for t in tools]}]  # fmt: skip
    out, done, cut = Round(), False, False
    url = f"{p.base_url.rstrip('/')}/responses"
    async with egress.open("POST", url, on_network=p.on_network, headers=auth(p.kind, key),
                           json=body, seconds=seconds) as r:  # fmt: skip
        if r.status >= 400:
            answer = _json_or_none((await r.content.read(65536)).decode("utf-8", "replace"))
            raise chatgpt.explain(chatgpt.error_code(answer), r.status)
        async for line in _lines(r):
            if not line.startswith("data:"):
                continue
            event = _json_or_none(line[5:].strip())
            if not isinstance(event, dict):
                continue
            kind = event.get("type")
            if kind == "response.output_text.delta" and isinstance(event.get("delta"), str):
                if piece := held.add(event["delta"]):
                    yield "text", piece
            elif kind == "response.output_item.done" and isinstance(event.get("item"), dict):
                out.raw.append(event["item"])
            elif kind == "response.completed":
                usage = (event.get("response") or {}).get("usage") or {}
                total = usage.get("total_tokens") or (
                    int(usage.get("input_tokens") or 0) + int(usage.get("output_tokens") or 0)
                )
                out.tokens = total or None
                out.tokens_out = int(usage.get("output_tokens") or 0)
                done = True
                break
            elif kind == "response.incomplete":
                cut = True
                break
            elif kind in ("response.failed", "error"):
                err = (event.get("response") or {}).get("error") or event.get("error") or event
                raise chatgpt.explain(err.get("code") if isinstance(err, dict) else None)
            if len(held.text) > MAX_ANSWER:
                break
    out.stopped = not done or cut
    out.calls = [Call(i["call_id"], i.get("name") or "", _json_or_none(i.get("arguments") or ""),
                      i.get("arguments") or "")
                 for i in out.raw if i.get("type") == "function_call" and i.get("call_id")]  # fmt: skip
    yield "round", out


async def stream(
    egress: Egress,
    p: Provider,
    key: str | None,
    model: str,
    messages: list[dict],
    tools: list[dict],
    mode: str,
    seconds: float,
) -> AsyncIterator[tuple[str, object]]:
    """One round: ("text", piece) as it arrives, then ("round", Round). `mode`: native,
    prompted or none. Raises ProviderDown when nothing arrived."""
    prompted = mode == "prompted"
    held = _Held(prompted)
    send_tools = tools if mode == "native" else []
    sent = messages if mode == "native" else as_prompted(messages, tools if prompted else [])
    talk = {"anthropic": _anthropic, "chatgpt": _chatgpt}.get(p.kind, _openai)
    out = Round(stopped=True)
    try:
        async for kind, value in talk(egress, p, key, model, sent, send_tools, held, seconds):
            if kind == "text":
                yield kind, value
            else:
                out = value
    except EgressRefused as exc:
        if not held.text:
            raise ProviderDown(f"Can't reach {p.name}: {exc.args[0]}") from None
        out = Round(stopped=True)  # the connection broke mid-answer: what arrived stays
    if piece := held.end():
        yield "text", piece
    out.text = held.text
    if prompted:
        out.text, found = parse_prompted(held.text)
        out.calls = out.calls or found
    yield "round", out
