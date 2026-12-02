import json
import sys
import textwrap

import pytest
from pytest_datadir.plugin import LazyDataDir

from pytest_regressions.file_regression import FileRegressionFixture
from pytest_regressions.testing import check_regression_fixture_workflow


def test_simple_text_file(file_regression: FileRegressionFixture):
    contents = textwrap.dedent("""\
        # Title
        Another line: olá
    """)
    file_regression.check(contents, encoding="latin1", extension=".md")


def test_simple_bin_file(file_regression: FileRegressionFixture):
    contents = b"binary contents \xff\xff\xde"
    file_regression.check(contents, binary=True, extension=".bin")


def test_binary_and_text_error(file_regression: FileRegressionFixture):
    with pytest.raises(ValueError):
        file_regression.check("", encoding="UTF-8", binary=True)


@pytest.mark.parametrize("matches_reference", [True, False])
def test_tmp_path_file_with_same_name_as_reference(
    file_regression: FileRegressionFixture, tmp_path, matches_reference
):
    output_file = tmp_path / "collision.json"
    raw = '{"spam":"eggs"}' if matches_reference else '{"spam":"wrong"}'
    output_file.write_text(raw)

    if matches_reference:
        contents = json.dumps(json.loads(output_file.read_text()), indent=4)
        file_regression.check(contents, basename="collision", extension=".json")
    else:
        with pytest.raises(AssertionError, match="FILES DIFFER"):
            file_regression.check(raw, basename="collision", extension=".json")
        assert (tmp_path / "collision.obtained.json").read_text() == raw

    assert output_file.read_text() == raw


class TestCustomLazyDataDir:
    @pytest.fixture(params=[False, True], ids=["empty", "prefilled"])
    def lazy_datadir(self, request, tmp_path, original_datadir):
        workspace = tmp_path / "custom" / "lazy"
        workspace.mkdir(parents=True)
        if request.param:
            (workspace / "collision.json").write_text('{"spam":"custom"}')
        return LazyDataDir(original_datadir, workspace)

    def test_custom_lazy_workspace(self, file_regression, lazy_datadir):
        reference = lazy_datadir.tmp_path / "collision.json"
        original = lazy_datadir.original_datadir / "collision.json"
        contents = (reference if reference.is_file() else original).read_text()

        def check_copy(obtained, expected):
            assert expected == reference
            assert obtained == reference.with_suffix(".obtained.json")
            assert obtained.read_text() == expected.read_text() == contents

        file_regression.check(
            contents, basename="collision", extension=".json", check_fn=check_copy
        )


def test_skips_obtained_write_on_match(
    file_regression: FileRegressionFixture, tmp_path
):
    """When ``contents`` already matches the expected file, the
    ``.obtained`` sidecar is not written.
    """
    golden = tmp_path / "golden.txt"
    golden.write_text("hello\nworld\n", newline="")
    obtained = tmp_path / "golden.obtained.txt"

    file_regression.check(
        "hello\nworld\n",
        extension=".txt",
        newline="",
        fullpath=golden,
        obtained_filename=obtained,
    )

    assert not obtained.exists()


def test_skips_obtained_write_on_match_binary(
    file_regression: FileRegressionFixture, tmp_path
):
    """Same short-circuit for ``binary=True`` contents."""
    golden = tmp_path / "golden.bin"
    golden.write_bytes(b"\x00\x01\x02payload\xff")
    obtained = tmp_path / "golden.obtained.bin"

    file_regression.check(
        b"\x00\x01\x02payload\xff",
        binary=True,
        extension=".bin",
        fullpath=golden,
        obtained_filename=obtained,
    )

    assert not obtained.exists()


def test_writes_obtained_on_mismatch(file_regression: FileRegressionFixture, tmp_path):
    """A mismatch still goes through the standard path and the
    ``.obtained`` file is written.
    """
    golden = tmp_path / "golden.txt"
    golden.write_text("expected\n", newline="")
    obtained = tmp_path / "golden.obtained.txt"

    with pytest.raises(AssertionError, match="FILES DIFFER"):
        file_regression.check(
            "different\n",
            extension=".txt",
            newline="",
            fullpath=golden,
            obtained_filename=obtained,
        )

    assert obtained.exists()


def test_custom_check_fn_disables_fast_path(
    file_regression: FileRegressionFixture, tmp_path
):
    """A user-supplied ``check_fn`` must always receive an obtained
    file, even when contents would match byte-exact.
    """
    golden = tmp_path / "golden.txt"
    golden.write_text("hello\n", newline="")
    obtained = tmp_path / "golden.obtained.txt"

    calls: list[tuple[str, str]] = []

    def my_check(obtained_fn, expected_fn):
        calls.append((str(obtained_fn), str(expected_fn)))

    file_regression.check(
        "hello\n",
        extension=".txt",
        newline="",
        fullpath=golden,
        obtained_filename=obtained,
        check_fn=my_check,
    )

    assert len(calls) == 1
    assert obtained.exists()


def test_file_regression_workflow(pytester, monkeypatch):
    monkeypatch.setattr(sys, "get_data", lambda: "foo", raising=False)
    source = """
        import sys
        def test_1(file_regression):
            contents = sys.get_data()
            file_regression.check(contents, extension='.test')
    """

    def get_file_contents():
        fn = pytester.path / "test_file" / "test_1.test"
        assert fn.is_file()
        return fn.read_text()

    check_regression_fixture_workflow(
        pytester,
        source,
        data_getter=get_file_contents,
        data_modifier=lambda: monkeypatch.setattr(
            sys, "get_data", lambda: "foobar", raising=False
        ),
        expected_data_1="foo",
        expected_data_2="foobar",
    )


def test_copy_regenerates_one_fixture(file_regression, tmp_path):
    golden = tmp_path / "golden.txt"
    golden.write_text("original")
    regenerating = file_regression.copy(regen_all=True)

    regenerating.check("regenerated", fullpath=golden)
    assert golden.read_text() == "regenerated"

    with pytest.raises(AssertionError, match="FILES DIFFER"):
        file_regression.check("different", fullpath=golden)
    assert golden.read_text() == "regenerated"


def test_copy_overrides_or_inherits_session_regeneration(pytester):
    pytester.makepyfile("""
        import pytest

        def test_override(file_regression, tmp_path):
            golden = tmp_path / "golden.txt"
            golden.write_text("original")
            verifying = file_regression.copy(regen_all=False)

            with pytest.raises(AssertionError, match="FILES DIFFER"):
                verifying.check("different", fullpath=golden)
            assert golden.read_text() == "original"

            file_regression.check("regenerated", fullpath=golden)
            assert golden.read_text() == "regenerated"
        """)
    pytester.runpytest_inprocess("--regen-all").assert_outcomes(passed=1)


def test_copy_preserves_and_overrides_fixture_options(file_regression):
    configured = file_regression.copy(
        regen_all=True, with_test_class_names=True, force_regen=True
    )
    assert file_regression.regen_all is None
    assert file_regression.with_test_class_names is False
    assert file_regression.force_regen is False

    copied = configured.copy()
    assert copied is not configured
    assert copied.regen_all is True
    assert copied.with_test_class_names is True
    assert copied.force_regen is True

    overridden = configured.copy(with_test_class_names=False, force_regen=False)
    assert overridden.regen_all is True
    assert overridden.with_test_class_names is False
    assert overridden.force_regen is False
    assert configured.with_test_class_names is True
    assert configured.force_regen is True
