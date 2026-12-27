import sys
from pathlib import Path
from textwrap import dedent

import pytest
import yaml

from pytest_regressions.data_regression import _check_yaml_files
from pytest_regressions.data_regression import DataRegressionFixture
from pytest_regressions.testing import check_regression_fixture_workflow


def test_example(data_regression: DataRegressionFixture) -> None:
    """Basic example"""
    contents = {"contents": "Foo", "value": 11}
    data_regression.check(contents)


def test_basename(data_regression: DataRegressionFixture) -> None:
    """Basic example using basename parameter"""
    contents = {"contents": "Foo", "value": 11}
    data_regression.check(contents, basename="case.normal")


def test_integer_keys(data_regression: DataRegressionFixture) -> None:
    """Test that integer keys are supported in data dictionaries."""
    contents = {
        1: "first",
        2: "second",
        10: "tenth",
        100: "hundredth",
    }
    data_regression.check(contents)


@pytest.mark.parametrize(
    ("text", "data"),
    [
        (
            'metadata: {version: 1, label: "ci"}\nitems: [one, two]\n',
            {"items": ["one", "two"], "metadata": {"label": "ci", "version": 1}},
        ),
        ("value: !!str 1\n", {"value": "1"}),
        ("a: &x [1, 2]\nb: *x\n", {"a": [1, 2], "b": [1, 2]}),
        ("value: >-\n  one\n  two\n", {"value": "one two"}),
        ("# a comment\nvalue: 1  # trailing\n", {"value": 1}),
    ],
)
def test_reformatted_snapshot(
    data_regression: DataRegressionFixture,
    tmp_path: Path,
    text: str,
    data: dict[str, object],
) -> None:
    """A snapshot that differs only in YAML presentation passes (#125)."""
    snapshot = tmp_path / "baseline.yml"
    snapshot.write_text(text, encoding="utf-8")
    data_regression.check(data, fullpath=snapshot)
    assert snapshot.read_text(encoding="utf-8") == text


@pytest.mark.parametrize(
    ("baseline", "value"),
    [
        ("value: true\n", 1),
        ("value: 1.0\n", 1),
        ('value: "1"\n', 1),
        ("value: One\n", "one"),
        ("value: |\n  a\n", "a"),
        ("value: [two, one]\n", ["one", "two"]),
        ("value: 1\nvalue: 1\n", 1),
        ("value: [\n", []),
        ("", 1),
    ],
)
def test_report_yaml_differences(
    data_regression: DataRegressionFixture,
    tmp_path: Path,
    baseline: str,
    value: object,
) -> None:
    """Tag, scalar text or sequence order changes and broken baselines fail (#125)."""
    snapshot = tmp_path / "baseline.yml"
    snapshot.write_text(baseline, encoding="utf-8")
    with pytest.raises(AssertionError, match="FILES DIFFER"):
        data_regression.check({"value": value}, fullpath=snapshot)


@pytest.mark.parametrize(
    "baseline",
    [
        "invalid: {<<: [{a: 1}, 2]}\n",
        "invalid: {<<: 1}\n",
    ],
)
def test_invalid_merge_nodes_fall_back_to_text(tmp_path: Path, baseline: str) -> None:
    """Invalid merge nodes keep the existing text-diff fallback contract."""
    obtained = tmp_path / "obtained.yml"
    expected = tmp_path / "expected.yml"
    obtained.write_text("invalid: {a: 1}\n", encoding="utf-8")
    expected.write_text(baseline, encoding="utf-8")

    with pytest.raises(AssertionError, match="FILES DIFFER"):
        _check_yaml_files(obtained, expected)


def test_duplicate_yaml_keys_keep_entry_order(
    data_regression: DataRegressionFixture, tmp_path: Path
) -> None:
    """Duplicate keys use the text comparison, so swapped values still fail (#125)."""
    snapshot = tmp_path / "baseline.yml"
    # Distinct NaN keys both serialize as the same YAML scalar.
    data = {float("nan"): "first", float("nan"): "last"}
    snapshot.write_text(".nan: first\n.nan: last\n", encoding="utf-8")
    data_regression.check(data, fullpath=snapshot)

    snapshot.write_text(".nan: last\n.nan: first\n", encoding="utf-8")
    with pytest.raises(AssertionError, match="FILES DIFFER"):
        data_regression.check(data, fullpath=snapshot)


def test_custom_object(data_regression: DataRegressionFixture) -> None:
    """Basic example where we register a custom conversion to dump objects"""

    class Scalar:
        def __init__(self, value, unit):
            self.value = value
            self.unit = unit

    def dump_scalar(dumper, scalar):
        return dumper.represent_dict(dict(value=scalar.value, unit=scalar.unit))

    from pytest_regressions import add_custom_yaml_representer

    add_custom_yaml_representer(Scalar, dump_scalar)

    contents = {"scalar": Scalar(10, "m")}

    data_regression.check(contents)


def test_round_digits(data_regression: DataRegressionFixture) -> None:
    """Example including float numbers and check rounding capabilities."""
    contents = {
        "content": {"value1": "toto", "value": 1.123456789},
        "values": [1.12345, 2.34567],
        "value": 1.23456789,
    }
    data_regression.check(contents, round_digits=2)

    with pytest.raises(AssertionError):
        contents = {
            "content": {"value1": "toto", "value": 1.2345678},
            "values": [1.13456, 2.45678],
            "value": 1.23456789,
        }
        data_regression.check(contents, round_digits=2)


def test_usage_workflow(pytester, monkeypatch):
    monkeypatch.setattr(
        sys, "testing_get_data", lambda: {"contents": "Foo", "value": 10}, raising=False
    )
    source = """
        import sys
        def test_1(data_regression) -> None:
            contents = sys.testing_get_data()
            data_regression.check(contents)
    """

    def get_yaml_contents():
        yaml_filename = pytester.path / "test_file" / "test_1.yml"
        assert yaml_filename.is_file()
        with yaml_filename.open() as f:
            return yaml.safe_load(f)

    check_regression_fixture_workflow(
        pytester,
        source=source,
        data_getter=get_yaml_contents,
        data_modifier=lambda: monkeypatch.setattr(
            sys,
            "testing_get_data",
            lambda: {"contents": "Bar", "value": 20},
            raising=False,
        ),
        expected_data_1={"contents": "Foo", "value": 10},
        expected_data_2={"contents": "Bar", "value": 20},
    )


def test_data_regression_full_path(pytester, tmp_path):
    """
    Test data_regression with ``fullpath`` parameter.
    """
    fullpath = tmp_path.joinpath("full/path/to/contents.yaml")
    fullpath.parent.mkdir(parents=True)
    assert not fullpath.is_file()

    source = """
        def test(data_regression) -> None:
            contents = {'data': [1, 2]}
            data_regression.check(contents, fullpath=%s)
    """ % (repr(str(fullpath)))
    pytester.makepyfile(test_foo=source)
    # First run fails because there's no yml file yet
    result = pytester.inline_run()
    result.assertoutcome(failed=1)

    # ensure now that the file was generated and the test passes
    assert fullpath.is_file()
    result = pytester.inline_run()
    result.assertoutcome(passed=1)


def test_data_regression_no_aliases(pytester):
    """
    YAML standard supports aliases as can be seen here:
    http://pyyaml.org/wiki/PyYAMLDocumentation#Aliases.

    Even though this is a resourceful feature, data regression intends to be as human readable as
    possible and it was deemed that YAML aliases make it harder for developers to understand
    contents.

    This test makes sure data regression never uses aliases when dumping expected file to YAML.
    """
    source = """
        def test(data_regression) -> None:
            red = (255, 0, 0)
            green = (0, 255, 0)
            blue = (0, 0, 255)

            contents = {
                'color1': red,
                'color2': green,
                'color3': blue,
                'color4': red,
                'color5': green,
                'color6': blue,
            }
            data_regression.Check(contents)
    """
    pytester.makepyfile(test_file=source)

    result = pytester.inline_run()
    result.assertoutcome(failed=1)

    yaml_file_contents = pytester.path.joinpath("test_file/test.yml").read_text()
    assert yaml_file_contents == dedent("""\
        color1:
        - 255
        - 0
        - 0
        color2:
        - 0
        - 255
        - 0
        color3:
        - 0
        - 0
        - 255
        color4:
        - 255
        - 0
        - 0
        color5:
        - 0
        - 255
        - 0
        color6:
        - 0
        - 0
        - 255
        """)
    result = pytester.inline_run()
    result.assertoutcome(passed=1)


def test_not_create_file_on_error(pytester):
    """Basic example where we serializing the object should throw an error and should not create the file"""

    source = """
        def test(data_regression) -> None:
            class Scalar:
                def __init__(self, value, unit):
                    self.value = value
                    self.unit = unit

            contents = {"scalar": Scalar(10, "m")}
            data_regression.Check(contents)
    """
    pytester.makepyfile(test_file=source)

    result = pytester.inline_run()
    result.assertoutcome(failed=1)

    yaml_file = pytester.path.joinpath("test_file/test.yml")
    assert not yaml_file.is_file()


def test_regen_all(pytester, tmp_path):
    source = """
        def test_1(data_regression) -> None:
            contents = {"contents": "Foo", "value": 11}
            data_regression.check(contents, basename="test_1_a")

            contents = {"contents": "Bar", "value": 12}
            data_regression.check(contents, basename="test_1_b")

        def test_2(data_regression) -> None:
            contents = {"contents": "Baz", "value": 33}
            data_regression.check(contents, basename="test_2_a")

            contents = {"contents": "BazFoo", "value": 34}
            data_regression.check(contents, basename="test_2_b")
    """
    pytester.makepyfile(source)
    result = pytester.runpytest("--regen-all")

    result.stdout.fnmatch_lines("* 2 passed *")
    data_dir = pytester.path.joinpath("test_regen_all")
    assert {x.name for x in data_dir.iterdir()} == {
        "test_1_a.yml",
        "test_1_b.yml",
        "test_2_a.yml",
        "test_2_b.yml",
    }

    result = pytester.runpytest("--regen-all")
    result.stdout.fnmatch_lines("* 2 passed *")
    data_dir = pytester.path.joinpath("test_regen_all")
    assert {x.name for x in data_dir.iterdir()} == {
        "test_1_a.yml",
        "test_1_b.yml",
        "test_2_a.yml",
        "test_2_b.yml",
    }

    result = pytester.runpytest()
    result.stdout.fnmatch_lines("* 2 passed *")
    data_dir = pytester.path.joinpath("test_regen_all")
    assert {x.name for x in data_dir.iterdir()} == {
        "test_1_a.yml",
        "test_1_b.yml",
        "test_2_a.yml",
        "test_2_b.yml",
    }



@pytest.mark.parametrize(
    ("obtained_text", "expected_text"),
    [
        (
            "defaults: &defaults\n"
            "  a: 1\n"
            "obj:\n"
            "  <<: *defaults\n"
            "  b: 2\n",
            "defaults:\n"
            "  a: 1\n"
            "obj:\n"
            "  a: 1\n"
            "  b: 2\n",
        ),
        (
            "first: &first {a: 1, c: 1}\n"
            "second: &second {a: 2, b: 2}\n"
            "obj:\n"
            "  <<: [*first, *second]\n"
            "  c: 3\n",
            "first: {a: 1, c: 1}\n"
            "second: {a: 2, b: 2}\n"
            "obj:\n"
            "  a: 1\n"
            "  b: 2\n"
            "  c: 3\n",
        ),
        (
            "base: &base\n"
            "  x: 1\n"
            "  y: 2\n"
            "item:\n"
            "  <<: *base\n"
            "  x: 9\n",
            "base:\n"
            "  x: 1\n"
            "  y: 2\n"
            "item:\n"
            "  x: 9\n"
            "  y: 2\n",
        ),
    ],
)
def test_yaml_merge_keys_are_canonicalized(
    tmp_path: Path, obtained_text: str, expected_text: str
) -> None:
    """Merge-key syntax compares equal to its expanded mapping (#296)."""
    obtained = tmp_path / "obtained.yml"
    expected = tmp_path / "expected.yml"
    obtained.write_text(obtained_text, encoding="utf-8")
    expected.write_text(expected_text, encoding="utf-8")
    _check_yaml_files(obtained, expected)


def test_yaml_duplicate_merge_keys_keep_text_fallback(tmp_path: Path) -> None:
    """Repeated merge keys retain duplicate-key text comparison semantics."""
    obtained = tmp_path / "obtained.yml"
    expected = tmp_path / "expected.yml"
    obtained.write_text(
        "a: &a {x: 1}\n"
        "b: &b {x: 2}\n"
        "item:\n"
        "  <<: *a\n"
        "  <<: *b\n",
        encoding="utf-8",
    )
    expected.write_text(
        "a: {x: 1}\n"
        "b: {x: 2}\n"
        "item: {x: 2}\n",
        encoding="utf-8",
    )
    with pytest.raises(AssertionError, match="FILES DIFFER"):
        _check_yaml_files(obtained, expected)


def test_yaml_aliases_keep_existing_canonicalization(tmp_path: Path) -> None:
    """Ordinary aliases continue comparing to their expanded values."""
    obtained = tmp_path / "obtained.yml"
    expected = tmp_path / "expected.yml"
    obtained.write_text("a: &x [1, 2]\nb: *x\n", encoding="utf-8")
    expected.write_text("a: [1, 2]\nb: [1, 2]\n", encoding="utf-8")
    _check_yaml_files(obtained, expected)


def test_yaml_duplicate_keys_keep_existing_text_fallback(tmp_path: Path) -> None:
    """Swapping duplicate-key values remains a textual difference."""
    obtained = tmp_path / "obtained.yml"
    expected = tmp_path / "expected.yml"
    obtained.write_text(".nan: first\n.nan: last\n", encoding="utf-8")
    expected.write_text(".nan: last\n.nan: first\n", encoding="utf-8")
    with pytest.raises(AssertionError, match="FILES DIFFER"):
        _check_yaml_files(obtained, expected)
