import pytest
from botocore.exceptions import ClientError

from camosur.brain.app import EXAMPLE_PERSONA
from camosur.brain.persona import Persona


@pytest.fixture(autouse=True)
def no_aws(monkeypatch):
    """No test reaches AWS: the lookup for a deployed bot finds none."""

    class Lambda:
        def get_function(self, **_):
            error = {"Error": {"Code": "ResourceNotFoundException"}}
            raise ClientError(error, "GetFunction")

    monkeypatch.setattr("boto3.client", lambda *_, **__: Lambda())


@pytest.fixture(scope="session")
def persona():
    return Persona.load(EXAMPLE_PERSONA)
