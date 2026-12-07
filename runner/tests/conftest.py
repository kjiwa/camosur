import pytest


@pytest.fixture(autouse=True)
def ambient_aws_region(monkeypatch):
    """The stand-in Bedrock models of these configs need a region to start."""
    monkeypatch.setenv("AWS_DEFAULT_REGION", "test-1")
