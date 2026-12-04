import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "denylist.sh"
OWNER_REF = "kjiwa/"
OWNER = OWNER_REF.rstrip("/")
SECRET = "Hunter-Secret|"


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (tmp_path / "list").write_text(f"# comment\n\n{SECRET}\n{OWNER}\n")
    return root


def env():
    return {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def git(root, *args):
    ident = ("-c", "user.name=t", "-c", "user.email=t@example.com")
    done = subprocess.run(
        ["git", *ident, *args],
        cwd=root,
        env=env(),
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def track(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    git(root, "add", name)


def scan(root, *args):
    return subprocess.run(
        ["sh", str(SCRIPT), *args], cwd=root, env=env(), capture_output=True, text=True
    )


def test_clean_tree_exits_zero(repo):
    track(repo, "a.txt", "alice says hi\n")
    done = scan(repo, "../list")
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


def test_hit_prints_location_only_and_ignores_case(repo):
    track(repo, "a.txt", f"fine\nping {SECRET.upper()} now\n")
    done = scan(repo, "../list")
    assert done.returncode == 1
    assert done.stdout == "a.txt:2\n"
    assert done.stderr == ""


def test_pathspecs_and_exclusions_limit_the_scan(repo):
    track(repo, "in/a.txt", SECRET)
    track(repo, "in/skip/b.txt", SECRET)
    track(repo, "out/c.txt", SECRET)
    done = scan(repo, "../list", "in", ":(exclude)in/skip")
    assert (done.returncode, done.stdout) == (1, "in/a.txt:1\n")


@pytest.mark.parametrize(
    "line",
    [
        f"https://github.com/{OWNER_REF}camosur",
        f"git@github.com:{OWNER_REF}camosur.git",
        f"uses: {OWNER_REF}.github/.github/workflows/x.yml",
        f"`{OWNER_REF}terraform-aws-keel`",
    ],
)
def test_github_references_are_not_hits(repo, line):
    track(repo, "a.txt", line + "\n")
    assert scan(repo, "../list").returncode == 0


@pytest.mark.parametrize(
    "line",
    [
        f"/Users/{OWNER}/src",
        f"/home/{OWNER_REF}src",
        f"https://github.com/{OWNER_REF}camosur by {OWNER}",
        f"https://github.com/{OWNER_REF}camosur {SECRET}",
        f"https://github.com/{OWNER_REF}{SECRET}",
        f"~{OWNER_REF}src",
        f"C:\\Users\\{OWNER_REF}src",
        f"host:{OWNER_REF}",
    ],
)
def test_a_github_reference_does_not_excuse_the_rest_of_the_line(repo, line):
    track(repo, "a.txt", line + "\n")
    done = scan(repo, "../list")
    assert (done.returncode, done.stdout) == (1, "a.txt:1\n")


def test_history_prints_commit_hashes_only(repo):
    track(repo, "a.txt", SECRET + "\n")
    git(repo, "commit", "-q", "-m", "add")
    added = git(repo, "rev-parse", "HEAD")
    track(repo, "b.txt", "clean\n")
    git(repo, "commit", "-q", "-m", "clean")
    track(repo, "c.txt", "clean too\n")
    git(repo, "commit", "-q", "-m", f"mention {SECRET}")
    message = git(repo, "rev-parse", "HEAD")
    done = scan(repo, "--history", "../list")
    assert done.returncode == 1
    assert done.stdout.split() == [message, added]
    assert scan(repo, "--history", "../list", "b.txt").returncode == 0


@pytest.mark.parametrize(
    "args",
    [
        (),
        ("--history",),
        ("../missing",),
        ("../list", "no-such-path"),
        ("--history", "../list", "no-such-path"),
    ],
)
def test_usage_and_errors_exit_two(repo, args):
    track(repo, "a.txt", "clean\n")
    assert scan(repo, *args).returncode == 2


def test_a_listed_string_in_a_file_name_is_a_hit(repo):
    track(repo, "dir/hunter-secret|.txt", "clean\n")
    done = scan(repo, "../list")
    assert (done.returncode, done.stdout) == (1, "dir/hunter-secret|.txt:0\n")


def test_trailing_whitespace_in_the_list_is_ignored(repo, tmp_path):
    track(repo, "a.txt", SECRET + "\n")
    (tmp_path / "crlf").write_bytes(f"{SECRET} \r\n".encode())
    assert scan(repo, "../crlf").returncode == 1


def test_a_list_without_patterns_is_an_error(repo, tmp_path):
    track(repo, "a.txt", "clean\n")
    (tmp_path / "empty").write_text("# only a comment\n\n")
    assert scan(repo, "../empty").returncode == 2


def test_outside_a_repository_is_an_error(tmp_path):
    (tmp_path / "list").write_text(SECRET + "\n")
    assert scan(tmp_path, "list").returncode == 2


def test_history_ignores_noreply_co_authored_by_trailer(repo):
    track(repo, "a.txt", "clean\n")
    msg = (
        f"merge PR\n\nCo-authored-by: {OWNER} <12345+{OWNER}@users.noreply.github.com>"
    )
    git(repo, "commit", "-q", "-m", msg)
    assert scan(repo, "--history", "../list").returncode == 0


def test_history_flags_non_noreply_co_authored_by_and_diff(repo):
    track(
        repo,
        "a.txt",
        f"Co-authored-by: {OWNER} <12345+{OWNER}@users.noreply.github.com>\n",
    )
    git(repo, "commit", "-q", "-m", "add line in file")
    in_diff = git(repo, "rev-parse", "HEAD")

    track(repo, "b.txt", "clean\n")
    git(
        repo,
        "commit",
        "-q",
        "-m",
        f"merge PR\n\nCo-authored-by: {OWNER} <{OWNER}@example.com>",
    )
    non_noreply = git(repo, "rev-parse", "HEAD")

    assert scan(repo, "../list").returncode == 1
    done = scan(repo, "--history", "../list")
    assert done.returncode == 1
    assert done.stdout.split() == [non_noreply, in_diff]
