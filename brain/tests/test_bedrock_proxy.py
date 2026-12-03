import io
import json

import pytest
from botocore.exceptions import ClientError

from brain import llm
from brain.bedrock_proxy import ProxyClient
from brain.config import Route

ROUTE = Route("m1", True, 100, 0.5, 2.0)
RESPONSE = {
    "output": {"message": {"content": [{"text": "hi"}]}},
    "usage": {"inputTokens": 3, "outputTokens": 4},
    "stopReason": "end_turn",
}


class FakeLambda:
    def __init__(self, result=RESPONSE, raises=None, function_error=None):
        self.result = result
        self.raises = raises
        self.function_error = function_error
        self.calls = []

    def invoke(self, **kwargs):
        self.calls.append(kwargs)
        if self.raises:
            raise self.raises
        out = {"Payload": io.BytesIO(json.dumps(self.result).encode())}
        if self.function_error:
            out["FunctionError"] = self.function_error
        return out


def request():
    return {
        "modelId": "m1",
        "system": [{"text": "s"}],
        "messages": [{"role": "user", "content": [{"text": "x"}]}],
    }


def error(code):
    return {"error": {"Code": code, "Message": "m"}}


def test_invokes_the_named_function_synchronously_with_the_request():
    fake = FakeLambda()
    assert ProxyClient(fake, "fn").converse(**request()) == RESPONSE
    assert fake.calls[0]["FunctionName"] == "fn"
    assert fake.calls[0]["InvocationType"] == "RequestResponse"
    assert json.loads(fake.calls[0]["Payload"]) == request()


def test_bedrock_access_denied_reaches_llm_as_denied():
    llm.use(ProxyClient(FakeLambda(error("AccessDeniedException")), "fn"))
    with pytest.raises(llm.Denied):
        llm.converse(ROUTE, "s", [{"role": "user", "content": "x"}])


def test_other_bedrock_errors_keep_their_code():
    fake = FakeLambda(error("ThrottlingException"))
    with pytest.raises(ClientError) as raised:
        ProxyClient(fake, "fn").converse(**request())
    assert raised.value.response["Error"]["Code"] == "ThrottlingException"
    assert raised.value.operation_name == "Converse"


def test_function_error_raises_proxy_error():
    fake = FakeLambda(function_error="Unhandled")
    with pytest.raises(ClientError) as raised:
        ProxyClient(fake, "fn").converse(**request())
    assert raised.value.response["Error"]["Code"] == "ProxyError"


def test_invoke_access_denied_is_a_proxy_error_not_denied():
    denied = ClientError({"Error": {"Code": "AccessDeniedException"}}, "Invoke")
    llm.use(ProxyClient(FakeLambda(raises=denied), "fn"))
    with pytest.raises(ClientError) as raised:
        llm.converse(ROUTE, "s", [{"role": "user", "content": "x"}])
    assert not isinstance(raised.value, llm.Denied)
    assert raised.value.response["Error"]["Code"] == "ProxyError"


def test_invoke_model_sends_the_action_and_decodes_the_body():
    fake = FakeLambda({"body": "eyJpbWFnZXMiOlsiWVdKaiJdfQ==", "contentType": "a/b"})
    got = ProxyClient(fake, "fn").invoke_model(modelId="m1", body="{}")
    assert got == {"body": b'{"images":["YWJj"]}', "contentType": "a/b"}
    assert json.loads(fake.calls[0]["Payload"]) == {
        "action": "invoke_model",
        "modelId": "m1",
        "body": "{}",
    }
