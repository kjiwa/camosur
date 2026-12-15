import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[3]
BLOCKED = "sys.modules.update(pytest=None, boto3=None, botocore=None)"


def test_the_testing_helpers_import_without_pytest_or_boto():
    run = subprocess.run(
        [sys.executable, "-c", f"import sys; {BLOCKED}; import camosur.brain.testing"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert run.returncode == 0, run.stderr


def test_a_stubbed_model_is_restored_after_the_block():
    from camosur.brain import llm
    from camosur.brain.testing import FakeBedrock, stubbed_model

    before = llm._model
    with stubbed_model(FakeBedrock()):
        assert llm._model is not before
    assert llm._model is before
