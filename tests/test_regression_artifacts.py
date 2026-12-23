import hashlib
import json
import os
import shutil
import zipfile
from pathlib import Path

import pytest


@pytest.fixture
def mismatching_tests(pytester: pytest.Pytester) -> Path:
    """
    A test module whose data directory holds outdated references for some checks.

    Returns the data directory.
    """
    pytester.makepyfile(test_foo="""
        import pytest

        def test_changed(file_regression):
            file_regression.check("new", extension=".txt")

        def test_unchanged(file_regression):
            file_regression.check("same", extension=".txt")

        def test_missing(file_regression):
            file_regression.check("created", extension=".txt")

        @pytest.mark.parametrize("value", [1, 2])
        def test_data(data_regression, value):
            data_regression.check({"value": value})
        """)
    datadir = pytester.mkdir("test_foo")
    (datadir / "test_changed.txt").write_text("old")
    (datadir / "test_unchanged.txt").write_text("same")
    (datadir / "test_data_1_.yml").write_text("value: 0\n")
    (datadir / "test_data_2_.yml").write_text("value: 0\n")
    return datadir


def _read_tree(root: Path) -> dict[str, str]:
    """
    Map each file under `root` (as a POSIX relative path) to its contents.
    """
    return {
        path.relative_to(root).as_posix(): path.read_text()
        for path in root.rglob("*")
        if path.is_file()
    }


def _read_index_entries(path: Path) -> list[dict[str, str | None]]:
    """
    Return the entries of the index at `path`, sorted by reference.
    """
    entries = json.loads(path.read_text(encoding="utf-8"))["entries"]
    return sorted(entries, key=lambda entry: entry["reference"])


def _sha256(contents: str | bytes) -> str:
    if isinstance(contents, str):
        contents = contents.encode()
    return hashlib.sha256(contents).hexdigest()


def _replace_obtained(artifacts: Path, obtained: str, contents: str) -> None:
    """
    Replace an obtained copy and its digest in the index, as a different run would
    have produced them.
    """
    (artifacts / obtained).write_text(contents)
    for index_path in artifacts.glob("regression-index-*.json"):
        index = json.loads(index_path.read_text(encoding="utf-8"))
        for entry in index["entries"]:
            if entry["obtained"] == obtained:
                entry["obtained_sha256"] = _sha256((artifacts / obtained).read_bytes())
        index_path.write_text(json.dumps(index), encoding="utf-8")


def test_exports_failed_checks(
    pytester: pytest.Pytester, mismatching_tests: Path
) -> None:
    """
    Failed checks are grouped by the reference's directory, parametrized tests get one
    entry per parameter, and a missing reference only has the generated file to export.
    """
    result = pytester.runpytest("--regression-artifacts=artifacts")
    result.assert_outcomes(passed=1, failed=4)
    artifacts = pytester.path / "artifacts"
    assert _read_tree(artifacts / "test_foo") == {
        "expected/test_changed.txt": "old",
        "obtained/test_changed.txt": "new",
        "obtained/test_missing.txt": "created",
        "expected/test_data_1_.yml": "value: 0\n",
        "obtained/test_data_1_.yml": "value: 1\n",
        "expected/test_data_2_.yml": "value: 0\n",
        "obtained/test_data_2_.yml": "value: 2\n",
    }
    assert _sha256("new") == _sha256(
        (artifacts / "test_foo/obtained/test_changed.txt").read_bytes()
    )
    assert _read_index_entries(artifacts / "regression-index-main.json") == [
        {
            "nodeid": "test_foo.py::test_changed",
            "reference": "test_foo/test_changed.txt",
            "expected": "test_foo/expected/test_changed.txt",
            "obtained": "test_foo/obtained/test_changed.txt",
            "obtained_sha256": _sha256(
                (artifacts / "test_foo/obtained/test_changed.txt").read_bytes()
            ),
        },
        {
            "nodeid": "test_foo.py::test_data[1]",
            "reference": "test_foo/test_data_1_.yml",
            "expected": "test_foo/expected/test_data_1_.yml",
            "obtained": "test_foo/obtained/test_data_1_.yml",
            "obtained_sha256": _sha256(
                (artifacts / "test_foo/obtained/test_data_1_.yml").read_bytes()
            ),
        },
        {
            "nodeid": "test_foo.py::test_data[2]",
            "reference": "test_foo/test_data_2_.yml",
            "expected": "test_foo/expected/test_data_2_.yml",
            "obtained": "test_foo/obtained/test_data_2_.yml",
            "obtained_sha256": _sha256(
                (artifacts / "test_foo/obtained/test_data_2_.yml").read_bytes()
            ),
        },
        {
            "nodeid": "test_foo.py::test_missing",
            "reference": "test_foo/test_missing.txt",
            "expected": None,
            "obtained": "test_foo/obtained/test_missing.txt",
            "obtained_sha256": _sha256(
                (artifacts / "test_foo/obtained/test_missing.txt").read_bytes()
            ),
        },
    ]


@pytest.fixture
def simulated_worker(pytester: pytest.Pytester) -> None:
    """
    Make the pytester runs act as the xdist worker named by `SIMULATED_XDIST_WORKER`,
    or as a controller when it is unset (pytest-xdist itself is not a test dependency).
    """
    pytester.makeconftest("""
        import os
        import pytest

        @pytest.hookimpl(tryfirst=True)
        def pytest_configure(config):
            if "SIMULATED_XDIST_WORKER" in os.environ:
                config.workerinput = {"workerid": os.environ["SIMULATED_XDIST_WORKER"]}
        """)


def test_each_worker_writes_its_own_index(
    pytester: pytest.Pytester,
    mismatching_tests: Path,
    simulated_worker: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Workers writing into the same directory never overwrite each other's index files,
    and `--regen-from` applies the entries of all of them.
    """
    monkeypatch.setenv("SIMULATED_XDIST_WORKER", "gw0")
    pytester.runpytest("--regression-artifacts=artifacts", "-k", "test_changed")
    monkeypatch.setenv("SIMULATED_XDIST_WORKER", "gw1")
    pytester.runpytest("--regression-artifacts=artifacts", "-k", "test_missing")
    monkeypatch.delenv("SIMULATED_XDIST_WORKER")

    artifacts = pytester.path / "artifacts"
    assert sorted(path.name for path in artifacts.glob("regression-index-*.json")) == [
        "regression-index-gw0.json",
        "regression-index-gw1.json",
    ]
    result = pytester.runpytest("--regen-from=artifacts")
    assert result.ret == pytest.ExitCode.OK
    assert (mismatching_tests / "test_changed.txt").read_text() == "new"
    assert (mismatching_tests / "test_missing.txt").read_text() == "created"


def test_previous_artifacts_are_kept(
    pytester: pytest.Pytester,
    mismatching_tests: Path,
    simulated_worker: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Cleaning the directory is up to the user, so starting a run deletes nothing from it,
    not even the indexes of a previous run.
    """
    monkeypatch.setenv("SIMULATED_XDIST_WORKER", "gw7")
    pytester.runpytest("--regression-artifacts=artifacts", "-k", "test_changed")
    monkeypatch.delenv("SIMULATED_XDIST_WORKER")
    pytester.runpytest("--regression-artifacts=artifacts", "-k", "test_missing")

    pytester.runpytest("--regen-from=artifacts")
    assert (mismatching_tests / "test_changed.txt").read_text() == "new"


def test_successful_run_does_not_touch_the_directory(
    pytester: pytest.Pytester, mismatching_tests: Path
) -> None:
    """
    CI jobs upload the directory when it exists, so only a failed check may create it, or
    change one that already exists.
    """
    artifacts = pytester.path / "artifacts"
    args = ("--regression-artifacts=artifacts", "-k", "test_unchanged")
    pytester.runpytest(*args).assert_outcomes(passed=1)
    assert not artifacts.exists()

    pytester.runpytest("--regression-artifacts=artifacts", "-k", "test_changed")
    previous = {path: path.stat().st_mtime_ns for path in artifacts.rglob("*")}
    pytester.runpytest(*args).assert_outcomes(passed=1)
    assert {path: path.stat().st_mtime_ns for path in artifacts.rglob("*")} == previous


@pytest.mark.parametrize("name", ["expected", "obtained"])
def test_refuses_artifacts_dir_named_like_the_copies_folders(
    pytester: pytest.Pytester, mismatching_tests: Path, name: str
) -> None:
    """
    `--regen-from` ignores indexes in folders with these names, so saving artifacts there
    could leave failures out silently when a parent directory is applied.
    """
    result = pytester.runpytest(f"--regression-artifacts=artifacts/{name}")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines([f"*directory cannot be named '{name}'*"])


def test_artifacts_dir_is_relative_to_invocation_dir(
    pytester: pytest.Pytester, mismatching_tests: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A relative directory means the same as for any other command-line path, even when
    pytest runs from a directory other than the rootdir.
    """
    subdir = pytester.mkdir("sub")
    monkeypatch.chdir(subdir)
    result = pytester.runpytest(
        "--regression-artifacts=artifacts",
        f"--rootdir={pytester.path}",
        "../test_foo.py",
    )
    result.assert_outcomes(passed=1, failed=4)
    assert (subdir / "artifacts/test_foo/obtained/test_changed.txt").is_file()


@pytest.mark.parametrize(
    "regen, expected_artifacts",
    [
        ("--force-regen", {"test_foo/obtained/test_missing.txt": "created"}),
        ("--regen-all", {}),
    ],
)
def test_regeneration_exports_only_missing_references(
    pytester: pytest.Pytester,
    mismatching_tests: Path,
    regen: str,
    expected_artifacts: dict[str, str],
) -> None:
    """
    Regenerated references are already in the data directory, so exporting them again
    would only raise the question of which copy to commit. A missing reference still
    fails under `--force-regen`, so it is exported as usual.
    """
    pytester.runpytest("--regression-artifacts=artifacts", regen)
    artifacts = pytester.path / "artifacts"
    assert {
        name: contents
        for name, contents in _read_tree(artifacts).items()
        if not name.startswith("regression-index-")
    } == expected_artifacts


def test_reports_where_artifacts_were_saved(
    pytester: pytest.Pytester, mismatching_tests: Path
) -> None:
    """
    Like `--junitxml`, the run ends telling where the artifacts were saved, but only
    when this run saved any: indexes left by a previous run do not count.
    """
    result = pytester.runpytest("--regression-artifacts=artifacts", "-k", "test_changed")
    result.stdout.fnmatch_lines(
        [f"*- regression artifacts saved in: {pytester.path / 'artifacts'} -*"]
    )

    result = pytester.runpytest("--regression-artifacts=artifacts", "-k", "unchanged")
    result.assert_outcomes(passed=1)
    result.stdout.no_fnmatch_line("*regression artifacts saved in*")

    # This run saves the same failure as the first one, into an index of the same name.
    result = pytester.runpytest("--regression-artifacts=artifacts", "-k", "test_changed")
    result.stdout.fnmatch_lines(["*- regression artifacts saved in: *"])


def test_reference_outside_rootdir_is_not_exported(
    pytester: pytest.Pytester, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """
    A reference outside the rootdir has no place in the mirrored layout, nor anywhere to
    be applied back to.
    """
    reference = tmp_path_factory.mktemp("outside") / "reference.txt"
    reference.write_text("old")
    pytester.makepyfile(f"""
        def test_outside(file_regression):
            file_regression.check("new", fullpath={str(reference)!r})
        """)
    result = pytester.runpytest("--regression-artifacts=artifacts")
    result.assert_outcomes(failed=1)
    assert not (pytester.path / "artifacts").exists()


def _pack_artifacts(pytester: pytest.Pytester, packing: str) -> str:
    """
    Return the `--regen-from` source for the `artifacts` directory, zipping it as
    `packing` asks: `"directory"`, `"zip"` (contents at the root, as CI hands them out)
    or `"zip-folder"` (inside one top-level folder, as when the folder itself is zipped).
    """
    if packing == "directory":
        return "artifacts"
    artifacts = pytester.path / "artifacts"
    prefix = "artifacts/" if packing == "zip-folder" else ""
    with zipfile.ZipFile(pytester.path / "artifacts.zip", "w") as archive:
        for path in artifacts.rglob("*"):
            if path.is_file():
                archive.write(path, prefix + path.relative_to(artifacts).as_posix())
    shutil.rmtree(artifacts)
    return "artifacts.zip"


PACKINGS = ["directory", "zip", "zip-folder"]


@pytest.mark.parametrize("packing", PACKINGS)
def test_regen_from_accepts_the_failures(
    pytester: pytest.Pytester, mismatching_tests: Path, packing: str
) -> None:
    """
    Applying the artifacts, directly or zipped, regenerates every failed or missing
    reference, so the next run passes.
    """
    pytester.runpytest("--regression-artifacts=artifacts")
    # The CI run created it in its own checkout, not in the local one.
    (mismatching_tests / "test_missing.txt").unlink()

    result = pytester.runpytest(f"--regen-from={_pack_artifacts(pytester, packing)}")
    assert result.ret == pytest.ExitCode.OK
    result.stdout.fnmatch_lines(
        [
            "updated test_foo/test_changed.txt",
            "updated test_foo/test_data_1_.yml",
            "updated test_foo/test_data_2_.yml",
            "created test_foo/test_missing.txt",
        ]
    )
    pytester.runpytest().assert_outcomes(passed=5)


@pytest.mark.parametrize("packing", PACKINGS)
def test_regen_from_finds_indexes_in_subdirectories(
    pytester: pytest.Pytester, mismatching_tests: Path, packing: str
) -> None:
    """
    CI jobs may upload the artifacts of several runs together, among unrelated files, and
    all of them are applied without having to extract or list each one.
    """
    pytester.runpytest("--regression-artifacts=artifacts/first", "-k", "test_changed")
    pytester.runpytest("--regression-artifacts=artifacts/nested/second", "-k", "test_data")
    (pytester.path / "artifacts/index-other.json").write_text("not ours")

    result = pytester.runpytest(f"--regen-from={_pack_artifacts(pytester, packing)}")
    assert result.ret == pytest.ExitCode.OK
    result.stdout.fnmatch_lines(
        [
            "updated test_foo/test_changed.txt",
            "updated test_foo/test_data_1_.yml",
            "updated test_foo/test_data_2_.yml",
        ]
    )


@pytest.mark.parametrize("packing", PACKINGS)
def test_regen_from_ignores_references_named_like_an_index(
    pytester: pytest.Pytester, packing: str
) -> None:
    """
    The copy of a reference named like an index is applied like any other file instead of
    being read as an index.
    """
    pytester.makepyfile(test_foo="""
        def test_index(file_regression):
            file_regression.check('{"x": 2}', basename="regression-index-v2", extension=".json")
        """)
    reference = pytester.mkdir("test_foo") / "regression-index-v2.json"
    reference.write_text('{"x": 1}')
    pytester.runpytest("--regression-artifacts=artifacts")

    result = pytester.runpytest(f"--regen-from={_pack_artifacts(pytester, packing)}")
    assert result.ret == pytest.ExitCode.OK
    assert reference.read_text() == '{"x": 2}'


def test_regen_from_skips_locally_changed_references(
    pytester: pytest.Pytester, mismatching_tests: Path
) -> None:
    """
    A reference that no longer holds what the artifacts were compared against was
    changed after the CI run, so overwriting it could lose that change.
    """
    pytester.runpytest("--regression-artifacts=artifacts", "-k", "changed or missing")
    (mismatching_tests / "test_changed.txt").write_text("edited locally")
    (mismatching_tests / "test_missing.txt").write_text("added locally")

    result = pytester.runpytest("--regen-from=artifacts")
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(
        [
            "skipped test_foo/test_changed.txt (changed locally since *)",
            "skipped test_foo/test_missing.txt (changed locally since *)",
        ]
    )
    assert (mismatching_tests / "test_changed.txt").read_text() == "edited locally"
    assert (mismatching_tests / "test_missing.txt").read_text() == "added locally"


def test_regen_from_skips_references_missing_locally(
    pytester: pytest.Pytester, mismatching_tests: Path
) -> None:
    """
    A failed reference that does not exist locally most likely means a different
    rootdir than the one the artifacts were collected with, not a local change.
    """
    pytester.runpytest("--regression-artifacts=artifacts", "-k", "test_changed")
    (mismatching_tests / "test_changed.txt").unlink()

    result = pytester.runpytest("--regen-from=artifacts")
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(
        ["skipped test_foo/test_changed.txt (missing locally, *)"]
    )
    assert not (mismatching_tests / "test_changed.txt").exists()


def test_regen_from_reports_already_applied_references(
    pytester: pytest.Pytester, mismatching_tests: Path
) -> None:
    """
    Applying the same artifacts twice is harmless, instead of reporting every file
    as changed locally.
    """
    pytester.runpytest("--regression-artifacts=artifacts", "-k", "test_changed")
    pytester.runpytest("--regen-from=artifacts")
    result = pytester.runpytest("--regen-from=artifacts")
    assert result.ret == pytest.ExitCode.OK
    result.stdout.fnmatch_lines(["unchanged test_foo/test_changed.txt"])


def test_regen_from_skips_conflicting_artifacts(
    pytester: pytest.Pytester, mismatching_tests: Path
) -> None:
    """
    Artifacts from different CI jobs may disagree on what a check obtained; neither
    can be preferred, so the reference is left alone.
    """
    pytester.runpytest("--regression-artifacts=job1", "-k", "test_changed")
    shutil.copytree(pytester.path / "job1", pytester.path / "job2")
    _replace_obtained(
        pytester.path / "job2", "test_foo/obtained/test_changed.txt", "other"
    )

    result = pytester.runpytest("--regen-from=job1", "--regen-from=job2")
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(
        ["skipped test_foo/test_changed.txt (the artifacts disagree *)"]
    )
    assert (mismatching_tests / "test_changed.txt").read_text() == "old"


def test_regen_from_applies_agreeing_artifacts(
    pytester: pytest.Pytester, mismatching_tests: Path
) -> None:
    """
    CI jobs that failed the same way, the usual case when passing several of them, do
    not count as a conflict.
    """
    pytester.runpytest("--regression-artifacts=job1", "-k", "test_changed")
    shutil.copytree(pytester.path / "job1", pytester.path / "job2")

    result = pytester.runpytest("--regen-from=job1", "--regen-from=job2")
    assert result.ret == pytest.ExitCode.OK
    assert (mismatching_tests / "test_changed.txt").read_text() == "new"


def test_regen_from_skips_checks_sharing_a_reference(pytester: pytest.Pytester) -> None:
    """
    Checks sharing a reference overwrite each other's obtained copy, so the one left in
    the artifacts may not be what every check obtained.
    """
    pytester.makepyfile(test_foo="""
        import pytest

        @pytest.mark.parametrize("value", ["new1", "new2"])
        def test_shared(file_regression, value):
            file_regression.check(value, basename="shared", extension=".txt")
        """)
    reference = pytester.mkdir("test_foo") / "shared.txt"
    reference.write_text("old")
    pytester.runpytest("--regression-artifacts=artifacts")

    result = pytester.runpytest("--regen-from=artifacts")
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(
        ["skipped test_foo/shared.txt (the artifacts disagree *)"]
    )
    assert reference.read_text() == "old"


def test_regen_from_round_trips_binary_files(pytester: pytest.Pytester) -> None:
    """
    Images, the main use case, must be copied and applied byte for byte, with no
    newline translation.
    """
    old = b"\x89PNG\r\n\x1a\n\x00\xff old"
    new = b"\x89PNG\r\n\x1a\n\x00\xff new"
    pytester.makepyfile(test_foo=f"""
        def test_image(file_regression):
            file_regression.check({new!r}, binary=True, extension=".png")
        """)
    reference = pytester.mkdir("test_foo") / "test_image.png"
    reference.write_bytes(old)
    pytester.runpytest("--regression-artifacts=artifacts")
    artifacts = pytester.path / "artifacts/test_foo"
    assert (artifacts / "expected/test_image.png").read_bytes() == old
    assert (artifacts / "obtained/test_image.png").read_bytes() == new

    result = pytester.runpytest("--regen-from=artifacts")
    assert result.ret == pytest.ExitCode.OK
    assert reference.read_bytes() == new


def _collect_artifacts(
    pytester: pytest.Pytester, name: str, *, expected: bytes | None, obtained: bytes
) -> Path:
    """
    Collect into the directory `name` the artifacts of a check that failed with exactly
    these contents (`expected` is `None` for a missing reference), and return its
    reference, as the failed run left it.
    """
    pytester.makepyfile(test_foo=f"""
        def test_text(file_regression):
            file_regression.check({obtained!r}, binary=True, extension=".txt")
        """)
    reference = pytester.path / "test_foo/test_text.txt"
    reference.parent.mkdir(exist_ok=True)
    if expected is not None:
        reference.write_bytes(expected)
    else:
        reference.unlink(missing_ok=True)
    pytester.runpytest_subprocess(f"--regression-artifacts={name}")
    return reference


@pytest.mark.parametrize(
    "ci_newline, local_newline", [(b"\n", b"\r\n"), (b"\r\n", b"\n")]
)
def test_regen_from_ignores_line_endings(
    pytester: pytest.Pytester, ci_newline: bytes, local_newline: bytes
) -> None:
    """
    Git may check out the references with CRLF on Windows and LF elsewhere: artifacts
    collected on another platform still apply, and the reference keeps its local line
    endings.
    """
    reference = _collect_artifacts(
        pytester,
        "artifacts",
        expected=b"a" + ci_newline + b"old" + ci_newline,
        obtained=b"a" + ci_newline + b"new" + ci_newline,
    )
    reference.write_bytes(b"a" + local_newline + b"old" + local_newline)

    result = pytester.runpytest("--regen-from=artifacts")
    assert result.ret == pytest.ExitCode.OK
    result.stdout.fnmatch_lines(["updated test_foo/test_text.txt"])
    assert reference.read_bytes() == b"a" + local_newline + b"new" + local_newline

    result = pytester.runpytest("--regen-from=artifacts")
    assert result.ret == pytest.ExitCode.OK
    result.stdout.fnmatch_lines(["unchanged test_foo/test_text.txt"])


@pytest.mark.parametrize("local", [b"old\n", b"old\r\n"])
def test_regen_from_applies_artifacts_differing_in_line_endings(
    pytester: pytest.Pytester, local: bytes
) -> None:
    """
    Jobs of different platforms that failed the same way do not count as a conflict.
    """
    _collect_artifacts(pytester, "linux", expected=b"old\n", obtained=b"new\n")
    reference = _collect_artifacts(
        pytester, "windows", expected=b"old\r\n", obtained=b"new\r\n"
    )
    reference.write_bytes(local)

    result = pytester.runpytest("--regen-from=linux", "--regen-from=windows")
    assert result.ret == pytest.ExitCode.OK
    assert reference.read_bytes() == local.replace(b"old", b"new")


def test_regen_from_applies_changes_in_line_endings(pytester: pytest.Pytester) -> None:
    """
    When the check failed because of the line endings themselves, they are applied.
    """
    reference = _collect_artifacts(
        pytester, "artifacts", expected=b"a\r\n", obtained=b"a\n"
    )
    result = pytester.runpytest("--regen-from=artifacts")
    assert result.ret == pytest.ExitCode.OK
    result.stdout.fnmatch_lines(["updated test_foo/test_text.txt"])
    assert reference.read_bytes() == b"a\n"


@pytest.mark.parametrize(
    "expected, obtained, updated",
    [
        pytest.param(b"old\n", b"new\r\n", b"new\n", id="lf"),
        pytest.param(b"old\r\n", b"new\n", b"new\r\n", id="crlf"),
        pytest.param(b"1\r\n2\n", b"3\r\n4\n", b"3\r\n4\n", id="mixed"),
    ],
)
def test_regen_from_keeps_line_endings_the_check_did_not(
    pytester: pytest.Pytester, expected: bytes, obtained: bytes, updated: bytes
) -> None:
    """
    Checks write text files with the line endings of the platform, which may not be the
    ones of the reference even in CI (e.g. `eol=lf` on Windows). A reference mixing them
    has none to keep.
    """
    reference = _collect_artifacts(
        pytester, "artifacts", expected=expected, obtained=obtained
    )
    result = pytester.runpytest("--regen-from=artifacts")
    assert result.ret == pytest.ExitCode.OK
    assert reference.read_bytes() == updated


@pytest.mark.parametrize("order", [["linux", "windows"], ["windows", "linux"]])
def test_regen_from_creates_references_with_native_line_endings(
    pytester: pytest.Pytester, order: list[str]
) -> None:
    """
    A new reference has no line endings to keep, so with artifacts of several platforms
    those of the current one are used, whatever the order of the options.
    """
    _collect_artifacts(pytester, "linux", expected=None, obtained=b"new\n")
    reference = _collect_artifacts(
        pytester, "windows", expected=None, obtained=b"new\r\n"
    )
    reference.unlink()

    result = pytester.runpytest(*(f"--regen-from={name}" for name in order))
    assert result.ret == pytest.ExitCode.OK
    result.stdout.fnmatch_lines(["created test_foo/test_text.txt"])
    assert reference.read_bytes() == b"new" + os.linesep.encode()


def test_regen_from_ignores_line_endings_of_any_artifact(
    pytester: pytest.Pytester,
) -> None:
    """
    It is enough that one of the artifacts expected the local contents, also when they
    only match by ignoring line endings.
    """
    _collect_artifacts(pytester, "job1", expected=b"older\n", obtained=b"new\n")
    reference = _collect_artifacts(
        pytester, "job2", expected=b"old\n", obtained=b"new\n"
    )
    reference.write_bytes(b"old\r\n")

    result = pytester.runpytest("--regen-from=job1", "--regen-from=job2")
    assert result.ret == pytest.ExitCode.OK
    assert reference.read_bytes() == b"new\r\n"


def test_regen_from_replaces_text_with_binary(pytester: pytest.Pytester) -> None:
    """
    The line endings of a text reference are not applied to an obtained binary file, as
    that would corrupt it.
    """
    reference = _collect_artifacts(
        pytester, "artifacts", expected=b"old\n", obtained=b"\0\n new\n"
    )
    reference.write_bytes(b"old\r\n")

    result = pytester.runpytest("--regen-from=artifacts")
    assert result.ret == pytest.ExitCode.OK
    assert reference.read_bytes() == b"\0\n new\n"


def test_regen_from_does_not_ignore_lone_carriage_returns(
    pytester: pytest.Pytester,
) -> None:
    """
    Only CRLF and LF are equivalent: Git never converts a lone CR, so it is a change.
    """
    reference = _collect_artifacts(
        pytester, "artifacts", expected=b"a\rold\n", obtained=b"a\rnew\n"
    )
    reference.write_bytes(b"a\nold\n")

    result = pytester.runpytest("--regen-from=artifacts")
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(["skipped test_foo/test_text.txt (changed locally *)"])


def test_regen_from_compares_line_endings_of_binary_files(
    pytester: pytest.Pytester,
) -> None:
    """
    In binary files the same bytes are not line endings, so any difference is a change.
    """
    reference = _collect_artifacts(
        pytester, "artifacts", expected=b"\0\n old", obtained=b"\0\n new"
    )
    reference.write_bytes(b"\0\r\n old")

    result = pytester.runpytest("--regen-from=artifacts")
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(["skipped test_foo/test_text.txt (changed locally *)"])
    assert reference.read_bytes() == b"\0\r\n old"


def test_regen_from_runs_from_a_subdirectory(
    pytester: pytest.Pytester, mismatching_tests: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The references are applied relative to the rootdir, while the artifacts path is
    relative to where pytest was invoked, like any other command-line path.
    """
    pytester.makeini("[pytest]")
    pytester.runpytest("--regression-artifacts=artifacts", "-k", "test_changed")
    monkeypatch.chdir(pytester.mkdir("sub"))

    result = pytester.runpytest("--regen-from=../artifacts")
    assert result.ret == pytest.ExitCode.OK
    assert (mismatching_tests / "test_changed.txt").read_text() == "new"


def test_exports_every_failed_check_as_it_happens(pytester: pytest.Pytester) -> None:
    """
    Checks are exported when they fail, whatever the test's outcome: also when the
    test catches the failure or is expected to fail, and only the failing check of a
    test with several.
    """
    pytester.makepyfile(test_foo="""
        import pytest

        def test_caught(file_regression):
            with pytest.raises(AssertionError):
                file_regression.check("new", extension=".txt")

        @pytest.mark.xfail
        def test_xfail(file_regression):
            file_regression.check("new", extension=".txt")

        def test_partial(file_regression):
            file_regression.check("same", basename="partial_same", extension=".txt")
            file_regression.check("new", basename="partial_changed", extension=".txt")
        """)
    datadir = pytester.mkdir("test_foo")
    for name in ["test_caught", "test_xfail", "partial_changed"]:
        (datadir / f"{name}.txt").write_text("old")
    (datadir / "partial_same.txt").write_text("same")

    result = pytester.runpytest("--regression-artifacts=artifacts")
    result.assert_outcomes(passed=1, failed=1, xfailed=1)
    assert _read_tree(pytester.path / "artifacts/test_foo") == {
        "expected/test_caught.txt": "old",
        "obtained/test_caught.txt": "new",
        "expected/test_xfail.txt": "old",
        "obtained/test_xfail.txt": "new",
        "expected/partial_changed.txt": "old",
        "obtained/partial_changed.txt": "new",
    }


def test_regen_from_refuses_references_outside_rootdir(
    pytester: pytest.Pytester,
) -> None:
    """
    The index comes from a downloaded file, so it must not be able to write anywhere
    outside the repository.
    """
    artifacts = pytester.mkdir("artifacts")
    (artifacts / "obtained.txt").write_text("evil")
    index = {
        "version": 1,
        "entries": [
            {
                "nodeid": "test_foo.py::test_evil",
                "reference": "../evil.txt",
                "expected": None,
                "obtained": "obtained.txt",
                "obtained_sha256": _sha256("evil"),
            }
        ],
    }
    (artifacts / "regression-index-main.json").write_text(json.dumps(index))

    result = pytester.runpytest("--regen-from=artifacts")
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(["skipped ../evil.txt (outside the rootdir)"])
    assert not (pytester.path.parent / "evil.txt").exists()


def test_regen_from_refuses_files_outside_the_artifacts(
    pytester: pytest.Pytester, mismatching_tests: Path
) -> None:
    """
    A crafted index must not be able to copy an arbitrary local file into the
    repository by pointing its obtained (or expected) path outside the artifacts.
    """
    secret = pytester.path.parent / "secret.txt"
    secret.write_text("secret")
    artifacts = pytester.mkdir("artifacts")
    index = {
        "version": 1,
        "entries": [
            {
                "nodeid": "test_foo.py::test_changed",
                "reference": "test_foo/test_changed.txt",
                "expected": "../test_foo/test_changed.txt",
                "obtained": "../../secret.txt",
                "obtained_sha256": _sha256("secret"),
            }
        ],
    }
    (artifacts / "regression-index-main.json").write_text(json.dumps(index))

    result = pytester.runpytest("--regen-from=artifacts")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*invalid index*path outside the artifacts*"])
    assert (mismatching_tests / "test_changed.txt").read_text() == "old"


@pytest.mark.parametrize(
    "source, contents, error",
    [
        ("empty", None, "no regression-index-*.json found in*empty"),
        ("missing.zip", "", "not a directory or zip file*missing.zip"),
        ("notes.txt", "not a zip", "not a directory or zip file*notes.txt"),
        ("broken", "{not json", "invalid index*regression-index-main.json*"),
        ("incomplete", '{"entries": [{}]}', "invalid index*regression-index-main.json*"),
    ],
)
def test_regen_from_reports_bad_sources(
    pytester: pytest.Pytester, source: str, contents: str | None, error: str
) -> None:
    """
    A wrong path or a broken index is a usage error naming the culprit, rather than a
    silent no-op or a traceback.
    """
    if source in ("empty", "broken", "incomplete"):
        directory = pytester.mkdir(source)
        if contents is not None:
            (directory / "regression-index-main.json").write_text(contents)
    elif source == "notes.txt":
        (pytester.path / source).write_text(contents or "")
    result = pytester.runpytest(f"--regen-from={source}")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines([f"*{error}"])
