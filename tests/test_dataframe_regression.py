import sys
from datetime import datetime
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


@pytest.mark.parametrize(
    ("original_csv", "columns", "regenerated_csv", "message"),
    [
        pytest.param(
            ",x,y\n",
            'pd.MultiIndex.from_tuples([("a", "x", "m"), ("a", "y", "m")])',
            ",a,a\n,x,y\n,m,m\nrows,,\n0,1,2\n",
            "Could not parse the expected results.",
            id="header-growth",
        ),
        pytest.param(
            "",
            'pd.Index(["x", "y"])',
            "rows,x,y\n0,1,2\n",
            "Could not parse the expected results.",
            id="empty-baseline",
        ),
        pytest.param(
            ",x,y\n\n",
            'pd.MultiIndex.from_arrays([["x", "y"]])',
            ",x,y\nrows,,\n0,1,2\n",
            "Could not read the row index names.",
            id="missing-index-names",
        ),
        pytest.param(
            ',x,y\nrows,,\n0,1,2\nx,"unclosed\n',
            'pd.MultiIndex.from_arrays([["x", "y"]])',
            ",x,y\nrows,,\n0,1,2\n",
            "Could not parse the expected results.",
            id="malformed-data",
        ),
    ],
)
def test_force_regen_unreadable_dataframe(
    pytester, original_csv, columns, regenerated_csv, message
):
    """A CSV parse failure must still allow --force-regen to replace the baseline."""
    pytester.makepyfile(test_dataframe=f"""
        import pandas as pd

        def test_frame(dataframe_regression):
            index = pd.Index([0], name="rows")
            frame = pd.DataFrame([[1, 2]], columns={columns}, index=index)
            dataframe_regression.check(frame)
        """)
    baseline = pytester.path / "test_dataframe" / "test_frame.csv"
    baseline.parent.mkdir()
    baseline.write_text(original_csv, encoding="utf-8")

    result = pytester.runpytest()
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines([f"*{message}*"])
    assert baseline.read_text(encoding="utf-8") == original_csv

    result = pytester.runpytest("--force-regen")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(
        ["*Files differ and --force-regen set, regenerating file at:*"]
    )
    assert baseline.read_text(encoding="utf-8") == regenerated_csv

    result = pytester.runpytest()
    result.assert_outcomes(passed=1)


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


def test_multiindex_columns_tolerance(dataframe_regression, no_regen):
    df = pd.DataFrame(
        [[1.1, 2.2], [3.3, 4.4]],
        columns=pd.MultiIndex.from_tuples([("a", "x"), ("a", "y")]),
    )
    dataframe_regression.check(df)

    df.iloc[0, 0] += 0.01
    dataframe_regression.check(df, default_tolerance=dict(atol=0.1, rtol=0))

    df.iloc[0, 0] += 0.2
    with pytest.raises(AssertionError, match="^Values are not sufficiently close"):
        dataframe_regression.check(df, default_tolerance=dict(atol=0.1, rtol=0))


@pytest.mark.parametrize(
    ("labels", "index_name"),
    [
        pytest.param([(1,), (2,)], None, id="one-level"),
        pytest.param([("a", "x"), ("a", "y")], "rows", id="named-index"),
        pytest.param([("a", "x", "m"), ("a", "y", "m")], None, id="three-levels"),
        pytest.param([(1, "x"), ("1", "x")], None, id="same-csv-label"),
    ],
)
def test_multiindex_column_tolerances(
    dataframe_regression, tmp_path, labels, index_name
):
    df = pd.DataFrame(
        [[1.1, 2.2], [3.3, 4.4]],
        columns=pd.MultiIndex.from_tuples(labels),
        index=pd.Index(["first", "second"], name=index_name),
    )
    baseline = tmp_path / "baseline.csv"
    dataframe_regression._dump_fn(df, baseline)
    tolerances = {df.columns[0]: dict(atol=0.1, rtol=0)}

    df.iloc[0, 0] += 0.01
    dataframe_regression.check(df, fullpath=baseline, tolerances=tolerances)

    df.iloc[0, 1] += 0.01
    with pytest.raises(AssertionError, match="^Values are not sufficiently close"):
        dataframe_regression.check(df, fullpath=baseline, tolerances=tolerances)


def test_multiindex_index_tolerance(dataframe_regression, tmp_path):
    """A column tolerance must not affect a row index with the same CSV label."""
    df = pd.DataFrame(
        [[1.1], [2.2]],
        columns=pd.MultiIndex.from_tuples([("a", "x")], names=["a", "x"]),
        index=pd.Index([0.25, 1.25], name="rows"),
    )
    baseline = tmp_path / "baseline.csv"
    dataframe_regression._dump_fn(df, baseline)
    df.index = pd.Index([0.26, 1.25], name="rows")
    tolerances = {("a", "x"): dict(atol=0.1, rtol=0)}

    with pytest.raises(AssertionError, match="^Values are not sufficiently close"):
        dataframe_regression.check(df, fullpath=baseline, tolerances=tolerances)

    dataframe_regression.check(
        df,
        fullpath=baseline,
        tolerances=tolerances,
        default_tolerance=dict(atol=0.1, rtol=0),
    )


def test_flat_columns_keep_named_index_tolerance(dataframe_regression, tmp_path):
    df = pd.DataFrame({"x": [1.1, 2.2]}, index=pd.Index([0.25, 1.25], name="rows"))
    baseline = tmp_path / "baseline.csv"
    dataframe_regression._dump_fn(df, baseline)
    df.index = pd.Index([0.26, 1.25], name="rows")
    dataframe_regression.check(
        df, fullpath=baseline, tolerances={"rows": {"atol": 0.1}}
    )


@pytest.mark.parametrize(
    ("columns", "message"),
    [
        pytest.param(
            pd.MultiIndex.from_tuples([("a", "renamed"), ("a", "y")]),
            "^Could not find key",
            id="renamed-column",
        ),
        pytest.param(
            pd.MultiIndex.from_tuples([("a", "x", "m"), ("a", "y", "m")]),
            "^Could not find key",
            id="added-level",
        ),
        pytest.param(
            pd.Index(["x", "y"]),
            "^Obtained and expected data shape are not the same",
            id="flat-columns",
        ),
    ],
)
def test_multiindex_column_changes(dataframe_regression, tmp_path, columns, message):
    df = pd.DataFrame(
        [[1.1, 2.2], [3.3, 4.4]],
        columns=pd.MultiIndex.from_tuples([("a", "x"), ("a", "y")]),
    )
    baseline = tmp_path / "baseline.csv"
    dataframe_regression._dump_fn(df, baseline)
    df.columns = columns

    with pytest.raises(AssertionError, match=message):
        dataframe_regression.check(df, fullpath=baseline)


@pytest.mark.parametrize(
    "index",
    [
        pytest.param(pd.Index(["first", "second"]), id="unnamed"),
        pytest.param(pd.Index(["first", "second"], name=0), id="flat-zero-name"),
        pytest.param(pd.Index(["first", "second"], name=""), id="empty-name"),
        pytest.param(
            pd.MultiIndex.from_arrays([["first", "second"]], names=[0]),
            id="multiindex-zero-name",
        ),
        pytest.param(
            pd.MultiIndex.from_arrays(
                [["a", "a"], ["first", "second"]], names=[None, "rows,\nlabel"]
            ),
            id="quoted-name",
        ),
    ],
)
def test_multiindex_row_index_names(dataframe_regression, tmp_path, index):
    df = pd.DataFrame(
        [[1.1, 2.2], [3.3, 4.4]],
        columns=pd.MultiIndex.from_tuples(
            [("a", "x"), ("a", "y")], names=["group,\nlabel", "value"]
        ),
        index=index,
    )
    baseline = tmp_path / "baseline.csv"
    dataframe_regression._dump_fn(df, baseline)
    dataframe_regression.check(df, fullpath=baseline)

    df.index = df.index.set_names([*df.index.names[:-1], "changed"])
    with pytest.raises(AssertionError, match="^Row index names are not the same"):
        dataframe_regression.check(df, fullpath=baseline)


def test_multiindex_whitespace_row_index_name(dataframe_regression, tmp_path):
    df = pd.DataFrame(
        columns=pd.MultiIndex.from_arrays([[], []], names=["group", "value"]),
        index=pd.Index([1, 2], name=" "),
    )
    baseline = tmp_path / "baseline.csv"
    dataframe_regression._dump_fn(df, baseline)
    dataframe_regression.check(df, fullpath=baseline)

    df.index = df.index.rename("  ")
    with pytest.raises(AssertionError, match="^Row index names are not the same"):
        dataframe_regression.check(df, fullpath=baseline)


def test_multiindex_column_level_names(dataframe_regression, tmp_path):
    df = pd.DataFrame(
        [[1.1, 2.2], [3.3, 4.4]],
        columns=pd.MultiIndex.from_tuples(
            [("a", "x"), ("a", "y")], names=["group", "value"]
        ),
    )
    baseline = tmp_path / "baseline.csv"
    dataframe_regression._dump_fn(df, baseline)
    df.columns.names = ["changed", "value"]

    with pytest.raises(AssertionError, match="^Could not find key"):
        dataframe_regression.check(df, fullpath=baseline)


@pytest.mark.parametrize("index_name", [None, "rows"])
def test_multiindex_first_row_na(dataframe_regression, tmp_path, index_name):
    """An all-NaN first data row is distinct from the row-index names record."""
    df = pd.DataFrame(
        [[np.nan, np.nan], [1.1, 2.2]],
        columns=pd.MultiIndex.from_tuples([("a", "x"), ("a", "y")]),
        index=pd.Index(["first", "second"], name=index_name),
    )
    baseline = tmp_path / "baseline.csv"
    dataframe_regression._dump_fn(df, baseline)
    dataframe_regression.check(df, fullpath=baseline)

    df.index = pd.Index(["changed", "second"], name=index_name)
    with pytest.raises(AssertionError, match="^Values are not sufficiently close"):
        dataframe_regression.check(df, fullpath=baseline)


def test_multiindex_empty_numeric_frame(dataframe_regression, tmp_path):
    df = pd.DataFrame(
        np.empty((0, 2)),
        columns=pd.MultiIndex.from_tuples([("a", "x"), ("a", "y")]),
        index=pd.Index([], name="rows"),
    )
    baseline = tmp_path / "baseline.csv"
    dataframe_regression._dump_fn(df, baseline)
    dataframe_regression.check(df, fullpath=baseline)

    df.loc[0] = [1.1, 2.2]
    with pytest.raises(AssertionError, match="^Data type for data .* are not the same"):
        dataframe_regression.check(df, fullpath=baseline)


@pytest.mark.parametrize(
    ("data", "changed_value"),
    [
        pytest.param([2**53, 2**53 + 2], 2**53 + 1, id="large-integer"),
        pytest.param(pd.Categorical([1, 3], categories=[1, 2, 3]), 2, id="categorical"),
    ],
)
def test_multiindex_exact_values(dataframe_regression, tmp_path, data, changed_value):
    """Quoted index names and long text fields preserve exact numeric comparisons."""
    df = pd.DataFrame(
        {("value",): data, ("label",): ["x" * (128 * 1024 + 1), "short"]},
        index=pd.MultiIndex.from_arrays(
            [["first", "second"], [0, 1]], names=[None, "rows\nlabel"]
        ),
    )
    baseline = tmp_path / "baseline.csv.gz"
    dataframe_regression._dump_fn(df, baseline)
    dataframe_regression.check(df, fullpath=baseline)
    df.iloc[0, 0] = changed_value

    with pytest.raises(AssertionError, match="^Values are not sufficiently close"):
        dataframe_regression.check(
            df, fullpath=baseline, default_tolerance=dict(atol=10)
        )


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
