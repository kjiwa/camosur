import pytest

from brain.app import EXAMPLE_PERSONA
from brain.persona import Persona


@pytest.fixture(scope="session")
def persona():
    return Persona.load(EXAMPLE_PERSONA)
