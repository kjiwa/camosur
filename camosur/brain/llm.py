"""Model port and adapters: Converse proxy (prod), Pydantic AI (multi-provider) and
offline (no model).

`pydantic_ai` is imported lazily so production deployments without it can still run
`ConverseChatModel` over `ProxyClient`.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, NamedTuple, Protocol

if TYPE_CHECKING:
    from camosur.brain.config import Route

LOG = logging.getLogger("brain.llm")
TEMPERATURE = 0.8
# Ollama's OpenAI-compatible API turns thinking off for "none"; a model that reasons by
# default otherwise spends the output limit before it writes a reply.
# https://docs.ollama.com/api/openai-compatibility
OLLAMA_REASONING_EFFORT = "none"
# The model id of a run with no language model.
OFFLINE = "offline"
REASONING = re.compile(r"<thinking>.*?(?:</thinking>|\Z)", re.DOTALL | re.IGNORECASE)
# Bedrock's two stop names, and the one Pydantic AI normalizes every provider to.
FILTERED_STOPS = frozenset(
    {"content_filtered", "guardrail_intervened", "content_filter"}
)
KNOWN_PROVIDERS = frozenset(
    {
        "bedrock",
        "anthropic",
        "azure",
        "openai",
        "openai-chat",
        "ollama",
        "google",
        "google-cloud",
    }
)

# A Bedrock id has a dot or a digit before its first colon; a provider name has neither.
PROVIDER_PREFIX = re.compile(r"[a-z]+(?:-[a-z]+)*")

_model: ChatModel | None = None


class Denied(Exception):
    pass


class Busy(Exception):
    """The model cannot take the call now; the same call may work in a minute."""


BUSY_STATUSES = frozenset({429, 503, 529})
BUSY_CODES = frozenset(
    {"ThrottlingException", "ServiceUnavailableException", "ModelNotReadyException"}
)


class ToolSpec(NamedTuple):
    name: str
    description: str
    schema: dict


class ToolUse(NamedTuple):
    id: str
    name: str
    input: dict


class ToolResult(NamedTuple):
    id: str
    name: str
    text: str
    ok: bool = True


class Turn(NamedTuple):
    role: str
    text: str = ""
    tool_uses: tuple[ToolUse, ...] = ()
    tool_results: tuple[ToolResult, ...] = ()


class Reply(NamedTuple):
    text: str
    input_tokens: int
    output_tokens: int
    stop: str | None
    tool_uses: tuple[ToolUse, ...] = ()
    raw_text: str = ""

    @property
    def filtered(self) -> bool:
        return self.stop in FILTERED_STOPS


def _clean_text(raw_text: str, stop: str | None) -> str:
    if stop in FILTERED_STOPS:
        return ""
    return REASONING.sub("", raw_text)


class ChatModel(Protocol):
    def complete(
        self,
        route: Route,
        system: str,
        messages: Sequence[Turn | dict],
        temperature: float = TEMPERATURE,
        tools: Sequence[ToolSpec] | None = None,
    ) -> Reply: ...


def split_model(model_id: str) -> tuple[str, str]:
    """`(provider, model_name)` for `provider:model_name`; bare IDs default to `bedrock`.
    Raises `ValueError` for a provider that is not supported."""
    prefix, sep, rest = model_id.partition(":")
    if sep and prefix in KNOWN_PROVIDERS:
        return prefix, rest
    if sep and prefix != "arn" and PROVIDER_PREFIX.fullmatch(prefix):
        raise ValueError(
            f"unknown provider {prefix!r} in {model_id!r}; use one of "
            f"{', '.join(sorted(KNOWN_PROVIDERS))}, or openai-chat:MODEL with "
            "OPENAI_BASE_URL for an OpenAI-compatible endpoint"
        )
    return "bedrock", model_id


def use(target) -> None:
    """Installs a `ChatModel` or wraps a raw Bedrock `converse` client."""
    global _model
    if target is None:
        _model = None
    elif hasattr(target, "complete"):
        _model = target
    else:
        _model = ConverseChatModel(target)


def converse(
    route: Route,
    system: str,
    messages: Sequence[Turn | dict],
    temperature: float = TEMPERATURE,
    tools: Sequence[ToolSpec] | None = None,
) -> Reply:
    if _model is None:
        raise RuntimeError("no chat model: call llm.use(...) first")
    try:
        return _model.complete(route, system, messages, temperature, tools)
    except Denied:
        raise
    except Exception as error:
        raised = error.__cause__ if isinstance(error, Busy) else error
        kind, code = type(raised).__name__, _code(raised)
        LOG.warning("converse result=error error=%s%s", kind, code)
        raise


def _code(error: Exception) -> str:
    code = getattr(error, "response", {}).get("Error", {}).get("Code")
    return f" code={code}" if code else ""


class OfflineChatModel:
    """Answers every call with nothing. Callers check `Config.offline` first; this is what
    one that did not gets: no line, no verdict of yes and no spend."""

    def complete(
        self,
        route: Route,
        system: str,
        messages: Sequence[Turn | dict],
        temperature: float = TEMPERATURE,
        tools: Sequence[ToolSpec] | None = None,
    ) -> Reply:
        return Reply(text="", input_tokens=0, output_tokens=0, stop=OFFLINE)


class ConverseChatModel:
    """Runs Bedrock Converse directly over a boto3 client or `ProxyClient`."""

    def __init__(self, client) -> None:
        self.client = client

    def complete(
        self,
        route: Route,
        system: str,
        messages: Sequence[Turn | dict],
        temperature: float = TEMPERATURE,
        tools: Sequence[ToolSpec] | None = None,
    ) -> Reply:
        provider, model_id = split_model(route.model_id)
        if provider != "bedrock":
            raise ValueError(
                f"ConverseChatModel supports bedrock routes only, got {provider!r}"
            )
        request: dict[str, Any] = {
            "modelId": model_id,
            "system": [{"text": system}],
            "messages": [_converse_message(m) for m in messages],
            "inferenceConfig": {
                "maxTokens": route.max_output_tokens,
                "temperature": temperature,
            },
        }
        if tools:
            request["toolConfig"] = {"tools": [_converse_tool(t) for t in tools]}
        try:
            response = self.client.converse(**request)
        except Exception as error:
            from botocore.exceptions import ClientError

            code = (
                error.response["Error"]["Code"]
                if isinstance(error, ClientError)
                else ""
            )
            if code.startswith("AccessDenied"):
                raise Denied from error
            if code in BUSY_CODES:
                raise Busy from error
            raise
        blocks = response["output"]["message"]["content"]
        usage = response.get("usage", {})
        raw_text = "".join(block.get("text", "") for block in blocks)
        tool_uses = tuple(
            ToolUse(
                block["toolUse"]["toolUseId"],
                block["toolUse"]["name"],
                block["toolUse"]["input"],
            )
            for block in blocks
            if "toolUse" in block
        )
        stop = response.get("stopReason")
        return Reply(
            text=_clean_text(raw_text, stop),
            input_tokens=usage.get("inputTokens", 0),
            output_tokens=usage.get("outputTokens", 0),
            stop=stop,
            tool_uses=tool_uses,
            raw_text=raw_text,
        )


def _converse_message(message: Turn | dict) -> dict:
    if isinstance(message, dict):
        content = message["content"]
        return {
            "role": message["role"],
            "content": [{"text": content}] if isinstance(content, str) else content,
        }
    blocks: list[dict[str, Any]] = []
    for result in message.tool_results:
        blocks.append(
            {
                "toolResult": {
                    "toolUseId": result.id,
                    "content": [{"text": result.text}],
                    "status": "success" if result.ok else "error",
                }
            }
        )
    # Converse refuses a blank text block, and a model may pad a tool call with newlines.
    if message.text.strip():
        blocks.append({"text": message.text})
    for call in message.tool_uses:
        blocks.append(
            {
                "toolUse": {
                    "toolUseId": call.id,
                    "name": call.name,
                    "input": call.input,
                }
            }
        )
    return {"role": message.role, "content": blocks}


def _converse_tool(spec: ToolSpec) -> dict:
    entry: dict[str, Any] = {
        "name": spec.name,
        "inputSchema": {"json": spec.schema},
    }
    if spec.description:
        entry["description"] = spec.description
    return {"toolSpec": entry}


class PydanticAIChatModel:
    """Multi-provider adapter backed by `pydantic_ai.direct.model_request_sync`."""

    def __init__(
        self,
        bedrock_region: str = "",
        retries: int = 0,
        providers: Mapping[str, Any] | None = None,
    ) -> None:
        self.bedrock_region = bedrock_region
        self.retries = retries
        self._providers = dict(providers or {})

    def complete(
        self,
        route: Route,
        system: str,
        messages: Sequence[Turn | dict],
        temperature: float = TEMPERATURE,
        tools: Sequence[ToolSpec] | None = None,
    ) -> Reply:
        from pydantic_ai import TextPart, ToolCallPart
        from pydantic_ai.direct import model_request_sync
        from pydantic_ai.exceptions import (
            ModelAPIError,
            ModelAuthenticationError,
            ModelConnectionError,
            ModelUnavailableError,
        )
        from pydantic_ai.settings import ModelSettings

        provider, name = split_model(route.model_id)
        model = self._build_model(provider, name)
        pydantic_messages = _to_pydantic_messages(system, messages)
        params = _to_tool_params(tools)
        settings = ModelSettings(
            max_tokens=route.max_output_tokens, temperature=temperature
        )
        if provider == "ollama":
            settings["openai_reasoning_effort"] = OLLAMA_REASONING_EFFORT
        try:
            response = model_request_sync(
                model,
                pydantic_messages,
                model_settings=settings,
                model_request_parameters=params,
            )
        except ModelAuthenticationError as error:
            raise Denied from error
        except ModelAPIError as error:
            if (
                isinstance(error, (ModelConnectionError, ModelUnavailableError))
                or getattr(error, "status_code", None) in BUSY_STATUSES
            ):
                raise Busy from error
            raise
        raw_text = "".join(
            part.content for part in response.parts if isinstance(part, TextPart)
        )
        tool_uses = tuple(
            ToolUse(part.tool_call_id, part.tool_name, part.args_as_dict())
            for part in response.parts
            if isinstance(part, ToolCallPart)
        )
        stop = (response.provider_details or {}).get(
            "finish_reason"
        ) or response.finish_reason
        if response.finish_reason == "content_filter":
            stop = "content_filter"
        return Reply(
            text=_clean_text(raw_text, stop),
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            stop=stop,
            tool_uses=tool_uses,
            raw_text=raw_text,
        )

    def _build_model(self, provider: str, model_name: str):
        from pydantic_ai.models import infer_model

        if provider in self._providers:
            factory: Callable[[str], Any] = lambda name: self._providers[name]  # noqa: E731
            return infer_model(f"{provider}:{model_name}", provider_factory=factory)
        if provider == "bedrock":
            from pydantic_ai.models.bedrock import BedrockConverseModel
            from pydantic_ai.providers.bedrock import BedrockProvider

            if self.retries > 0:
                import boto3
                from botocore.config import Config

                client = boto3.client(
                    "bedrock-runtime",
                    region_name=self.bedrock_region or None,
                    config=Config(
                        retries={"mode": "adaptive", "max_attempts": self.retries}
                    ),
                )
                return BedrockConverseModel(
                    model_name, provider=BedrockProvider(bedrock_client=client)
                )
            return BedrockConverseModel(
                model_name,
                provider=BedrockProvider(region_name=self.bedrock_region or None),
            )
        if provider == "ollama":
            from pydantic_ai.providers.ollama import OllamaProvider

            from camosur.brain.detect import ollama_base_url

            base_url = ollama_base_url()
            return infer_model(
                f"ollama:{model_name}",
                provider_factory=lambda _: OllamaProvider(base_url=base_url),
            )
        return infer_model(f"{provider}:{model_name}")


def _to_pydantic_messages(system: str, messages: Sequence[Turn | dict]) -> list:
    from pydantic_ai import (
        ModelRequest,
        ModelResponse,
        SystemPromptPart,
        TextPart,
        ToolCallPart,
        ToolReturnPart,
        UserPromptPart,
    )

    out: list = []
    need_system = bool(system)
    for message in messages:
        if isinstance(message, dict):
            role = message["role"]
            content = message["content"]
            text = content if isinstance(content, str) else str(content)
            if role == "user":
                parts: list = [SystemPromptPart(system)] if need_system else []
                need_system = False
                parts.append(UserPromptPart(text))
                out.append(ModelRequest(parts=parts))
            else:
                out.append(ModelResponse(parts=[TextPart(text)]))
            continue

        if message.role == "user":
            parts = [SystemPromptPart(system)] if need_system else []
            need_system = False
            for result in message.tool_results:
                parts.append(
                    ToolReturnPart(
                        tool_name=result.name,
                        content=result.text,
                        tool_call_id=result.id,
                        outcome="success" if result.ok else "failed",
                    )
                )
            if message.text:
                parts.append(UserPromptPart(message.text))
            out.append(ModelRequest(parts=parts))
        else:
            resp_parts: list = []
            if message.text:
                resp_parts.append(TextPart(message.text))
            for call in message.tool_uses:
                resp_parts.append(
                    ToolCallPart(
                        tool_name=call.name, args=call.input, tool_call_id=call.id
                    )
                )
            out.append(ModelResponse(parts=resp_parts))

    if need_system:
        out.insert(0, ModelRequest(parts=[SystemPromptPart(system)]))
    return out


def _to_tool_params(tools: Sequence[ToolSpec] | None):
    if not tools:
        return None
    from pydantic_ai.models import ModelRequestParameters
    from pydantic_ai.tools import ToolDefinition

    return ModelRequestParameters(
        function_tools=[
            ToolDefinition(
                name=t.name,
                description=t.description,
                parameters_json_schema=t.schema,
            )
            for t in tools
        ]
    )
