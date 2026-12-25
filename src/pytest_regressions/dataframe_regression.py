import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from typing import Optional
from typing import TYPE_CHECKING

import pytest

from .common import import_error_message
from .common import perform_regression_check

if TYPE_CHECKING:
    from pytest_datadir.plugin import LazyDataDir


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
        self._tolerances_dict: Mapping[Any, Mapping[str, float]] = {}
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
                "Expected: %s\n"
                "To update values, use --force-regen option.\n"
                % (obtained_data_shape, expected_data_shape)
            )
            raise AssertionError(error_msg)

    def _check_fn(
        self,
        obtained_filename: Path,
        expected_filename: Path,
        *,
        obtained_float_dtypes: dict[int, type[float]],
        string_positions: list[int],
    ) -> None:
        """
        Check the obtained CSV against the expected one.

        ``obtained_float_dtypes`` maps CSV field positions to ``float`` for the input's
        floating-point index levels and columns, which ``%g`` may have written without
        a decimal point.

        Both files must have the same columns, in any order.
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

        obtained_data = pd.read_csv(str(obtained_filename), dtype=obtained_float_dtypes)
        try:
            expected_data = pd.read_csv(str(expected_filename))
        except (pd.errors.ParserError, pd.errors.EmptyDataError) as error:
            # Raised as AssertionError so that --force-regen can replace the file.
            raise AssertionError(
                f"Could not read the expected data: {error}\n"
                "To update values, use --force-regen option.\n"
            ) from error

        missing = expected_data.columns.difference(obtained_data.columns, sort=False)
        unexpected = obtained_data.columns.difference(expected_data.columns, sort=False)
        if not missing.empty or not unexpected.empty:
            raise AssertionError(
                "Obtained and expected data have different columns.\n"
                f"Missing from the obtained data: {missing.tolist()}\n"
                f"Not in the expected data: {unexpected.tolist()}\n"
                "To update values, use --force-regen option.\n"
            )

        # Preserve literal text like "001" and "NA" without changing how
        # numeric fields are parsed. The recorded columns may be reordered.
        names = set()
        for position in string_positions:
            name = obtained_data.columns[position]
            for column in (obtained_data[name], expected_data[name]):
                if not pd.api.types.is_string_dtype(column) or column.hasnans:
                    names.add(name)
                    break
        if names:
            obtained_text = pd.read_csv(
                obtained_filename, usecols=names, dtype=str, na_filter=False
            )
            expected_text = pd.read_csv(
                expected_filename, usecols=names, dtype=str, na_filter=False
            )

        comparison_tables_dict = {}
        for k in obtained_data.keys():
            obtained_column = obtained_data[k]
            expected_column = expected_data[k]

            tolerance_args = self._tolerances_dict.get(k, self._default_tolerance)

            self._check_data_types(k, obtained_column, expected_column)
            self._check_data_shapes(obtained_column, expected_column)

            if k in names:
                obtained_column = obtained_text[k]
                expected_column = expected_text[k]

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
        # Any, because Mapping keys are invariant and keys may be str or column tuples.
        tolerances: Mapping[Any, Mapping[str, float]] | None = None,
        default_tolerance: dict[str, float] | None = None,
    ) -> None:
        """
        Checks a pandas DataFrame against a previously recorded version, or generates a new file.

        Data is stored and compared as CSV. Floating-point input columns and index
        levels are compared using ``numpy.isclose``, with ``tolerances`` and
        ``default_tolerance``.
        Other supported columns, including strings, booleans, integers and datetimes,
        are compared for equality. Missing values in the same positions compare equal.
        The obtained data must have the same columns as the recorded file, in any order.

        ``MultiIndex`` columns are stored as one header row of flattened labels like
        ``('a', 'x')``; their level names are not stored.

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

        :param fullpath: complete path to the recorded reference, overriding the default path
            under ``original_datadir``. Obtained files are still written to ``lazy_datadir``.

        :param tolerances: dict mapping keys from the data_frame to tolerance settings for the
            given data. Example::

                tolerances={'U': dict(atol=1e-2)}

            For ``MultiIndex`` columns, use the column tuples as keys.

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
        if isinstance(data_frame.columns, pd.MultiIndex):
            # A multi-row CSV header does not round-trip, so store one label per column.
            labels = {column: str(column) for column in data_frame.columns}
            data_frame = data_frame.set_axis(
                [labels[column] for column in data_frame.columns], axis=1
            )
            # Looked up by equality, so keys like `df.columns[0]` (numpy scalars) match.
            tolerances = {
                labels.get(key, key): value for key, value in tolerances.items()
            }
        self._tolerances_dict = tolerances

        if default_tolerance is None:
            default_tolerance = {}
        self._default_tolerance = default_tolerance

        # %g writes whole floats without a decimal point, so read_csv would infer ints.
        # Keys are CSV field positions: the row-index levels first, then the columns.
        csv_dtypes = [
            data_frame.index.get_level_values(level).dtype
            for level in range(data_frame.index.nlevels)
        ] + list(data_frame.dtypes)
        obtained_float_dtypes = {
            position: float
            for position, dtype in enumerate(csv_dtypes)
            if pd.api.types.is_float_dtype(dtype)
        }
        string_positions = [
            position
            for position, dtype in enumerate(
                data_frame.dtypes, data_frame.index.nlevels
            )
            if pd.api.types.is_string_dtype(
                dtype.categories if isinstance(dtype, pd.CategoricalDtype) else dtype
            )
        ]
        dump_fn = functools.partial(self._dump_fn, data_frame)

        with pd.option_context(*self._pandas_display_options):
            perform_regression_check(
                datadir=self.datadir,
                original_datadir=self.original_datadir,
                request=self.request,
                check_fn=functools.partial(
                    self._check_fn,
                    obtained_float_dtypes=obtained_float_dtypes,
                    string_positions=string_positions,
                ),
                dump_fn=dump_fn,
                extension=".csv",
                basename=basename,
                fullpath=fullpath,
                force_regen=self._force_regen,
                with_test_class_names=self._with_test_class_names,
            )
