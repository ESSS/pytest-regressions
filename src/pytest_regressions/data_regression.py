import os
from collections.abc import Callable
from collections.abc import MutableMapping
from pathlib import Path
from typing import Any
from typing import Optional
from typing import TYPE_CHECKING

import pytest
import yaml

from .common import check_text_files
from .common import perform_regression_check
from .common import round_digits_in_data

if TYPE_CHECKING:
    from pytest_datadir.plugin import LazyDataDir


class _DuplicateKeys(Exception):
    """A mapping has two keys with the same YAML representation."""


class _InvalidMerge(Exception):
    """A YAML merge key does not contain a mapping or sequence of mappings."""


_Canonical = tuple[
    str, str, "str | tuple[_Canonical, ...] | tuple[tuple[_Canonical, _Canonical], ...]"
]


def _is_merge_key(node: yaml.Node) -> bool:
    return isinstance(node, yaml.ScalarNode) and node.tag == "tag:yaml.org,2002:merge"


def _canonical_mapping_items(node: yaml.MappingNode) -> dict[_Canonical, _Canonical]:
    """Return a mapping's effective entries, resolving YAML merge keys."""
    merged: dict[_Canonical, _Canonical] = {}
    merge_seen = False
    explicit: dict[_Canonical, _Canonical] = {}
    for key_node, value_node in node.value:
        key = _canonical(key_node)
        if _is_merge_key(key_node):
            if merge_seen:
                raise _DuplicateKeys()
            merge_seen = True
            for merged_key, merged_value in _canonical_merge_items(value_node).items():
                # YAML merge sequences use the first mapping's value for a key.
                merged.setdefault(merged_key, merged_value)
        else:
            if key in explicit:
                raise _DuplicateKeys()
            explicit[key] = _canonical(value_node)
    merged.update(explicit)
    return merged


def _canonical_merge_items(node: yaml.Node) -> dict[_Canonical, _Canonical]:
    if isinstance(node, yaml.MappingNode):
        return _canonical_mapping_items(node)
    if isinstance(node, yaml.SequenceNode):
        result: dict[_Canonical, _Canonical] = {}
        for item in node.value:
            if not isinstance(item, yaml.MappingNode):
                raise _InvalidMerge()
            for key, value in _canonical_mapping_items(item).items():
                result.setdefault(key, value)
        return result
    raise _InvalidMerge()


def _canonical(node: yaml.Node) -> _Canonical:
    """Hashable form of a YAML node: mapping order and merge syntax are ignored."""
    if isinstance(node, yaml.ScalarNode):
        return (node.id, node.tag, node.value)
    if isinstance(node, yaml.SequenceNode):
        return (node.id, node.tag, tuple(_canonical(item) for item in node.value))
    assert isinstance(node, yaml.MappingNode), (
        f"Unexpected YAML node {type(node).__name__} at line {node.start_mark.line + 1}"
    )
    return (node.id, node.tag, tuple(sorted(_canonical_mapping_items(node).items())))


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
    except (yaml.YAMLError, RecursionError, _DuplicateKeys, _InvalidMerge):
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
    ) -> None:
        """
        Checks the given dict against a previously recorded version, or generate a new file.

        The recorded YAML may be reformatted (indentation, quoting, flow style, mapping
        order, comments); only differences in the data fail the check.

        :param data_dict: any yaml serializable dict.

        :param basename: basename of the file to test/record. If not given the name
            of the test is used.
            Use either `basename` or `fullpath`.

        :param fullpath: complete path to the recorded reference, overriding the default path
            under ``original_datadir``. Obtained files are still written to ``lazy_datadir``.

        :param round_digits:
            If given, round all floats in the dict to the given number of digits.

        ``basename`` and ``fullpath`` are exclusive.
        """
        __tracebackhide__ = True

        if round_digits is not None:
            round_digits_in_data(data_dict, round_digits)

        def dump(filename: Path) -> None:
            """Dump dict contents to the given filename"""

            dumped_str = yaml.dump_all(
                [data_dict],
                Dumper=RegressionYamlDumper,
                default_flow_style=False,
                allow_unicode=True,
                indent=2,
                encoding="utf-8",
            )
            with filename.open("wb") as f:
                f.write(dumped_str)

        perform_regression_check(
            datadir=self.datadir,
            original_datadir=self.original_datadir,
            request=self.request,
            check_fn=_check_yaml_files,
            dump_fn=dump,
            extension=".yml",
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
