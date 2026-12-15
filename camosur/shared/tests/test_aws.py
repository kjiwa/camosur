import subprocess
import sys
from pathlib import Path

from camosur.shared import aws

ROOT = Path(__file__).parents[3]


def test_every_module_but_the_aws_ones_imports_without_boto3():
    run = subprocess.run(
        [sys.executable, "-m", "camosur.shared.tests.boto_free_imports"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert run.returncode == 0, run.stdout + run.stderr


def test_a_client_times_out_in_seconds_and_passes_arguments_through(monkeypatch):
    made = []
    monkeypatch.setattr(
        "boto3.client", lambda service, **kwargs: made.append((service, kwargs))
    )

    aws.client("s3", region_name="r", endpoint_url="https://example.org")

    ((service, kwargs),) = made
    config = kwargs.pop("config")
    assert (service, kwargs) == (
        "s3",
        {"region_name": "r", "endpoint_url": "https://example.org"},
    )
    assert (config.connect_timeout, config.read_timeout) == (5, 10)
    assert config.retries == {"max_attempts": 3}
