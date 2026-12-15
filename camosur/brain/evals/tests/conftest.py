import pytest

from camosur.brain.app import EXAMPLE_PERSONA
from camosur.brain.persona import Persona


@pytest.fixture(scope="session")
def persona():
    return Persona.load(EXAMPLE_PERSONA)
