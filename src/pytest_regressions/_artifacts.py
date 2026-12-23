"""
Collects the files of failed regression checks (`--regression-artifacts`) and applies
them back onto the repository (`--regen-from`), so a CI failure can be inspected and
accepted without reproducing it locally.
"""

import dataclasses
import fnmatch
import hashlib
import json
import os
import shutil
import zipfile
from collections.abc import Callable
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from pathlib import PurePosixPath
from typing import Self
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from _pytest.terminal import TerminalReporter

_INDEX_PATTERN = "regression-index-*.json"
_INDEX_VERSION = 1
_COPIES_FOLDERS = ("expected", "obtained")


@dataclass(frozen=True)
class _IndexEntry:
    """One failed check, as listed in an index file."""

    nodeid: str
    reference: str
    """Path of the recorded reference, relative to the rootdir."""

    expected: str | None
    """Copy of the reference, relative to the artifacts directory; `None` if it did not
    exist yet."""

    obtained: str
    """Copy of the obtained file, relative to the artifacts directory."""

    obtained_sha256: str
    """Digest of the obtained file, as checks sharing a reference overwrite its copy."""


class ArtifactsRecorder:
    """
    Copies the files of failed checks into the artifacts directory, under `expected/`
    and `obtained/` folders placed at the reference's directory relative to the rootdir.

    Each pytest process (xdist worker or not) writes its own index file, so concurrent
    workers never write to the same file; `--regen-from` reads all of them.
    """

    def __init__(self, directory: Path, rootdir: Path, worker: str) -> None:
        self.directory = directory
        self._rootdir = rootdir
        self._index = directory / f"regression-index-{worker}.json"
        self._entries: list[_IndexEntry] = []
        self._previous_indexes = self._get_index_times()

    def record(
        self, nodeid: str, reference: Path, expected: Path | None, obtained: Path
    ) -> None:
        """
        Copy the files right away, before a later check can overwrite them, and rewrite
        the index so it stays usable if the session crashes.

        References outside the rootdir are ignored: there is nowhere to apply them back.
        """
        try:
            relative = reference.resolve().relative_to(self._rootdir)
        except ValueError:
            # Outside the rootdir there is no path to mirror, nor to apply it back to.
            return
        folder = self.directory / relative.parent
        expected_artifact = None
        if expected is not None:
            expected_artifact = self._save_artifact(
                expected, folder / "expected" / relative.name
            )
        obtained_artifact = self._save_artifact(
            obtained, folder / "obtained" / relative.name
        )
        self._entries.append(
            _IndexEntry(
                nodeid=nodeid,
                reference=relative.as_posix(),
                expected=expected_artifact,
                obtained=obtained_artifact,
                obtained_sha256=hashlib.sha256(obtained.read_bytes()).hexdigest(),
            )
        )
        contents = {
            "version": _INDEX_VERSION,
            "entries": [dataclasses.asdict(entry) for entry in self._entries],
        }
        # Replaced atomically, so a killed worker never leaves a truncated index.
        temporary = self._index.with_name(self._index.name + ".tmp")
        temporary.write_text(json.dumps(contents, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, self._index)

    def saved_any(self) -> bool:
        """
        Whether any process of this session saved artifacts.

        Looks for indexes on disk rather than at this recorder's entries, as with xdist
        the failures are recorded by the workers. Indexes unchanged since this
        session started were left by previous sessions.
        """
        return bool(self._get_index_times().items() - self._previous_indexes.items())

    def _get_index_times(self) -> dict[str, int]:
        """Return the modification time of each index in the artifacts directory."""
        return {
            path.name: path.stat().st_mtime_ns
            for path in self.directory.glob(_INDEX_PATTERN)
        }

    def _save_artifact(self, source: Path, destination: Path) -> str:
        """
        Copy `source` to `destination`, returning its path relative to the artifacts
        directory, as the index stores it.
        """
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        return destination.relative_to(self.directory).as_posix()


_RECORDER_KEY = pytest.StashKey[ArtifactsRecorder]()


def register_recorder(config: pytest.Config) -> None:
    """
    Set up the recording of failed checks if `--regression-artifacts` was given.

    The directory is left alone until a check fails: a successful session does not create
    it, and cleaning up what a previous session left there is up to the user.

    Directories named like the folders of the copies are refused, as `--regen-from` would
    miss their indexes when given a parent directory (see `_is_index`).
    """
    directory = config.getoption("regression_artifacts")
    if directory is None:
        return
    directory = config.invocation_params.dir / directory
    if directory.name in _COPIES_FOLDERS:
        raise pytest.UsageError(
            f"--regression-artifacts: the directory cannot be named {directory.name!r}"
        )
    workerinput = getattr(config, "workerinput", None)
    worker = "main" if workerinput is None else workerinput["workerid"]
    config.stash[_RECORDER_KEY] = ArtifactsRecorder(
        directory, config.rootpath.resolve(), worker
    )


def report_saved_artifacts(terminalreporter: "TerminalReporter") -> None:
    """Tell where the artifacts were saved, as pytest does for `--junitxml`."""
    recorder = terminalreporter.config.stash.get(_RECORDER_KEY, None)
    if recorder is not None and recorder.saved_any():
        terminalreporter.write_sep(
            "-", f"regression artifacts saved in: {recorder.directory}"
        )


def record_failed_check(
    request: pytest.FixtureRequest,
    reference: Path,
    expected: Path | None,
    obtained: Path,
) -> None:
    """
    Record a failed check if `--regression-artifacts` was given, otherwise do nothing.
    """
    recorder = request.config.stash.get(_RECORDER_KEY, None)
    if recorder is not None:
        recorder.record(request.node.nodeid, reference, expected, obtained)


@dataclass(frozen=True)
class _Candidate:
    """An index entry, with the contents of its files read from the artifacts."""

    reference: str
    expected: bytes | None
    obtained: bytes
    obtained_sha256: str

    @classmethod
    def from_index(
        cls, contents: bytes, read: Callable[[str], bytes], name: str
    ) -> Sequence[Self]:
        """
        Parse an index, reading the `expected`/`obtained` files it lists through `read`,
        which maps a path stored in the index, relative to the index's folder, to that
        file's contents (from a directory or a zip).
        """
        try:
            index = json.loads(contents)
            return [
                cls(
                    reference=entry["reference"],
                    expected=(
                        None if entry["expected"] is None else read(entry["expected"])
                    ),
                    obtained=read(entry["obtained"]),
                    obtained_sha256=entry["obtained_sha256"],
                )
                for entry in index["entries"]
            ]
        except (ValueError, LookupError, TypeError, OSError) as error:
            raise pytest.UsageError(f"--regen-from: invalid index {name}: {error!r}")

    @classmethod
    def from_dir_or_zip(cls, source: Path) -> Sequence[Self]:
        """
        Read the indexes found at any depth of `source`, a directory or a zip file, as
        it may hold the artifacts of several sessions, among other files.
        """
        candidates: list[Self] = []
        found = False
        if source.is_dir():
            for index in sorted(source.rglob(_INDEX_PATTERN)):
                if not _is_index(PurePosixPath(index.relative_to(source).as_posix())):
                    continue
                found = True

                def read_file(name: str, root: Path = index.parent.resolve()) -> bytes:
                    # The index may come from an untrusted CI run, e.g. of a pull request.
                    path = (root / name).resolve()
                    if not path.is_relative_to(root):
                        raise ValueError(f"path outside the artifacts: {name}")
                    return path.read_bytes()

                candidates += cls.from_index(index.read_bytes(), read_file, str(index))
        elif zipfile.is_zipfile(source):
            with zipfile.ZipFile(source) as archive:
                for member in sorted(map(PurePosixPath, archive.namelist())):
                    if not _is_index(member):
                        continue
                    found = True

                    def read_member(
                        name: str, base: PurePosixPath = member.parent
                    ) -> bytes:
                        return archive.read(str(base / name))

                    candidates += cls.from_index(
                        archive.read(str(member)), read_member, f"{source}:{member}"
                    )
        else:
            raise pytest.UsageError(
                f"--regen-from: not a directory or zip file: {source}"
            )
        if not found:
            raise pytest.UsageError(
                f"--regen-from: no {_INDEX_PATTERN} found in {source}"
            )
        return candidates


def _is_index(path: PurePosixPath) -> bool:
    """
    Whether `path`, relative to the `--regen-from` source, is an index, and not the copy of
    a reference named like one: copies are always in an `expected` or `obtained` folder,
    names `--regression-artifacts` refuses for its directory.
    """
    return (
        fnmatch.fnmatch(path.name, _INDEX_PATTERN)
        and path.parent.name not in _COPIES_FOLDERS
    )


def _normalize_newlines(contents: bytes) -> bytes:
    """
    Convert CRLF line endings to LF, unless `contents` looks binary, i.e. has NUL bytes
    (similar to Git's heuristic).
    """
    return contents if b"\0" in contents else contents.replace(b"\r\n", b"\n")


def _get_newline(contents: bytes) -> bytes | None:
    """
    The line ending of `contents`, `None` if it has none, mixes them or looks binary.
    """
    crlf, lf = contents.count(b"\r\n"), contents.count(b"\n")
    if b"\0" in contents or lf == 0 or crlf not in (0, lf):
        return None
    return b"\r\n" if crlf else b"\n"


class _SkipReference(Exception):
    """
    A reference cannot be regenerated, for the reason given as the message.
    """


def _get_new_contents(candidates: Sequence[_Candidate], current: bytes | None) -> bytes:
    """
    Return what a reference must hold to accept its `candidates`, given its `current`
    contents (`None` if it does not exist), which are returned if already up to date.
    """
    obtained = {_normalize_newlines(candidate.obtained) for candidate in candidates}
    if len(obtained) > 1 or any(
        hashlib.sha256(candidate.obtained).hexdigest() != candidate.obtained_sha256
        for candidate in candidates
    ):
        raise _SkipReference("the artifacts disagree on its obtained contents")

    exact = [candidate for candidate in candidates if candidate.expected == current]
    if current is None:
        if not exact:
            raise _SkipReference(
                "missing locally, is the rootdir the same as when collected?"
            )
        # Prefer the line endings of this platform, whatever the order of the artifacts.
        native = os.linesep.encode()
        exact.sort(key=lambda candidate: _get_newline(candidate.obtained) != native)
        return exact[0].obtained

    if _normalize_newlines(current) in obtained:
        # With an exact match, the line endings themselves are what the check failed for.
        return exact[0].obtained if exact else current

    if not any(
        candidate.expected is not None
        and _normalize_newlines(candidate.expected) == _normalize_newlines(current)
        for candidate in candidates
    ):
        raise _SkipReference("changed locally since the artifacts were collected")

    contents = (exact or candidates)[0].obtained
    newline = _get_newline(current)
    if newline is None or b"\0" in contents:
        return contents
    return _normalize_newlines(contents).replace(b"\n", newline)


def regen_from(config: pytest.Config, sources: Sequence[Path]) -> int:
    """
    Overwrite each failed or missing reference with the obtained file from the
    artifacts, and return the exit code: non-zero if any file had to be skipped.

    A reference is skipped instead of overwritten when its local contents are not the
    expected ones the artifacts were collected against (it changed since), when it is
    missing locally but was not in CI, when the artifacts disagree on what was obtained
    for it (e.g. different CI jobs, or checks sharing the reference), or when it lies
    outside the rootdir (the index comes from a downloaded file).

    Text files differing only in line endings count as equal, as Git may check them out
    differently in CI. An updated reference keeps its line endings, unless they are the
    only difference between the expected and obtained files.
    """
    rootdir = config.rootpath.resolve()
    by_reference: dict[str, list[_Candidate]] = {}
    for source in sources:
        for candidate in _Candidate.from_dir_or_zip(
            config.invocation_params.dir / source
        ):
            by_reference.setdefault(candidate.reference, []).append(candidate)

    skipped = 0
    for reference, candidates in sorted(by_reference.items()):
        destination = (rootdir / reference).resolve()
        try:
            if not destination.is_relative_to(rootdir):
                raise _SkipReference("outside the rootdir")
            current = destination.read_bytes() if destination.is_file() else None
            contents = _get_new_contents(candidates, current)
        except _SkipReference as reason:
            print(f"skipped {reference} ({reason})")
            skipped += 1
            continue
        if contents == current:
            print(f"unchanged {reference}")
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(contents)
        print(f"{'updated' if current is not None else 'created'} {reference}")
    return pytest.ExitCode.TESTS_FAILED if skipped else pytest.ExitCode.OK
