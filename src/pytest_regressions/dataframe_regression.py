import os
from pathlib import Path
from typing import Any
from typing import Optional
from typing import TYPE_CHECKING

import pytest

from .common import import_error_message
from .common import perform_regression_check

if TYPE_CHECKING:
    from pytest_datadir.plugin import LazyDataDir


def _writes_index_names_row(index: Any) -> bool:
    """Match pandas' CSV writer for DataFrames with MultiIndex columns.

    Determine whether pandas wrote this record from the source index because
    ``read_csv(index_col=...)`` can mistake an all-NaN first row for index names.
    """
    from pandas import MultiIndex

    if isinstance(index, MultiIndex):
        labels = [name or "" for name in index.names]
    else:
        labels = ["" if index.name is None else index.name]
    return set(labels) != {""}


def _read_dataframe_csv(
    filename: Path, column_levels: int, has_index_names: bool
) -> tuple[Any, list[str] | None]:
    import pandas as pd

    header = list(range(column_levels))
    if not has_index_names:
        return pd.read_csv(filename, header=header), None

    names = pd.read_csv(
        filename,
        header=header,
        nrows=1,
        dtype=str,
        keep_default_na=False,
        skip_blank_lines=False,
    )
    assert not names.empty, "Could not read the row index names."

    # Treat the index names as the header when inferring data types. The header
    # option counts whole CSV records, even when index names span several lines.
    data = pd.read_csv(filename, header=column_levels, skip_blank_lines=False)
    assert len(data.columns) == len(names.columns), "Invalid row index names record."
    data.columns = names.columns
    return data, list(names.iloc[0])


class DataFrameRegressionFixture:
    """
    Pandas DataFrame Regression fixture implementation used on dataframe_regression fixture.
    """

    DISPLAY_PRECISION = 17  # Decimal places
    DISPLAY_WIDTH = 1000  # Max. Chars on outputs
    DISPLAY_MAX_COLUMNS = 1000  # Max. Number of columns (see #3)

    def __init__(
        self,
        datadir: "LazyDataDir",
        original_datadir: Path,
        request: pytest.FixtureRequest,
    ) -> None:
        self._tolerances_dict: dict[Any, dict[str, float]] = {}
        self._default_tolerance: dict[str, float] = {}

        self.request = request
        self.datadir = datadir
        self.original_datadir = original_datadir
        self._force_regen = False
        self._with_test_class_names = False

        self._pandas_display_options = (
            "display.precision",
            DataFrameRegressionFixture.DISPLAY_PRECISION,
            "display.width",
            DataFrameRegressionFixture.DISPLAY_WIDTH,
            "display.max_columns",
            DataFrameRegressionFixture.DISPLAY_MAX_COLUMNS,
        )

    def _check_data_types(
        self, key: Any, obtained_column: Any, expected_column: Any
    ) -> None:
        """
        Check if data type of obtained and expected columns are the same. Fail if not.
        Helper method used in _check_fn method.
        """
        try:
            import numpy as np
        except ModuleNotFoundError:
            raise ModuleNotFoundError(import_error_message("NumPy"))

        __tracebackhide__ = True
        obtained_data_type = obtained_column.values.dtype.type
        expected_data_type = expected_column.values.dtype.type
        if obtained_data_type != expected_data_type:
            # Check if both data types are comparable as numbers (float, int, short, bytes, etc...)
            if np.issubdtype(obtained_data_type, np.number) and np.issubdtype(
                expected_data_type, np.number
            ):
                return

            # In case they are not, assume they are not comparable
            error_msg = (
                "Data type for data %s of obtained and expected are not the same.\n"
                "Obtained: %s\n"
                "Expected: %s\n" % (key, obtained_data_type, expected_data_type)
            )
            raise AssertionError(error_msg)

    def _check_data_shapes(self, obtained_column: Any, expected_column: Any) -> None:
        """
        Check if obtained and expected columns have the same size.
        Helper method used in _check_fn method.
        """
        __tracebackhide__ = True

        obtained_data_shape = obtained_column.values.shape
        expected_data_shape = expected_column.values.shape
        if obtained_data_shape != expected_data_shape:
            error_msg = (
                "Obtained and expected data shape are not the same.\n"
                "Obtained: %s\n"
                "Expected: %s\n" % (obtained_data_shape, expected_data_shape)
            )
            raise AssertionError(error_msg)

    def _check_fn(
        self, obtained_filename: Path, expected_filename: Path, *, data_frame: Any
    ) -> None:
        """Compare the CSV snapshots using the source frame's header layout.

        Match MultiIndex tolerances by the original column labels in CSV order.
        CSV parsing can change label types or rename labels that serialize alike.
        """
        try:
            import numpy as np
        except ModuleNotFoundError:
            raise ModuleNotFoundError(import_error_message("NumPy"))
        try:
            import pandas as pd
        except ModuleNotFoundError:
            raise ModuleNotFoundError(import_error_message("Pandas"))

        __tracebackhide__ = True

        has_multiindex_columns = isinstance(data_frame.columns, pd.MultiIndex)
        column_levels = data_frame.columns.nlevels
        has_index_names = has_multiindex_columns and _writes_index_names_row(
            data_frame.index
        )
        obtained_data, obtained_index_names = _read_dataframe_csv(
            obtained_filename, column_levels, has_index_names
        )
        try:
            expected_data, expected_index_names = _read_dataframe_csv(
                expected_filename, column_levels, has_index_names
            )
        except (pd.errors.ParserError, pd.errors.EmptyDataError) as error:
            raise AssertionError(
                f"Could not parse the expected results.\n{error}\n"
                "To update values, use --force-regen option.\n"
            ) from error

        assert (
            obtained_index_names == expected_index_names
        ), "Row index names are not the same."

        column_tolerances = []
        if has_multiindex_columns:
            if column_levels == 1:
                # A single header row is parsed as a flat Index.
                for frame in (obtained_data, expected_data):
                    frame.columns = pd.MultiIndex.from_arrays([frame.columns])

            column_tolerances = [self._default_tolerance] * data_frame.index.nlevels
            tolerance_keys = data_frame.columns
        else:
            tolerance_keys = obtained_data.columns

        column_tolerances.extend(
            self._tolerances_dict.get(key, self._default_tolerance)
            for key in tolerance_keys
        )

        comparison_tables_dict = {}
        for k, tolerance_args in zip(
            obtained_data.columns, column_tolerances, strict=True
        ):
            obtained_column = obtained_data[k]
            expected_column = expected_data.get(k)

            if expected_column is None:
                error_msg = f"Could not find key '{k}' in the expected results.\n"
                error_msg += "Keys in the obtained data table: ["
                for k in obtained_data.keys():
                    error_msg += f"'{k}', "
                error_msg += "]\n"
                error_msg += "Keys in the expected data table: ["
                for k in expected_data.keys():
                    error_msg += f"'{k}', "
                error_msg += "]\n"
                error_msg += "To update values, use --force-regen option.\n\n"
                raise AssertionError(error_msg)

            self._check_data_types(k, obtained_column, expected_column)
            self._check_data_shapes(obtained_column, expected_column)

            if np.issubdtype(obtained_column.values.dtype.type, np.inexact):
                not_close_mask = ~np.isclose(
                    obtained_column.values,
                    expected_column.values,
                    equal_nan=True,
                    **tolerance_args,
                )
            else:
                not_close_mask = obtained_column.values != expected_column.values
                # If Empty/NaN data is expected, then the values are equal:
                not_close_mask[
                    np.logical_and(
                        pd.isna(obtained_column.values), pd.isna(expected_column.values)
                    )
                ] = False

            if np.any(not_close_mask):
                diff_ids = np.where(not_close_mask)[0]
                diff_obtained_data = obtained_column[diff_ids]
                diff_expected_data = expected_column[diff_ids]
                if obtained_column.values.dtype == bool:
                    diffs = np.logical_xor(obtained_column, expected_column)[diff_ids]
                elif (
                    obtained_column.values.dtype == object
                    or obtained_column.values.dtype == "str"
                ):
                    diffs = diff_obtained_data.copy()
                    diffs[:] = "?"
                else:
                    diffs = np.abs(obtained_column - expected_column)[diff_ids]

                comparison_table = pd.concat(
                    [diff_obtained_data, diff_expected_data, diffs], axis=1
                )
                comparison_table.columns = [f"obtained_{k}", f"expected_{k}", "diff"]
                comparison_tables_dict[k] = comparison_table

        if len(comparison_tables_dict) > 0:
            error_msg = "Values are not sufficiently close.\n"
            error_msg += "To update values, use --force-regen option.\n\n"
            for k, comparison_table in comparison_tables_dict.items():
                error_msg += f"{k}:\n{comparison_table}\n\n"
            if (
                obtained_column.values.dtype == object
                or obtained_column.values.dtype == "str"
            ):
                error_msg += (
                    "WARNING: diffs for this kind of data type cannot be computed."
                )
            raise AssertionError(error_msg)

    def _dump_fn(self, data_object: Any, filename: Path) -> None:
        """
        Dump dict contents to the given filename
        """
        data_object.to_csv(
            str(filename),
            float_format=f"%.{DataFrameRegressionFixture.DISPLAY_PRECISION}g",
        )

    def check(
        self,
        data_frame: Any,
        basename: str | None = None,
        fullpath: Optional["os.PathLike[str]"] = None,
        tolerances: dict[Any, dict[str, float]] | None = None,
        default_tolerance: dict[str, float] | None = None,
    ) -> None:
        """
        Checks a pandas DataFrame against a previously recorded version, or generates a new file.

        Data is stored and compared as CSV. Floating-point columns read from CSV are
        compared using ``numpy.isclose``, with ``tolerances`` and ``default_tolerance``.
        Other supported columns, including strings, booleans, integers and datetimes,
        are compared for equality. Missing values in the same positions compare equal.

        Example::

            data_frame = pandas.DataFrame.from_dict({
                'U_gas': U[0][positions],
                'U_liquid': U[1][positions],
                'gas_vol_frac [-]': vol_frac[0][positions],
                'liquid_vol_frac [-]': vol_frac[1][positions],
                'P': Pa_to_bar(P)[positions],
            })
            dataframe_regression.check(data_frame)

        Numeric and string columns can be checked together.

        .. code-block:: python

            data_frame = pandas.DataFrame({
                'measurement': [1.25, 2.5],
                'label': ['gas', 'liquid'],
            })
            dataframe_regression.check(data_frame)

        :param data_frame: pandas DataFrame containing data for regression check.

        :param basename: basename of the file to test/record. If not given the name
            of the test is used.

        :param fullpath: complete path to use as a reference file. This option
            will ignore embed_data completely, being useful if a reference file is located
            in the session data dir for example.

        :param tolerances: dict mapping CSV column names to tolerance settings. For
            ``MultiIndex`` columns, use the original column tuples as keys. Floating-point
            row index values in these DataFrames use ``default_tolerance``. Example::

                tolerances={'U': dict(atol=1e-2)}

        :param default_tolerance: dict mapping the default tolerance for the current check
            call. Example::

                default_tolerance=dict(atol=1e-7, rtol=1e-18).

            If not provided, will use defaults from numpy's ``isclose`` function.

        ``basename`` and ``fullpath`` are exclusive.
        """
        try:
            import pandas as pd
        except ModuleNotFoundError:
            raise ModuleNotFoundError(import_error_message("Pandas"))

        import functools

        __tracebackhide__ = True

        assert isinstance(data_frame, pd.DataFrame), (
            "Only pandas DataFrames are supported on dataframe_regression fixture.\n"
            "Object with type '%s' was given." % (str(type(data_frame)),)
        )

        for column in data_frame.columns:
            array = data_frame[column]

            # Categorical columns (numbers mapped to strings) are supported.
            if isinstance(array.dtype, pd.CategoricalDtype):
                continue

            # pandas StringDtype columns are supported (#208).
            if isinstance(array.dtype, pd.StringDtype):
                continue

            # Arrays of strings are supported.
            if (array.dtype.kind == "O") and (type(array.iloc[0]) is str):
                continue
            # Rejected: timedelta, objects, zero-terminated bytes, unicode strings and raw data
            assert array.dtype.kind not in ["m", "O", "S", "U", "V"], (
                "Only numeric data/datatime objects are supported on dataframe_regression fixture.\n"
                "Array with type '%s' was given." % (str(array.dtype),)
            )

        if tolerances is None:
            tolerances = {}
        self._tolerances_dict = tolerances

        if default_tolerance is None:
            default_tolerance = {}
        self._default_tolerance = default_tolerance

        dump_fn = functools.partial(self._dump_fn, data_frame)

        with pd.option_context(*self._pandas_display_options):
            perform_regression_check(
                datadir=self.datadir,
                original_datadir=self.original_datadir,
                request=self.request,
                check_fn=functools.partial(self._check_fn, data_frame=data_frame),
                dump_fn=dump_fn,
                extension=".csv",
                basename=basename,
                fullpath=fullpath,
                force_regen=self._force_regen,
                with_test_class_names=self._with_test_class_names,
            )
