import difflib
import os
from collections.abc import Callable
from collections.abc import MutableMapping
from collections.abc import MutableSequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from typing import Optional
from typing import TYPE_CHECKING
from typing import TypeVar
from typing import Union

import pytest

from ._artifacts import record_failed_check

if TYPE_CHECKING:
    from pytest_datadir.plugin import LazyDataDir


def import_error_message(libname: str) -> str:
    return f"'{libname}' library is an optional dependency and must be installed explicitly when the fixture 'check' is used"


def check_text_files(
    obtained_fn: "os.PathLike[str]",
    expected_fn: "os.PathLike[str]",
    fix_callback: Callable[[list[str]], list[str]] = lambda x: x,
    encoding: str | None = None,
) -> None:
    """
    Compare two files contents. If the files differ, show the diff and write a nice HTML
    diff file into the data directory.

    :param obtained_fn: path to obtained file during current testing.

    :param expected_fn: path to the expected file, obtained from previous testing.

    :param encoding: encoding used to open the files.

    :param fix_callback:
        A callback to "fix" the contents of the obtained (first) file.
        This callback receives a list of strings (lines) and must also return a list of lines,
        changed as needed.
        The resulting lines will be used to compare with the contents of expected_fn.
    """
    __tracebackhide__ = True

    obtained_fn = Path(obtained_fn)
    expected_fn = Path(expected_fn)
    obtained_lines = fix_callback(obtained_fn.read_text(encoding=encoding).splitlines())
    expected_lines = expected_fn.read_text(encoding=encoding).splitlines()

    if obtained_lines != expected_lines:
        diff_lines = list(
            difflib.unified_diff(expected_lines, obtained_lines, lineterm="")
        )
        if len(diff_lines) <= 500:
            html_fn = obtained_fn.with_suffix(".diff.html")
            try:
                differ = difflib.HtmlDiff()
                html_diff = differ.make_file(
                    fromlines=expected_lines,
                    fromdesc=str(expected_fn),
                    tolines=obtained_lines,
                    todesc=str(obtained_fn),
                )
            except Exception as e:
                html_msg = "(failed to generate html diff: %s)" % e
            else:
                if html_fn.exists() and (
                    html_fn.samefile(expected_fn) or html_fn.samefile(obtained_fn)
                ):
                    html_msg = "(skipped to avoid overwriting a file being compared)"
                else:
                    html_fn.write_text(html_diff, encoding="UTF-8")
                    html_msg = str(html_fn)

            diff = ["FILES DIFFER:", str(expected_fn), str(obtained_fn)]
            diff += ["HTML DIFF: %s" % html_msg]
            diff += diff_lines
            raise AssertionError("\n".join(diff))
        else:
            # difflib has exponential scaling and for thousands of lines it starts to take minutes to render
            # the HTML diff.
            msg = [
                "Files are different, but diff is too big ({} lines)".format(
                    len(diff_lines)
                ),
                f"- obtained: {obtained_fn}",
                f"- expected: {expected_fn}",
            ]
            raise AssertionError("\n".join(msg))


@dataclass(frozen=True)
class _ResolvedCheckPaths:
    reference: Path
    basename: str


def resolve_check_paths(
    original_datadir: Path,
    request: pytest.FixtureRequest,
    extension: str,
    basename: str | None = None,
    fullpath: Optional["os.PathLike[str]"] = None,
    with_test_class_names: bool = False,
) -> _ResolvedCheckPaths:
    """Resolve the recorded reference path and basename for a regression check."""
    import re

    assert not (basename and fullpath), "pass either basename or fullpath, but not both"

    with_test_class_names = with_test_class_names or request.config.getoption(
        "with_test_class_names"
    )
    if basename is None:
        if (request.node.cls is not None) and (with_test_class_names):
            basename = re.sub(r"[\W]", "_", request.node.cls.__name__) + "_"
        else:
            basename = ""
        basename += re.sub(r"[\W]", "_", request.node.name)

    reference = (
        Path(fullpath) if fullpath else original_datadir / (basename + extension)
    )
    return _ResolvedCheckPaths(reference, basename)


def perform_regression_check(
    datadir: "LazyDataDir | Path",
    original_datadir: Path,
    request: pytest.FixtureRequest,
    check_fn: Callable[[Path, Path], None],
    dump_fn: Callable[[Path], None],
    extension: str,
    basename: str | None = None,
    fullpath: Optional["os.PathLike[str]"] = None,
    force_regen: bool = False,
    with_test_class_names: bool = False,
    obtained_filename: Optional["os.PathLike[str]"] = None,
    dump_aux_fn: Callable[[Path], list[str]] = lambda filename: [],
    regen_all: bool | None = None,
) -> None:
    """
    The first run of this check records the reference file. Later runs compare the obtained
    file against that recorded reference.

    To update the recorded reference, enable the `force_regen` argument. Failed checks and missing references
    are also recorded for ``--regression-artifacts``.

    :param datadir: Directory for obtained files; for a ``LazyDataDir``, its ``tmp_path``.
    :param original_datadir: Data directory containing the recorded references.
    :param request: Pytest request object.
    :param check_fn: A function that receives as arguments, respectively, absolute path to
        obtained file and absolute path to the recorded reference. The obtained file is
        already written. The callback should read both files and raise AssertionError if
        their contents differ.
    :param dump_fn: A function that receive an absolute file path as argument. Implementor
        must dump file in this path.
    :param dump_aux_fn: A function that receives the same file path as ``dump_fn``, but may
        dump additional files to help diagnose this regression later (for example dumping image of
        3d views and plots to compare later). Must return the list of file names written (used to display).
    :param extension: Extension of files compared by this check.
    :param force_regen: if true it will regenerate the recorded reference.
    :param with_test_class_names: if true it will use the test class name (if any) to compose
        the basename.
    :param obtained_filename: path to write the obtained file, which must not be the
        recorded reference. Defaults to ``<basename>.obtained<extension>`` in ``datadir``.
    ..see: `data_regression.Check` for `basename` and `fullpath` arguments.
    """
    __tracebackhide__ = True

    paths = resolve_check_paths(
        original_datadir=original_datadir,
        request=request,
        extension=extension,
        basename=basename,
        fullpath=fullpath,
        with_test_class_names=with_test_class_names,
    )
    reference_filename = paths.reference

    def make_location_message(banner: str, filename: Path, aux_files: list[str]) -> str:
        msg = [banner, f"- {filename}"]
        if aux_files:
            msg.append("Auxiliary:")
            msg += [f"- {x}" for x in aux_files]
        return "\n".join(msg)

    force_regen = force_regen or request.config.getoption("force_regen")
    if regen_all is None:
        regen_all = request.config.getoption("regen_all")
    if regen_all:
        reference_filename.parent.mkdir(parents=True, exist_ok=True)
        dump_fn(reference_filename)
        dump_aux_fn(reference_filename)
    elif not reference_filename.is_file():
        reference_filename.parent.mkdir(parents=True, exist_ok=True)
        dump_fn(reference_filename)
        aux_created = dump_aux_fn(reference_filename)
        record_failed_check(request, reference_filename, None, reference_filename)

        msg = make_location_message(
            "File not found in data directory, created:",
            reference_filename,
            aux_created,
        )
        pytest.fail(msg)
    else:
        if obtained_filename is None:
            obtained_path = datadir / (paths.basename + ".obtained" + extension)
            obtained_path.parent.mkdir(parents=True, exist_ok=True)
        else:
            obtained_path = Path(obtained_filename)
        if obtained_path.exists() and obtained_path.samefile(reference_filename):
            raise ValueError(
                f"The obtained file must be separate from the recorded reference: {obtained_path}"
            )

        dump_fn(obtained_path)

        try:
            check_fn(obtained_path, reference_filename)
        except AssertionError:
            if force_regen:
                dump_fn(reference_filename)
                aux_created = dump_aux_fn(reference_filename)
                msg = make_location_message(
                    "Files differ and --force-regen set, regenerating file at:",
                    reference_filename,
                    aux_created,
                )
                pytest.fail(msg)
            else:
                dump_aux_fn(obtained_path)
                record_failed_check(
                    request, reference_filename, reference_filename, obtained_path
                )
                raise


T = TypeVar("T", bound=Union[MutableSequence[Any], MutableMapping[Any, Any]])


def round_digits_in_data(data: T, digits: int) -> T:
    """
    Recursively round the values of any float value in a collection to the given number of digits. The rounding is done in-place.

    :param data:
        The collection to round.

    :param digits:
        The number of digits to round to.

    :return:
        The collection with all float values rounded to the given precision.
        Note that the rounding is done in-place, so this return value only exists
        because we use the function recursively.
    """
    # Change the generator depending on the collection type.
    generator = enumerate(data) if isinstance(data, MutableSequence) else data.items()
    for k, v in generator:
        if isinstance(v, (MutableSequence, MutableMapping)):
            data[k] = round_digits_in_data(v, digits)
        elif isinstance(v, float):
            data[k] = round(v, digits)
        else:
            data[k] = v
    return data
