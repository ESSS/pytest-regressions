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

_INDEX_PATTERN = "index-*.json"
_INDEX_VERSION = 1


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
        self._index = directory / f"index-{worker}.json"
        self._entries: list[_IndexEntry] = []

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
        the failures are recorded by the workers. Any index found was written by this
        session, since the ones from previous sessions are deleted when it starts.
        """
        return any(self.directory.glob(_INDEX_PATTERN))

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

    Indexes left by a previous session are deleted, so `--regen-from` does not apply
    them too. Only the controller deletes them (or the single process without xdist):
    this runs in `pytest_configure`, before xdist starts the workers, so it never
    deletes a worker's index.
    """
    directory = config.getoption("regression_artifacts")
    if directory is None:
        return
    directory = config.invocation_params.dir / directory
    workerinput = getattr(config, "workerinput", None)
    if workerinput is None:
        for index in directory.glob(_INDEX_PATTERN):
            index.unlink()
        worker = "main"
    else:
        worker = workerinput["workerid"]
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
        which maps a path stored in the index to that file's contents (from a directory
        or a zip).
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
        Read the indexes at the root of `source`, a directory or a zip file (see
        `_get_zip_index_members` for the latter).
        """
        candidates: list[Self] = []
        found = False
        if source.is_dir():
            root = source.resolve()

            def read_file(name: str) -> bytes:
                # The index may come from an untrusted CI run, e.g. of a pull request.
                path = (root / name).resolve()
                if not path.is_relative_to(root):
                    raise ValueError(f"path outside the artifacts: {name}")
                return path.read_bytes()

            for index in sorted(source.glob(_INDEX_PATTERN)):
                found = True
                candidates += cls.from_index(index.read_bytes(), read_file, str(index))
        elif zipfile.is_zipfile(source):
            with zipfile.ZipFile(source) as archive:
                for member in _get_zip_index_members(archive):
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


def _get_zip_index_members(archive: zipfile.ZipFile) -> Sequence[PurePosixPath]:
    """
    Return the indexes at the root of the zip or, if there are none, inside its single
    top-level folder (as when the artifacts folder itself was zipped).

    Indexes are never looked for any deeper, where copies of references named like an
    index could be mistaken for one.
    """
    members = [PurePosixPath(name) for name in archive.namelist()]
    folders = [PurePosixPath(".")]
    top_level = {member.parts[0] for member in members}
    if len(top_level) == 1:
        folders.append(PurePosixPath(*top_level))
    for folder in folders:
        indexes = sorted(
            member
            for member in members
            if member.parent == folder and fnmatch.fnmatch(member.name, _INDEX_PATTERN)
        )
        if indexes:
            return indexes
    return []


def regen_from(config: pytest.Config, sources: Sequence[Path]) -> int:
    """
    Overwrite each failed or missing reference with the obtained file from the
    artifacts, and return the exit code: non-zero if any file had to be skipped.

    A reference is skipped instead of overwritten when its local contents are not the
    expected ones the artifacts were collected against (it changed since), when the
    artifacts disagree on what was obtained for it (e.g. different CI jobs, or checks
    sharing the reference), or when it lies outside the rootdir (the index comes from
    a downloaded file).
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
        if not destination.is_relative_to(rootdir):
            print(f"skipped {reference} (outside the rootdir)")
            skipped += 1
            continue
        obtained = {candidate.obtained for candidate in candidates}
        expected = {candidate.expected for candidate in candidates}
        current = destination.read_bytes() if destination.is_file() else None
        if len(obtained) > 1 or any(
            hashlib.sha256(candidate.obtained).hexdigest() != candidate.obtained_sha256
            for candidate in candidates
        ):
            problem = "the artifacts disagree on its obtained contents"
        elif current in obtained:
            print(f"unchanged {reference}")
            continue
        elif current is None and None not in expected:
            problem = "missing locally, is the rootdir the same as when collected?"
        elif current not in expected:
            problem = "changed locally since the artifacts were collected"
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(obtained.pop())
            print(f"{'updated' if current is not None else 'created'} {reference}")
            continue
        print(f"skipped {reference} ({problem})")
        skipped += 1
    return pytest.ExitCode.TESTS_FAILED if skipped else pytest.ExitCode.OK
