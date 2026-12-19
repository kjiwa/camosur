import json
import sys

import httpx2
import pytest
from botocore.exceptions import ClientError

from camosur.brain import llm
from camosur.brain.config import Route

ROUTE = Route("model.a", True, 120, 1.0, 4.0)


class FakeBedrock:
    def __init__(self):
        self.calls = []
        self.error = None
        self.content = [{"text": "hi"}]
        self.stop = "end_turn"

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return {
            "output": {"message": {"content": self.content}},
            "stopReason": self.stop,
            "usage": {"inputTokens": 11, "outputTokens": 2},
        }


class _Events:
    def register_first(self, *args, **kwargs):
        return None


class _ServiceModel:
    def shape_for(self, name):
        return None


class MetaFakeBedrock(FakeBedrock):
    def __init__(self):
        super().__init__()
        self.meta = type(
            "Meta",
            (),
            {
                "endpoint_url": "https://bedrock-runtime.us-west-2.amazonaws.com",
                "events": _Events(),
                "service_model": _ServiceModel(),
            },
        )()


@pytest.fixture
def bedrock(monkeypatch):
    fake = FakeBedrock()
    monkeypatch.setattr(llm, "_model", llm.ConverseChatModel(fake))
    return fake


def test_split_model_defaults_bare_and_bedrock_colons_to_bedrock():
    assert llm.split_model("us.amazon.nova-pro-v1:0") == (
        "bedrock",
        "us.amazon.nova-pro-v1:0",
    )
    assert llm.split_model("bedrock:us.amazon.nova-pro-v1:0") == (
        "bedrock",
        "us.amazon.nova-pro-v1:0",
    )
    assert llm.split_model("arn:aws:bedrock:us-west-2:123:inference-profile/p") == (
        "bedrock",
        "arn:aws:bedrock:us-west-2:123:inference-profile/p",
    )
    assert llm.split_model("anthropic:claude-haiku-4-5") == (
        "anthropic",
        "claude-haiku-4-5",
    )
    assert llm.split_model("openai:gpt-4o-mini") == ("openai", "gpt-4o-mini")
    assert llm.split_model("ollama:llama3.2:3b") == ("ollama", "llama3.2:3b")


def test_split_model_refuses_a_provider_it_does_not_have():
    with pytest.raises(ValueError, match="unknown provider 'groq'.*openai-chat"):
        llm.split_model("groq:llama-3.3-70b")


def test_split_model_knows_the_hosted_clouds():
    assert llm.split_model("azure:gpt-4o") == ("azure", "gpt-4o")
    assert llm.split_model("google:gemini-2.5-flash") == ("google", "gemini-2.5-flash")


def test_request_shape_and_reply(bedrock):
    reply = llm.converse(ROUTE, "sys", [{"role": "user", "content": "yo"}])

    assert reply == llm.Reply("hi", 11, 2, "end_turn", (), "hi")
    (call,) = bedrock.calls
    assert call["modelId"] == "model.a"
    assert call["system"] == [{"text": "sys"}]
    assert call["messages"] == [{"role": "user", "content": [{"text": "yo"}]}]
    assert call["inferenceConfig"] == {
        "maxTokens": 120,
        "temperature": llm.TEMPERATURE,
    }
    assert "toolConfig" not in call


def test_model_and_limits_come_only_from_the_route(bedrock):
    llm.converse(ROUTE, "s", [{"role": "user", "content": "p", "modelId": "other"}])
    assert bedrock.calls[0]["modelId"] == "model.a"
    assert "modelId" not in str(bedrock.calls[0]["messages"])


def test_joins_text_blocks(bedrock):
    bedrock.content = [{"text": "a"}, {"reasoningContent": {}}, {"text": "b"}]
    assert llm.converse(ROUTE, "s", []).text == "ab"


def _error(code):
    return ClientError({"Error": {"Code": code, "Message": "x"}}, "Converse")


def test_access_denied_raises_denied(bedrock):
    bedrock.error = _error("AccessDeniedException")
    with pytest.raises(llm.Denied):
        llm.converse(ROUTE, "s", [])


@pytest.mark.parametrize(
    "code",
    ["ThrottlingException", "ServiceUnavailableException", "ModelNotReadyException"],
)
def test_a_model_that_cannot_take_the_call_now_raises_busy(bedrock, code):
    bedrock.error = _error(code)
    with pytest.raises(llm.Busy):
        llm.converse(ROUTE, "s", [])


def test_other_errors_propagate(bedrock):
    bedrock.error = _error("ValidationException")
    with pytest.raises(ClientError):
        llm.converse(ROUTE, "s", [])


def test_failed_call_logs_one_line_with_the_type_and_code_only(bedrock, caplog):
    bedrock.error = ClientError(
        {"Error": {"Code": "ThrottlingException", "Message": "quoted chat line"}},
        "Converse",
    )
    with caplog.at_level("WARNING", logger="brain.llm"):
        with pytest.raises(llm.Busy):
            llm.converse(ROUTE, "s", [])

    assert [(r.name, r.levelname, r.getMessage()) for r in caplog.records] == [
        (
            "brain.llm",
            "WARNING",
            "converse result=error error=ClientError code=ThrottlingException",
        )
    ]
    assert "quoted chat line" not in caplog.text
    assert caplog.records[0].exc_info is None


def test_denied_call_logs_nothing(bedrock, caplog):
    bedrock.error = _error("AccessDeniedException")
    with caplog.at_level("DEBUG", logger="brain.llm"):
        with pytest.raises(llm.Denied):
            llm.converse(ROUTE, "s", [])

    assert caplog.records == []


def test_converse_without_a_client_names_the_missing_setup(monkeypatch):
    monkeypatch.setattr(llm, "_model", None)

    with pytest.raises(RuntimeError, match="llm.use"):
        llm.converse(ROUTE, "system", [{"role": "user", "content": "hi"}])


def test_converse_chat_model_rejects_non_bedrock_route(bedrock):
    with pytest.raises(ValueError, match="bedrock"):
        llm.converse(
            Route("openai:gpt-4o-mini", True, 100, 0.15, 0.6),
            "s",
            [llm.Turn("user", "hi")],
        )


TOOL_USE = llm.ToolUse("t1", "roll", {"dice": "1d20"})
TOOLS = [llm.ToolSpec("roll", "", {"type": "object"})]


def test_tools_reach_the_tool_config(bedrock):
    llm.converse(ROUTE, "s", [llm.Turn("user", "go")], tools=TOOLS)
    assert bedrock.calls[0]["toolConfig"] == {
        "tools": [
            {"toolSpec": {"name": "roll", "inputSchema": {"json": {"type": "object"}}}}
        ]
    }


def test_neutral_turns_translate_to_converse_blocks(bedrock):
    messages = [
        llm.Turn("assistant", "rolling", tool_uses=(TOOL_USE,)),
        llm.Turn(
            "user", "done", tool_results=(llm.ToolResult("t1", "roll", "14", False),)
        ),
    ]
    llm.converse(ROUTE, "s", messages)
    assert bedrock.calls[0]["messages"] == [
        {
            "role": "assistant",
            "content": [
                {"text": "rolling"},
                {
                    "toolUse": {
                        "toolUseId": "t1",
                        "name": "roll",
                        "input": {"dice": "1d20"},
                    }
                },
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "toolResult": {
                        "toolUseId": "t1",
                        "content": [{"text": "14"}],
                        "status": "error",
                    }
                },
                {"text": "done"},
            ],
        },
    ]


def test_tool_uses_and_raw_text_come_from_the_reply(bedrock):
    bedrock.content = [
        {"text": "rolling"},
        {"toolUse": {"toolUseId": "t1", "name": "roll", "input": {"dice": "1d20"}}},
        {"reasoningContent": {}},
    ]
    reply = llm.converse(ROUTE, "s", [])
    assert reply.tool_uses == (TOOL_USE,)
    assert reply.raw_text == "rolling"
    assert reply.text == "rolling"


def test_a_reply_without_tool_calls_has_no_tool_uses(bedrock):
    assert llm.converse(ROUTE, "s", []).tool_uses == ()


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        ("<thinking>plan the reply</thinking>Sorry, no.", "Sorry, no."),
        ("<thinking>plan\nover lines</thinking>\nSorry, no.", "\nSorry, no."),
        ("Hm. <THINKING>x</THINKING> ok", "Hm.  ok"),
        ("a<thinking>x</thinking>b<thinking>y</thinking>c", "abc"),
        ("answer<thinking>cut off by the token limit", "answer"),
        ("no markup", "no markup"),
        ("2 < 3 and 4 > 1", "2 < 3 and 4 > 1"),
    ],
)
def test_reasoning_markup_never_reaches_the_reply_text(bedrock, raw, shown):
    bedrock.content = [{"text": raw}]
    assert llm.converse(ROUTE, "s", []).text == shown


def test_raw_text_keeps_the_models_own_text(bedrock):
    raw = "<thinking>x</thinking>go"
    bedrock.content = [{"text": raw}]
    assert llm.converse(ROUTE, "s", []).raw_text == raw


def test_converse_chat_model_runs_without_pydantic_ai(monkeypatch):
    monkeypatch.setitem(sys.modules, "pydantic_ai", None)
    fake = FakeBedrock()
    model = llm.ConverseChatModel(fake)
    reply = model.complete(ROUTE, "sys", [llm.Turn("user", "hi")])
    assert reply.text == "hi"


def test_pydantic_ai_bedrock_handles_tools_and_access_denied():
    from pydantic_ai.providers.bedrock import BedrockProvider

    fake = MetaFakeBedrock()
    fake.content = [
        {"text": "roll"},
        {"toolUse": {"toolUseId": "t1", "name": "roll", "input": {"dice": "1d20"}}},
    ]
    fake.stop = "tool_use"
    model = llm.PydanticAIChatModel(
        providers={"bedrock": BedrockProvider(bedrock_client=fake)}
    )
    route = Route("bedrock:us.amazon.nova-pro-v1:0", True, 300, 0.8, 3.2)

    r1 = model.complete(route, "sys", [llm.Turn("user", "go")], tools=TOOLS)
    assert r1.text == "roll"
    assert r1.tool_uses == (TOOL_USE,)
    assert r1.stop == "tool_use"

    fake.content = [{"text": "done"}]
    fake.stop = "end_turn"
    r2 = model.complete(
        route,
        "sys",
        [
            llm.Turn("user", "go"),
            llm.Turn("assistant", r1.raw_text, r1.tool_uses),
            llm.Turn(
                "user",
                "final",
                tool_results=(llm.ToolResult("t1", "roll", "err", False),),
            ),
        ],
        tools=TOOLS,
    )
    assert r2.text == "done"
    assert fake.calls[1]["messages"][2]["content"][0]["toolResult"]["status"] == "error"

    fake.error = ClientError(
        {
            "Error": {"Code": "AccessDeniedException", "Message": "denied"},
            "ResponseMetadata": {"HTTPStatusCode": 403},
        },
        "Converse",
    )
    with pytest.raises(llm.Denied):
        model.complete(route, "sys", [llm.Turn("user", "go")])


def _transport(responder):
    seen = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.content))
        return responder(request)

    return httpx2.AsyncClient(transport=httpx2.MockTransport(handler)), seen


def test_pydantic_ai_anthropic_recorded_round_trip_and_auth_error():
    from pydantic_ai.providers.anthropic import AnthropicProvider

    responses = iter(
        [
            httpx2.Response(
                200,
                json={
                    "id": "m1",
                    "type": "message",
                    "role": "assistant",
                    "model": "claude-haiku-4-5",
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "tu1",
                            "name": "roll",
                            "input": {"dice": "1d20"},
                        }
                    ],
                    "stop_reason": "tool_use",
                    "usage": {"input_tokens": 20, "output_tokens": 5},
                },
            ),
            httpx2.Response(
                200,
                json={
                    "id": "m2",
                    "type": "message",
                    "role": "assistant",
                    "model": "claude-haiku-4-5",
                    "content": [{"type": "text", "text": "rolled 14"}],
                    "stop_reason": "end_turn",
                    "usage": {"input_tokens": 30, "output_tokens": 4},
                },
            ),
            httpx2.Response(
                401,
                json={
                    "type": "error",
                    "error": {"type": "authentication_error", "message": "bad key"},
                },
            ),
        ]
    )
    http, seen = _transport(lambda _: next(responses))
    model = llm.PydanticAIChatModel(
        providers={"anthropic": AnthropicProvider(api_key="k", http_client=http)}
    )
    route = Route("anthropic:claude-haiku-4-5", True, 300, 1.0, 5.0)

    r1 = model.complete(route, "sys", [llm.Turn("user", "go")], tools=TOOLS)
    assert r1.tool_uses == (llm.ToolUse("tu1", "roll", {"dice": "1d20"}),)
    assert (r1.input_tokens, r1.output_tokens) == (20, 5)
    assert seen[0]["system"] == "sys"

    r2 = model.complete(
        route,
        "sys",
        [
            llm.Turn("user", "go"),
            llm.Turn("assistant", r1.raw_text, r1.tool_uses),
            llm.Turn("user", tool_results=(llm.ToolResult("tu1", "roll", "14", True),)),
        ],
        tools=TOOLS,
    )
    assert r2.text == "rolled 14"

    with pytest.raises(llm.Denied):
        model.complete(route, "sys", [llm.Turn("user", "go")])


def test_pydantic_ai_openai_and_ollama_recorded_round_trips():
    from pydantic_ai.providers.ollama import OllamaProvider
    from pydantic_ai.providers.openai import OpenAIProvider

    openai_client, openai_seen = _transport(
        lambda _: httpx2.Response(
            200,
            json={
                "id": "r1",
                "object": "response",
                "created_at": 1,
                "model": "gpt-4o-mini",
                "output": [
                    {
                        "id": "msg_1",
                        "type": "message",
                        "role": "assistant",
                        "status": "completed",
                        "content": [
                            {
                                "type": "output_text",
                                "text": "from openai",
                                "annotations": [],
                            }
                        ],
                    }
                ],
                "usage": {"input_tokens": 12, "output_tokens": 3, "total_tokens": 15},
            },
        )
    )
    ollama_client, ollama_seen = _transport(
        lambda _: httpx2.Response(
            200,
            json={
                "id": "c1",
                "object": "chat.completion",
                "created": 1,
                "model": "llama3.2:3b",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "from ollama"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 8,
                    "completion_tokens": 2,
                    "total_tokens": 10,
                },
            },
        )
    )
    model = llm.PydanticAIChatModel(
        providers={
            "openai": OpenAIProvider(api_key="k", http_client=openai_client),
            "ollama": OllamaProvider(
                base_url="http://localhost:11434/v1", http_client=ollama_client
            ),
        }
    )

    r_openai = model.complete(
        Route("openai:gpt-4o-mini", True, 200, 0.15, 0.6),
        "sys",
        [llm.Turn("user", "hi")],
    )
    assert (r_openai.text, r_openai.input_tokens, r_openai.output_tokens) == (
        "from openai",
        12,
        3,
    )
    assert openai_seen[0]["model"] == "gpt-4o-mini"

    r_ollama = model.complete(
        Route("ollama:llama3.2:3b", True, 200, 0.0, 0.0),
        "sys",
        [llm.Turn("user", "hi")],
    )
    assert (r_ollama.text, r_ollama.input_tokens, r_ollama.output_tokens) == (
        "from ollama",
        8,
        2,
    )
    assert ollama_seen[0]["model"] == "llama3.2:3b"
    # A reasoning model would otherwise spend the whole output limit before replying.
    assert ollama_seen[0]["reasoning_effort"] == "none"
    assert ollama_seen[0]["max_tokens"] == 200
    assert ollama_seen[0]["temperature"] == 0.8
    assert "reasoning_effort" not in openai_seen[0]
    assert "reasoning" not in openai_seen[0]


def test_pydantic_ai_ollama_defaults_base_url_without_env(monkeypatch):
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    model = llm.PydanticAIChatModel()
    built = model._build_model("ollama", "llama3.2")
    assert built.model_name == "llama3.2"
    assert str(built.client.base_url).rstrip("/") == "http://127.0.0.1:11434/v1"


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (429, llm.Busy),
        (503, llm.Busy),
        (529, llm.Busy),
        (500, Exception),
        (400, Exception),
    ],
)
def test_pydantic_ai_busy_statuses_raise_busy(monkeypatch, status, expected):
    from pydantic_ai.exceptions import ModelHTTPError

    def fail(*args, **kwargs):
        raise ModelHTTPError(status, "model.a")

    monkeypatch.setattr("pydantic_ai.direct.model_request_sync", fail)
    model = llm.PydanticAIChatModel()
    with pytest.raises(expected) as raised:
        model.complete(Route("ollama:llama3.2", True, 50, 0.0, 0.0), "s", [])
    assert isinstance(raised.value, llm.Busy) == (expected is llm.Busy)


@pytest.mark.parametrize(
    "error", ["ModelConnectionError", "ModelTimeoutError", "ModelOverloadedError"]
)
def test_pydantic_ai_unreachable_or_overloaded_raises_busy(monkeypatch, error):
    from pydantic_ai import exceptions

    def fail(*args, **kwargs):
        raise getattr(exceptions, error)(model_name="model.a", message="no")

    monkeypatch.setattr("pydantic_ai.direct.model_request_sync", fail)
    model = llm.PydanticAIChatModel()
    with pytest.raises(llm.Busy):
        model.complete(Route("ollama:llama3.2", True, 50, 0.0, 0.0), "s", [])


@pytest.mark.parametrize("raw", ["refusal", "content_filter", "SAFETY"])
def test_pydantic_ai_content_filter_is_filtered_for_any_provider(monkeypatch, raw):
    from pydantic_ai import ModelResponse, TextPart

    response = ModelResponse(
        parts=[TextPart("I cannot help with that.")],
        finish_reason="content_filter",
        provider_details={"finish_reason": raw},
    )
    monkeypatch.setattr(
        "pydantic_ai.direct.model_request_sync", lambda *a, **k: response
    )
    model = llm.PydanticAIChatModel()

    reply = model.complete(Route("ollama:llama3.2", True, 50, 0.0, 0.0), "s", [])

    assert reply.filtered is True
    assert reply.text == ""


@pytest.mark.parametrize("stop", ["content_filtered", "guardrail_intervened"])
def test_filtered_stop_reason_clears_text_and_sets_filtered(bedrock, stop):
    bedrock.content = [
        {"text": "The generated text has been blocked by our content filters."}
    ]
    bedrock.stop = stop
    reply = llm.converse(ROUTE, "sys", [{"role": "user", "content": "hi"}])
    assert reply.filtered is True
    assert reply.text == ""
    assert reply.stop == stop
    assert "blocked" in reply.raw_text


def test_unclosed_thinking_keeps_text_before_it(bedrock):
    bedrock.content = [{"text": "Hello there.<thinking>internal thought"}]
    reply = llm.converse(ROUTE, "sys", [{"role": "user", "content": "hi"}])
    assert reply.filtered is False
    assert reply.text == "Hello there."


@pytest.mark.parametrize("text", ["", " ", "\n\n"])
def test_a_tool_call_beside_blank_text_is_sent_without_a_text_block(text):
    use = llm.ToolUse("t1", "search_log", {})

    message = llm._converse_message(llm.Turn("assistant", text, (use,)))

    assert [list(block) for block in message["content"]] == [["toolUse"]]
