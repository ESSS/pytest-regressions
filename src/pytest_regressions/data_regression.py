import json
import os
import re
from collections.abc import Callable
from collections.abc import MutableMapping
from pathlib import Path
from typing import Any
from typing import assert_never
from typing import Optional
from typing import TYPE_CHECKING

import pytest
import yaml

from .common import check_text_files
from .common import FileFormat
from .common import perform_regression_check
from .common import round_digits_in_data

if TYPE_CHECKING:
    from pytest_datadir.plugin import LazyDataDir


class _DuplicateKeys(Exception):
    """A mapping has two keys with the same YAML representation."""


_Canonical = tuple[
    str, str, "str | tuple[_Canonical, ...] | tuple[tuple[_Canonical, _Canonical], ...]"
]


def _canonical(node: yaml.Node) -> _Canonical:
    """Hashable form of a YAML node: mapping order is ignored, tags and text are kept."""
    if isinstance(node, yaml.ScalarNode):
        return (node.id, node.tag, node.value)
    if isinstance(node, yaml.SequenceNode):
        return (node.id, node.tag, tuple(_canonical(item) for item in node.value))
    assert isinstance(node, yaml.MappingNode), (
        f"Unexpected YAML node {type(node).__name__} at line {node.start_mark.line + 1}"
    )
    entries = [(_canonical(key), _canonical(value)) for key, value in node.value]
    if len({key for key, _ in entries}) != len(entries):
        raise _DuplicateKeys()
    return (node.id, node.tag, tuple(sorted(entries)))


def _dump_yaml(data: Any) -> str:
    dumped: str = yaml.dump_all(
        [data],
        Dumper=RegressionYamlDumper,
        default_flow_style=False,
        allow_unicode=True,
        indent=2,
    )
    return dumped


def _dump_json(data: Any) -> str:
    dumped = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    # Escape the line breaks JSON allows in strings, which the text comparison would not
    # tell apart, and lone surrogates, which cannot be encoded.
    return re.sub(
        "[\x85\u2028\u2029\ud800-\udfff]", lambda m: f"\\u{ord(m[0]):04x}", dumped
    )


def _check_json_files(obtained: Path, expected: Path) -> None:
    __tracebackhide__ = True
    check_text_files(obtained, expected, encoding="UTF-8")


def _check_yaml_files(obtained: Path, expected: Path) -> None:
    """
    Compare the YAML node trees of both files, ignoring presentation: quoting, flow
    style, indentation, comments and mapping order.

    Unlike ``yaml.safe_load`` plus ``==``, this keeps scalar tags and text, so ``true``,
    ``1`` and ``1.0`` stay different. Anything else falls back to the text diff.
    """
    __tracebackhide__ = True
    actual = obtained.read_bytes()
    baseline = expected.read_bytes()
    if actual == baseline:
        return

    try:
        left = yaml.compose(actual, Loader=yaml.SafeLoader)
        right = yaml.compose(baseline, Loader=yaml.SafeLoader)
        if left is not None and right is not None:
            if _canonical(left) == _canonical(right):
                return
    except (yaml.YAMLError, RecursionError, _DuplicateKeys):
        # Duplicate keys, unparsable or cyclic YAML fall back to the text comparison.
        pass
    check_text_files(obtained, expected, encoding="UTF-8")


class DataRegressionFixture:
    """
    Implementation of `data_regression` fixture.
    """

    def __init__(
        self,
        datadir: "LazyDataDir",
        original_datadir: Path,
        request: pytest.FixtureRequest,
    ) -> None:
        self.request = request
        self.datadir = datadir
        self.original_datadir = original_datadir
        self.force_regen = False
        self.with_test_class_names = False

    def check(
        self,
        data_dict: MutableMapping[Any, Any],
        basename: str | None = None,
        fullpath: Optional["os.PathLike[str]"] = None,
        round_digits: int | None = None,
        format: FileFormat = FileFormat.YAML,
    ) -> None:
        """
        Checks the given dict against a previously recorded version, or generate a new file.

        The recorded YAML may be reformatted (indentation, quoting, flow style, mapping
        order, comments); only differences in the data fail the check. JSON files are
        compared as text, so there the order of the keys matters.

        :param data_dict: any dict serializable to the given ``format``.

        :param basename: basename of the file to test/record. If not given the name
            of the test is used.
            Use either `basename` or `fullpath`.

        :param fullpath: complete path to the recorded reference, overriding the default path
            under ``original_datadir``. Obtained files are still written to ``lazy_datadir``.

        :param round_digits:
            If given, round all floats in the dict to the given number of digits.

        :param format:
            Format of the recorded file, ``pytest_regressions.FileFormat.YAML`` (``.yml``,
            the default) or ``pytest_regressions.FileFormat.JSON`` (``.json``).
            JSON is written with ``json.dumps``, so keys become strings and NaN and
            infinite floats are written as ``NaN`` and ``Infinity``.

        ``basename`` and ``fullpath`` are exclusive.
        """
        __tracebackhide__ = True

        if round_digits is not None:
            round_digits_in_data(data_dict, round_digits)

        match format:
            case FileFormat.YAML:
                extension, serialize, check_fn = ".yml", _dump_yaml, _check_yaml_files
            case FileFormat.JSON:
                extension, serialize, check_fn = ".json", _dump_json, _check_json_files
            case _:
                assert_never(format)

        def dump(filename: Path) -> None:
            """Dump dict contents to the given filename"""
            dumped = serialize(data_dict).encode("utf-8")
            filename.write_bytes(dumped)

        perform_regression_check(
            datadir=self.datadir,
            original_datadir=self.original_datadir,
            request=self.request,
            check_fn=check_fn,
            dump_fn=dump,
            extension=extension,
            basename=basename,
            fullpath=fullpath,
            force_regen=self.force_regen,
            with_test_class_names=self.with_test_class_names,
        )

    # non-PEP 8 alias used internally at ESSS
    Check = check


class RegressionYamlDumper(yaml.SafeDumper):
    """
    Custom YAML dumper aimed for regression testing. Differences to usual YAML dumper:

    * Doesn't support aliases, as they produce confusing results on regression tests. The most
    definitive way to get rid of YAML aliases in the dump is to create an specialization that
    never allows aliases, as there isn't an argument that offers same guarantee
    (see http://pyyaml.org/ticket/91).
    """

    def ignore_aliases(self, data: object) -> bool:
        return True

    @classmethod
    def add_custom_yaml_representer(
        cls, data_type: type, representer_fn: Callable[[object, Any], None]
    ) -> None:
        """
        Add custom representer to regression YAML dumper. It is polymorphic, so it works also for
        subclasses of `data_type`.

        :param data_type: Type of objects.
        :param representer_fn: Function that receives ``(dumper, data)`` type as
            argument and must must return a YAML-convertible representation.
        """
        # Use multi-representer instead of simple-representer because it supports polymorphism.
        yaml.add_multi_representer(
            data_type, multi_representer=representer_fn, Dumper=cls
        )
