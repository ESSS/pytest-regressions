import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from pytest_regressions.dataframe_regression import DataFrameRegressionFixture
from pytest_regressions.testing import check_regression_fixture_workflow


@pytest.fixture
def no_regen(dataframe_regression: DataFrameRegressionFixture, request):
    if dataframe_regression._force_regen or request.config.getoption("force_regen"):
        pytest.fail("--force-regen should not be used on this test.")


def test_usage_workflow(pytester, monkeypatch):
    monkeypatch.setattr(
        sys, "testing_get_data", lambda: {"data": 1.1 * np.ones(50)}, raising=False
    )
    source = """
        import sys
        import pandas as pd
        def test_1(dataframe_regression):
            contents = sys.testing_get_data()
            dataframe_regression.check(pd.DataFrame.from_dict(contents))
    """

    def get_csv_contents():
        filename = pytester.path / "test_file" / "test_1.csv"
        frame = pd.read_csv(str(filename))
        return {"data": frame["data"].values}

    def compare_arrays(obtained, expected):
        assert (obtained["data"] == expected["data"]).all()

    check_regression_fixture_workflow(
        pytester,
        source=source,
        data_getter=get_csv_contents,
        data_modifier=lambda: monkeypatch.setattr(
            sys, "testing_get_data", lambda: {"data": 1.2 * np.ones(50)}, raising=False
        ),
        expected_data_1={"data": 1.1 * np.ones(50)},
        expected_data_2={"data": 1.2 * np.ones(50)},
        compare_fn=compare_arrays,
    )


def test_common_cases(dataframe_regression: DataFrameRegressionFixture, no_regen):
    # Most common case: Data is valid, is present and should pass
    data1 = 1.1 * np.ones(5000)
    data2 = 2.2 * np.ones(5000)
    dataframe_regression.check(pd.DataFrame.from_dict({"data1": data1, "data2": data2}))

    # Assertion error case 1: Data has one invalid place
    data1 = 1.1 * np.ones(5000)
    data2 = 2.2 * np.ones(5000)
    data1[500] += 0.1
    with pytest.raises(AssertionError) as excinfo:
        dataframe_regression.check(
            pd.DataFrame.from_dict({"data1": data1, "data2": data2})
        )
    obtained_error_msg = str(excinfo.value)
    expected = "\n".join(
        [
            "Values are not sufficiently close.",
            "To update values, use --force-regen option.",
        ]
    )
    assert expected in obtained_error_msg
    expected = "\n".join(
        [
            "data1:",
            "          obtained_data1       expected_data1                 diff",
            "500  1.20000000000000018  1.10000000000000009  0.10000000000000009",
        ]
    )
    assert expected in obtained_error_msg

    # Assertion error case 2: More than one invalid data
    data1 = 1.1 * np.ones(5000)
    data2 = 2.2 * np.ones(5000)
    data1[500] += 0.1
    data1[600] += 0.2
    data2[700] += 0.3
    with pytest.raises(AssertionError) as excinfo:
        dataframe_regression.check(
            pd.DataFrame.from_dict({"data1": data1, "data2": data2})
        )
    obtained_error_msg = str(excinfo.value)
    expected = "\n".join(
        [
            "Values are not sufficiently close.",
            "To update values, use --force-regen option.",
        ]
    )
    assert expected in obtained_error_msg
    expected = "\n".join(
        [
            "data1:",
            "          obtained_data1       expected_data1                 diff",
            "500  1.20000000000000018  1.10000000000000009  0.10000000000000009",
            "600  1.30000000000000004  1.10000000000000009  0.19999999999999996",
        ]
    )
    assert expected in obtained_error_msg
    expected = "\n".join(
        [
            "data2:",
            "     obtained_data2       expected_data2                 diff",
            "700             2.5  2.20000000000000018  0.29999999999999982",
        ]
    )
    assert expected in obtained_error_msg

    # Assertion error case 3: More than one invalid data
    data1 = 1.1 * np.ones(5000)
    data2 = 2.2 * np.ones(5000)
    data1[500] += 0.01
    data2[500] += 0.01
    with pytest.raises(AssertionError) as excinfo:
        dataframe_regression.check(
            pd.DataFrame.from_dict({"data1": data1, "data2": data2}),
            tolerances={
                "data1": dict(atol=1e-1, rtol=1e-17),
                "data2": dict(atol=1e-17, rtol=1e-17),
            },
        )
    obtained_error_msg = str(excinfo.value)
    assert "  data1:" not in obtained_error_msg
    assert (
        "\n".join(
            [
                "Values are not sufficiently close.",
                "To update values, use --force-regen option.",
            ]
        )
        in obtained_error_msg
    )
    assert (
        "\n".join(
            [
                "data2:",
                "          obtained_data2       expected_data2                 diff",
                "500  2.20999999999999996  2.20000000000000018  0.00999999999999979",
            ]
        )
        in obtained_error_msg
    )


def _record_baseline(
    dataframe_regression: DataFrameRegressionFixture, df: pd.DataFrame, path: Path
) -> None:
    """Write the baseline through `check`, which flattens MultiIndex columns."""
    with pytest.raises(pytest.fail.Exception, match="File not found"):
        dataframe_regression.check(df, fullpath=path)


_ROW_INDEXES = pytest.mark.parametrize(
    "index",
    [None, pd.MultiIndex.from_tuples([("A", 3)], names=["group", "row"])],
    ids=["default-index", "multi-index"],
)


@_ROW_INDEXES
@pytest.mark.parametrize(
    ("expected", "obtained", "atol"),
    [
        (19.000001, 19.0, 0.00001),
        (21.0, 20.0, 1.0),
    ],
)
def test_integral_looking_floats_use_tolerance(
    dataframe_regression: DataFrameRegressionFixture,
    tmp_path: Path,
    index: pd.MultiIndex | None,
    expected: float,
    obtained: float,
    atol: float,
) -> None:
    """Floats written without a decimal point still use tolerances (#97)."""
    frame = pd.DataFrame({"counter": [2**53], "reading": [expected]}, index=index)
    baseline = tmp_path / "baseline.csv"
    _record_baseline(dataframe_regression, frame, baseline)
    if expected.is_integer():
        assert f",{expected:g}\n" in baseline.read_text()

    frame["reading"] = obtained
    dataframe_regression.check(
        frame, fullpath=baseline, default_tolerance=dict(atol=atol, rtol=0)
    )


@_ROW_INDEXES
def test_integer_columns_stay_exact(
    dataframe_regression: DataFrameRegressionFixture,
    tmp_path: Path,
    index: pd.MultiIndex | None,
) -> None:
    """Integer columns next to float ones are still compared exactly (#97)."""
    frame = pd.DataFrame({"counter": [2**53], "reading": [1.0]}, index=index)
    baseline = tmp_path / "baseline.csv"
    _record_baseline(dataframe_regression, frame, baseline)

    # 2**53 + 1 is not representable as float, so only an exact comparison fails here.
    frame["counter"] += 1
    with pytest.raises(AssertionError, match="counter:"):
        dataframe_regression.check(
            frame, fullpath=baseline, default_tolerance=dict(atol=1.0, rtol=0)
        )


def test_integral_looking_float_index_uses_tolerance(
    dataframe_regression: DataFrameRegressionFixture, tmp_path: Path
) -> None:
    """Float index levels written without a decimal point still use tolerances (#97)."""
    frame = pd.DataFrame({"reading": [1.5]}, index=pd.Index([19.000001], name="x"))
    baseline = tmp_path / "baseline.csv"
    _record_baseline(dataframe_regression, frame, baseline)

    frame.index = pd.Index([19.0], name="x")
    dataframe_regression.check(
        frame, fullpath=baseline, default_tolerance=dict(atol=0.00001, rtol=0)
    )


def test_missing_recorded_column(
    dataframe_regression: DataFrameRegressionFixture, tmp_path: Path
) -> None:
    """Dropped or added columns fail the check, reordered ones do not (#277)."""
    frame = pd.DataFrame({"latency": [0.2], "throughput": [5.0], "accuracy": [0.9]})
    baseline = tmp_path / "baseline.csv"
    _record_baseline(dataframe_regression, frame, baseline)

    reordered = frame[["accuracy", "throughput", "latency"]]
    dataframe_regression.check(reordered, fullpath=baseline)

    obtained = frame[["latency"]].assign(memory=[1.0])
    expected_message = (
        r"Missing from the obtained data: \['throughput', 'accuracy'\]\n"
        r"Not in the expected data: \['memory'\]"
    )
    with pytest.raises(AssertionError, match=expected_message):
        dataframe_regression.check(obtained, fullpath=baseline)

    with pytest.raises(AssertionError, match=r"Not in the expected data: \['memory'\]"):
        dataframe_regression.check(frame.assign(memory=[1.0]), fullpath=baseline)


def test_multiindex_columns_default_tolerance(
    dataframe_regression: DataFrameRegressionFixture, tmp_path: Path
) -> None:
    """Tolerances apply to MultiIndex columns (#237)."""
    df = pd.DataFrame(
        [[1.1, 2.2], [3.3, 4.4]],
        columns=pd.MultiIndex.from_tuples([("a", "x"), ("a", "y")]),
    )
    baseline = tmp_path / "baseline.csv"
    _record_baseline(dataframe_regression, df, baseline)
    tolerance = dict(atol=0.1, rtol=0)

    df.iloc[0, 0] += 0.01
    dataframe_regression.check(df, fullpath=baseline, default_tolerance=tolerance)

    df.iloc[0, 0] += 0.2
    with pytest.raises(AssertionError, match="^Values are not sufficiently close"):
        dataframe_regression.check(df, fullpath=baseline, default_tolerance=tolerance)


@pytest.mark.parametrize(
    ("columns", "key"),
    [
        pytest.param([(1, "x"), ("1", "x")], ("1", "x"), id="type-only-difference"),
        pytest.param(
            [(1, 0.5), (2, 0.5)],
            (np.int64(2), np.float64(0.5)),
            id="equal-key-of-another-type",
        ),
    ],
)
def test_multiindex_columns_tolerances(
    dataframe_regression: DataFrameRegressionFixture,
    tmp_path: Path,
    columns: list[tuple[object, object]],
    key: tuple[object, object],
) -> None:
    """
    A tolerance keyed by a column tuple applies to the column equal to it, and only to
    that column, even when another column's label only differs in type.
    """
    df = pd.DataFrame(
        [[1.1, 2.2], [3.3, 4.4]], columns=pd.MultiIndex.from_tuples(columns)
    )
    baseline = tmp_path / "baseline.csv"
    _record_baseline(dataframe_regression, df, baseline)
    tolerances = {key: dict(atol=0.1, rtol=0)}

    df.iloc[0, 1] += 0.01
    dataframe_regression.check(df, fullpath=baseline, tolerances=tolerances)

    df.iloc[0, 0] += 0.01
    with pytest.raises(AssertionError, match="^Values are not sufficiently close"):
        dataframe_regression.check(df, fullpath=baseline, tolerances=tolerances)


@pytest.mark.parametrize(
    ("columns", "index_name", "header"),
    [
        pytest.param(
            [("a", "x"), ("a", "y")],
            None,
            ",\"('a', 'x')\",\"('a', 'y')\"",
            id="unnamed-index",
        ),
        pytest.param(
            [("a", "x"), ("a", "y")],
            "rows",
            "rows,\"('a', 'x')\",\"('a', 'y')\"",
            id="named-index",
        ),
        pytest.param(
            [(pd.Timestamp("2020-01-01"), "x"), (pd.Timestamp("2020-01-02"), "x")],
            None,
            ",\"(Timestamp('2020-01-01 00:00:00'), 'x')\","
            "\"(Timestamp('2020-01-02 00:00:00'), 'x')\"",
            id="timestamp-level",
        ),
    ],
)
def test_multiindex_columns_stored_format(
    dataframe_regression: DataFrameRegressionFixture,
    tmp_path: Path,
    columns: list[tuple[object, object]],
    index_name: str | None,
    header: str,
) -> None:
    """
    MultiIndex columns are stored as one header row of flattened labels, next to the
    row index; changing this format breaks every existing baseline.

    Labels use the `repr` of the level values, so the timestamp case fails if pandas
    changes how a `Timestamp` is printed.
    """
    df = pd.DataFrame(
        [[1.5, 2.5]],
        columns=pd.MultiIndex.from_tuples(columns),
        index=pd.Index([0.25], name=index_name),
    )
    baseline = tmp_path / "baseline.csv"
    _record_baseline(dataframe_regression, df, baseline)

    assert baseline.read_text(encoding="utf-8").splitlines() == [
        header,
        "0.25,1.5,2.5",
    ]


@pytest.mark.parametrize(
    "outdated_baseline",
    [
        pytest.param(",a,a\n,x,y\n0,1.5,2.5\n", id="header-row-per-level"),
        pytest.param("", id="empty"),
        pytest.param(',a,b\n0,"unclosed\n', id="malformed"),
    ],
)
def test_force_regen_replaces_outdated_baseline(
    pytester: pytest.Pytester, outdated_baseline: str
) -> None:
    """
    A baseline that no longer matches the stored format, like those written before
    #237 with one header row per level, or that cannot be parsed at all, fails with
    a hint to use `--force-regen`, which then replaces it.
    """
    pytester.makepyfile(test_frame="""
        import pandas as pd

        def test_frame(dataframe_regression):
            columns = pd.MultiIndex.from_tuples([("a", "x"), ("a", "y")])
            dataframe_regression.check(pd.DataFrame([[1.5, 2.5]], columns=columns))
        """)
    baseline = pytester.path / "test_frame" / "test_frame.csv"
    baseline.parent.mkdir()
    baseline.write_text(outdated_baseline, encoding="utf-8")

    result = pytester.runpytest()
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*To update values, use --force-regen option.*"])
    assert baseline.read_text(encoding="utf-8") == outdated_baseline

    result = pytester.runpytest("--force-regen")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*Files differ and --force-regen set*"])

    pytester.runpytest().assert_outcomes(passed=1)


def test_different_data_types(
    dataframe_regression: DataFrameRegressionFixture, no_regen
):
    # Original CSV file contains integer data
    data1 = np.array([True] * 10)
    with pytest.raises(
        AssertionError,
        match="Data type for data data1 of obtained and expected are not the same.",
    ):
        dataframe_regression.check(pd.DataFrame.from_dict({"data1": data1}))


class Foo:
    def __init__(self, bar):
        self.bar = bar


@pytest.mark.parametrize(
    "array", [[np.random.randint(10, 99, 6)] * 6, [Foo(i) for i in range(4)]]
)
def test_non_numeric_data(
    dataframe_regression: DataFrameRegressionFixture, array, no_regen
):
    data1 = pd.DataFrame()
    data1["data1"] = array
    with pytest.raises(
        AssertionError,
        match="Only numeric data/datatime objects are supported on dataframe_regression fixture.\n"
        " *Array with type '%s' was given." % (str(data1["data1"].dtype),),
    ):
        dataframe_regression.check(data1)


def test_arrays_with_different_sizes(
    dataframe_regression: DataFrameRegressionFixture, no_regen
):
    data1 = np.ones(10, dtype=np.float64)
    with pytest.raises(
        AssertionError, match="Obtained and expected data shape are not the same."
    ):
        dataframe_regression.check(pd.DataFrame.from_dict({"data1": data1}))


def test_nonrange_index(dataframe_regression: DataFrameRegressionFixture, no_regen):
    data1 = pd.DataFrame({"b": ["a", "b", "c"]}, index=pd.Index([90, 91, 92], name="a"))
    dataframe_regression.check(data1)


def test_integer_values_smoke_test(
    dataframe_regression: DataFrameRegressionFixture, no_regen
):
    data1 = np.ones(11, dtype=int)
    dataframe_regression.check(pd.DataFrame.from_dict({"data1": data1}))


def test_number_formats(dataframe_regression: DataFrameRegressionFixture, no_regen):
    data1 = np.array([1.2345678e50, 1.2345678e-50, 0.0])
    dataframe_regression.check(pd.DataFrame.from_dict({"data1": data1}))


def test_bool_array(dataframe_regression: DataFrameRegressionFixture, no_regen):
    data1 = np.array([True, True, True], dtype=bool)
    with pytest.raises(AssertionError) as excinfo:
        dataframe_regression.check(pd.DataFrame.from_dict({"data1": data1}))
    obtained_error_msg = str(excinfo.value)
    expected = "\n".join(
        [
            "Values are not sufficiently close.",
            "To update values, use --force-regen option.",
        ]
    )
    assert expected in obtained_error_msg
    expected = "\n".join(
        [
            "data1:",
            "   obtained_data1  expected_data1  diff",
            "0            True           False  True",
            "1            True           False  True",
            "2            True           False  True",
        ]
    )
    assert expected in obtained_error_msg


def test_arrays_of_same_size(dataframe_regression):
    same_size_int_arrays = {
        "hello": np.zeros((1,), dtype=int),
        "world": np.zeros((1,), dtype=int),
    }
    dataframe_regression.check(pd.DataFrame.from_dict(same_size_int_arrays))


def test_string_array(dataframe_regression):
    data1 = {"potato": ["delicious", "nutritive", "yummy"]}
    dataframe_regression.check(pd.DataFrame.from_dict(data1))

    data1 = {"potato": ["delicious", "nutritive", "yikes"]}
    with pytest.raises(AssertionError) as excinfo:
        dataframe_regression.check(pd.DataFrame.from_dict(data1))
    obtained_error_msg = str(excinfo.value)
    assert "Values are not sufficiently close." in obtained_error_msg
    assert "To update values, use --force-regen option." in obtained_error_msg
    assert "2           yikes           yummy    ?" in obtained_error_msg
    assert (
        "WARNING: diffs for this kind of data type cannot be computed"
        in obtained_error_msg
    )


def test_non_pandas_dataframe(dataframe_regression):
    data = np.ones(shape=(10, 10))
    with pytest.raises(
        AssertionError,
        match="Only pandas DataFrames are supported on dataframe_regression fixture.\n"
        " *Object with type '%s' was given." % (str(type(data)),),
    ):
        dataframe_regression.check(data)


def test_dataframe_with_empty_strings(dataframe_regression):
    df = pd.DataFrame.from_records(
        [
            {"a": "a", "b": "b"},
            {"a": "a1", "b": ""},
        ]
    )

    dataframe_regression.check(df)


def test_dataframe_with_datetime(dataframe_regression):
    df = pd.DataFrame(
        [
            {
                "naive": datetime(2020, 1, 1),
                "timezone": datetime(2020, 1, 1, tzinfo=ZoneInfo("America/Sao_Paulo")),
            },
        ]
    )

    dataframe_regression.check(df)


def test_categorical(dataframe_regression: DataFrameRegressionFixture) -> None:
    """Support for categorical data columns (#197)."""
    values = [3, 3, 1, 1, 2, 0, 0, 2]
    types = pd.Categorical.from_codes(
        np.array(values),
        categories=["a", "b", "c", "d"],
    )

    df = pd.DataFrame.from_dict({"types": types})
    dataframe_regression.check(df)


def test_string_dtype(dataframe_regression: DataFrameRegressionFixture) -> None:
    """Support for pandas StringDtype columns (#208)."""
    df = pd.DataFrame(
        {
            "name": pd.Series(["Alice", "Bob", "Charlie"], dtype="string"),
            "age": [25, 30, 35],
            "city": pd.Series(["New York", "London", "Paris"], dtype="string"),
        }
    )
    dataframe_regression.check(df)


def test_string_dtype_with_na(
    dataframe_regression: DataFrameRegressionFixture,
) -> None:
    """StringDtype columns whose first value is NA are still string columns (#208)."""
    df = pd.DataFrame(
        {
            "name": pd.Series([pd.NA, "Bob", "Charlie"], dtype="string"),
        }
    )
    dataframe_regression.check(df)


@pytest.mark.parametrize("dtype", ["object", "string", "category"])
@pytest.mark.parametrize("recorded, actual", [("00123", "123"), ("NA", "")])
def test_literal_strings(
    dataframe_regression: DataFrameRegressionFixture,
    tmp_path: Path,
    dtype: str,
    recorded: str,
    actual: str,
) -> None:
    baseline = tmp_path / "baseline.csv"
    frame = pd.DataFrame({"code": pd.Series([recorded], dtype=dtype), "value": [1.0]})
    _record_baseline(dataframe_regression, frame, baseline)
    frame = frame[["value", "code"]]
    dataframe_regression.check(frame, fullpath=baseline)

    frame["code"] = pd.Series([actual], dtype=dtype)
    with pytest.raises(AssertionError, match="Values are not sufficiently close"):
        dataframe_regression.check(frame, fullpath=baseline)
