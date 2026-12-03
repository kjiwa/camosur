"""Client for the Bedrock proxy Lambda, for a host with no route to Bedrock."""

import base64
import json

from botocore.exceptions import ClientError

PROXY_ERROR = "ProxyError"


def _proxy_error(message: str) -> ClientError:
    return ClientError({"Error": {"Code": PROXY_ERROR, "Message": message}}, "Invoke")


class ProxyClient:
    """Stands in for a bedrock-runtime client's `converse`."""

    def __init__(self, lambda_client, function: str):
        self.lambda_client = lambda_client
        self.function = function

    def converse(self, **request):
        body = self._invoke(request)
        if "error" in body:
            raise ClientError({"Error": body["error"]}, "Converse")
        return body

    def invoke_model(self, **request) -> dict:
        body = self._invoke({"action": "invoke_model", **request})
        if "error" in body:
            raise ClientError({"Error": body["error"]}, "InvokeModel")
        return {
            "body": base64.b64decode(body["body"]),
            "contentType": body.get("contentType", "application/json"),
        }

    def _invoke(self, request) -> dict:
        try:
            result = self.lambda_client.invoke(
                FunctionName=self.function,
                InvocationType="RequestResponse",
                Payload=json.dumps(request).encode(),
            )
        except ClientError as error:
            code = error.response["Error"].get("Code", "")
            raise _proxy_error(f"invoke failed: {code}") from error
        if "FunctionError" in result:
            raise _proxy_error(f"function error: {result['FunctionError']}")
        return json.loads(result["Payload"].read())
