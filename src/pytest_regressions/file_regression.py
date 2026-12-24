import os
from collections.abc import Callable
from copy import copy
from functools import cached_property
from functools import partial
from pathlib import Path
from typing import Optional
from typing import TYPE_CHECKING

import pytest

from .common import check_text_files
from .common import perform_regression_check
from .common import resolve_check_paths

if TYPE_CHECKING:
    from pytest_datadir.plugin import LazyDataDir


class FileRegressionFixture:
    """
    Implementation of `file_regression` fixture.
    """

    def __init__(
        self,
        datadir: "LazyDataDir | None",
        original_datadir: Path,
        request: pytest.FixtureRequest,
    ) -> None:
        self.request = request
        if datadir is not None:
            self.datadir = datadir
        self.original_datadir = original_datadir
        self.force_regen = False
        self.with_test_class_names = False
        self.regen_all: bool | None = None

    @cached_property
    def datadir(self) -> "LazyDataDir":
        # Requesting lazy_datadir creates a tmp_path even on an exact match.
        # Defer it until we need the fallback comparison.
        datadir: LazyDataDir = self.request.getfixturevalue("lazy_datadir")
        return datadir

    def copy(
        self,
        *,
        regen_all: bool | None = None,
        with_test_class_names: bool | None = None,
        force_regen: bool | None = None,
    ) -> "FileRegressionFixture":
        """Return a shallow copy with optional changes to its settings.

        Omitted arguments and ``None`` preserve the original fixture's settings.

        :param regen_all: Enable or disable the behavior of ``--regen-all``.
        :param with_test_class_names: Set whether the fixture adds the test class
            name to expected filenames.
        :param force_regen: Set whether the fixture updates expected files on mismatch.
        """
        fixture = copy(self)
        if regen_all is not None:
            fixture.regen_all = regen_all
        if with_test_class_names is not None:
            fixture.with_test_class_names = with_test_class_names
        if force_regen is not None:
            fixture.force_regen = force_regen
        return fixture

    def check(
        self,
        contents: str | bytes,
        encoding: str | None = None,
        extension: str = ".txt",
        newline: str | None = None,
        basename: str | None = None,
        fullpath: Optional["os.PathLike[str]"] = None,
        binary: bool = False,
        obtained_filename: Optional["os.PathLike[str]"] = None,
        check_fn: Callable[[Path, Path], None] | None = None,
    ) -> None:
        """
        Checks the contents against a previously recorded version, or generate a new file.

        :param contents: content of the file to be verified as text or bytes.
        :param encoding: Encoding used to write file, if any.
        :param extension: Extension of file.
        :param newline: See `io.open` docs.
        :param binary: If the provided content is binary or text.
        :param obtained_filename: separate path to write the obtained file.
        :param check_fn: a function with signature ``(obtained_filename, expected_filename)`` that should read
            both files and raise AssertionError if they differ. The expected file is the recorded reference.
            If not given, use internal function which compares text using :py:mod:`difflib`.
        """
        __tracebackhide__ = True

        if binary and encoding:
            raise ValueError(
                "Only binary ({!r}) or encoding ({!r}) parameters must be passed at the same time.".format(
                    binary, encoding
                )
            )

        if binary:
            assert isinstance(contents, bytes), (
                "Expected bytes contents but received type {}".format(
                    type(contents).__name__
                )
            )
        else:
            assert isinstance(contents, str), (
                "Expected text/unicode contents but received type {}".format(
                    type(contents).__name__
                )
            )

        user_supplied_check_fn = check_fn is not None
        if check_fn is None:
            if binary:

                def check_fn(obtained_filename: Path, expected_filename: Path) -> None:
                    if obtained_filename.read_bytes() != expected_filename.read_bytes():
                        raise AssertionError(
                            "Binary files {} and {} differ.".format(
                                obtained_filename, expected_filename
                            )
                        )

            else:
                check_fn = partial(check_text_files, encoding=encoding)

        def dump_fn(filename: Path) -> None:
            mode = "wb" if binary else "w"
            with open(str(filename), mode, encoding=encoding, newline=newline) as f:
                f.write(contents)

        regen_all = self.regen_all
        if regen_all is None:
            regen_all = self.request.config.getoption("regen_all")

        if (
            not user_supplied_check_fn
            and not self.force_regen
            and not self.request.config.getoption("force_regen")
            and not regen_all
        ):
            reference_path = resolve_check_paths(
                original_datadir=self.original_datadir,
                request=self.request,
                extension=extension,
                basename=basename,
                fullpath=fullpath,
                with_test_class_names=self.with_test_class_names,
            ).reference
            if reference_path.is_file():
                if binary:
                    assert isinstance(contents, bytes)
                    contents_bytes = contents
                else:
                    assert isinstance(contents, str)
                    contents_bytes = contents.encode(encoding or "utf-8")
                # If the recorded reference matches the given contents exactly,
                # we can skip all the diff/match machinery (#240).
                if reference_path.read_bytes() == contents_bytes:
                    return

        assert check_fn is not None
        perform_regression_check(
            datadir=self.datadir,
            original_datadir=self.original_datadir,
            request=self.request,
            check_fn=check_fn,
            dump_fn=dump_fn,
            extension=extension,
            basename=basename,
            fullpath=fullpath,
            force_regen=self.force_regen,
            with_test_class_names=self.with_test_class_names,
            obtained_filename=obtained_filename,
            regen_all=regen_all,
        )

    # non-PEP 8 alias used internally at ESSS
    Check = check
