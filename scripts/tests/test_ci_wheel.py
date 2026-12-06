import os
import shutil
import subprocess
from pathlib import Path

import pytest

TESTS = Path(__file__).parent
SCRIPT = TESTS.parent / "ci-wheel.sh"


@pytest.mark.parametrize(
    ("check_status", "published"),
    [(0, ["camosur-0-py3-none-any.whl", "camosur-0.tar.gz"]), (1, [])],
)
def test_only_checked_distributions_reach_the_output_directory(
    tmp_path, check_status, published
):
    bin_dir, work, out = tmp_path / "bin", tmp_path / "work", tmp_path / "out"
    bin_dir.mkdir()
    work.mkdir()
    shutil.copy(TESTS / "stub-python3.sh", bin_dir / "python3")
    (bin_dir / "python3").chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "TMPDIR": str(work),
        "STUB_CHECK_STATUS": str(check_status),
    }

    run = subprocess.run(
        ["sh", str(SCRIPT), str(out)], env=env, capture_output=True, text=True
    )

    assert run.returncode == check_status, run.stdout + run.stderr
    assert sorted(path.name for path in out.glob("*")) == published
    assert list(work.iterdir()) == []
