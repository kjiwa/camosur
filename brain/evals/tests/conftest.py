import pytest

from brain.app import EXAMPLE_PERSONA
from brain.config import Persona


@pytest.fixture(scope="session")
def persona():
    return Persona.load(EXAMPLE_PERSONA)
