"""What a provider's models can do (spec D6): list them, then ask the engine what it knows.

`/v1/models` first (every kind answers it), then by the provider's own kind: Ollama
`POST /api/show`, LM Studio `/api/v1/models`, llama.cpp `/props`. Tools are native, prompted or
none; context is a number or None (unknown). The person's override sits on top, in the database."""

from dataclasses import dataclass

from omnikrux.assistant.chatgpt import slugs
from omnikrux.assistant.egress import Egress, EgressRefused

KINDS = ("openai_compatible", "anthropic", "ollama", "lmstudio", "llamacpp")
ANTHROPIC_VERSION = "2023-06-01"
MODEL_LIMIT = 500
ASK_LIMIT = 50  # models asked about one by one (Ollama); the rest keep the guess
PROBE_SECONDS = 60


@dataclass(frozen=True)
class Found:
    id: str
    tools: str  # native, prompted, none
    context: int | None
    pictures: bool | None = None  # can it look at pictures; None: not known


def root_of(base_url: str) -> str:
    """The server's root: a provider address often ends in /v1."""
    base = base_url.strip().rstrip("/")
    return base.removesuffix("/v1")


def auth(kind: str, key: str | None) -> dict[str, str]:
    if kind == "anthropic":  # the Messages API's own headers, also for its model list
        return {"anthropic-version": ANTHROPIC_VERSION, **({"x-api-key": key} if key else {})}
    return {"Authorization": f"Bearer {key}"} if key else {}


def _ids(answer: object) -> list[str]:
    rows = []
    if isinstance(answer, dict):
        rows = answer.get("data") or answer.get("models") or []
    ids = []
    for row in rows if isinstance(rows, list) else []:
        name = row if isinstance(row, str) else None
        if isinstance(row, dict):
            name = row.get("id") or row.get("model") or row.get("name")
        if isinstance(name, str) and name and name not in ids:
            ids.append(name)
    return ids[:MODEL_LIMIT]


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


async def probe(egress: Egress, kind: str, base_url: str, key: str | None, on_network: bool):
    """The models found, or `EgressRefused` with a sentence for the admin."""
    if kind == "chatgpt":  # the plan's own list: `slug` of the rows OpenAI marks "list"
        listed = await egress.get_json(f"{base_url.rstrip('/')}/models", on_network=on_network,
                                       headers=auth(kind, key))  # fmt: skip
        if not (found := slugs(listed)[:MODEL_LIMIT]):
            raise EgressRefused("ChatGPT lists no models for your plan.")
        return [Found(i, "native", None) for i in found]  # pictures: the list does not say
    root, headers = root_of(base_url), auth(kind, key)
    listed = await egress.get_json(f"{root}/v1/models", on_network=on_network, headers=headers)
    ids = _ids(listed)
    if not ids:
        raise EgressRefused("The provider answered but lists no models.")
    extra = await _extra(egress, kind, root, ids, headers, on_network)
    # A plain OpenAI-style server takes tools in the request; an engine we can't ask is prompted.
    guess = "native" if kind in ("openai_compatible", "anthropic") else "prompted"
    # Anthropic's models all see pictures; others only when the engine says so
    return [Found(i, *extra.get(i, (guess, None, kind == "anthropic" or None))) for i in ids]


async def _extra(egress, kind, root, ids, headers, on_network) -> dict[str, tuple]:
    """What the engine says per model; a failed question leaves the guess (never an error)."""
    out: dict[str, tuple] = {}
    try:
        if kind == "ollama":
            for model in ids[:ASK_LIMIT]:
                shown = await egress.json(
                    "POST", f"{root}/api/show", on_network=on_network, headers=headers,
                    body={"model": model},
                )  # fmt: skip
                caps = shown.get("capabilities") if isinstance(shown, dict) else None
                info = shown.get("model_info") if isinstance(shown, dict) else None
                context = next(
                    (
                        n
                        for k, v in (info or {}).items()
                        if k.endswith(".context_length") and (n := _int(v))
                    ),
                    None,
                )
                tools = "native" if isinstance(caps, list) and "tools" in caps else "prompted"
                out[model] = (
                    tools,
                    context,
                    ("vision" in caps) if isinstance(caps, list) else None,
                )
        elif kind == "lmstudio":
            listed = await egress.get_json(
                f"{root}/api/v1/models", on_network=on_network, headers=headers
            )
            for row in listed.get("models", []) if isinstance(listed, dict) else []:
                if not isinstance(row, dict):
                    continue
                loaded = [i for i in row.get("loaded_instances") or [] if isinstance(i, dict)]
                trained = (row.get("capabilities") or {}).get("trained_for_tool_use")
                in_memory = (loaded[0].get("config") or {}) if loaded else {}
                context = _int(in_memory.get("context_length")) or _int(
                    row.get("max_context_length")
                )
                for name in (row.get("key"), *(i.get("id") for i in loaded)):
                    if isinstance(name, str):
                        vision = (row.get("capabilities") or {}).get("vision")
                        out[name] = ("native" if trained else "prompted", context,
                                     vision if isinstance(vision, bool) else None)  # fmt: skip
        elif kind == "llamacpp":
            props = await egress.get_json(f"{root}/props", on_network=on_network, headers=headers)
            if isinstance(props, dict):
                settings = props.get("default_generation_settings") or {}
                caps = props.get("chat_template_caps") or {}
                tools = "native" if caps.get("supports_tools") else "prompted"
                context = _int(settings.get("n_ctx"))
                vision = (props.get("modalities") or {}).get("vision")
                out.update({i: (tools, context, vision if isinstance(vision, bool) else None)
                            for i in ids})  # fmt: skip
    except EgressRefused:
        return {}
    return out


SMALLEST, LARGEST = 8192, 65536  # below: too small for our tools; above: memory spent for nothing


def context_note(loaded: int) -> str | None:
    """One plain sentence about a context length the engine holds in memory, or None when fine."""
    if loaded < SMALLEST:
        return f"Loaded with only {loaded:,} tokens of context, too little for the assistant's tools. Set the context length to 16k."
    if loaded > LARGEST:
        return f"Loaded with {loaded:,} tokens of context, far more than needed. 16k is enough and uses much less memory."
    return None


async def loaded_notes(egress: Egress, kind: str, base_url: str, key: str | None, on_network: bool):
    """Ollama only: a note per model that is loaded now, from `/api/ps`. A failed question gives none."""
    if kind != "ollama":
        return {}
    try:
        ps = await egress.get_json(
            f"{root_of(base_url)}/api/ps", on_network=on_network, headers=auth(kind, key)
        )
    except EgressRefused:
        return {}
    rows = ps.get("models") if isinstance(ps, dict) else None
    out = {}
    for row in rows if isinstance(rows, list) else []:
        n = _int(row.get("context_length")) if isinstance(row, dict) else None
        if n and isinstance(row.get("model"), str) and (note := context_note(n)):
            out[row["model"]] = note
    return out
