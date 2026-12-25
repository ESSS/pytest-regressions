UNRELEASED
----------

Bug Fixes
~~~~~~~~~

* `#283 <https://github.com/ESSS/pytest-regressions/pull/283>`__: ``dataframe_regression`` now accepts ``object`` columns of strings whose first value is missing (``None`` or ``NaN``), as pandas 2 creates for string data with missing values; previously they were rejected as non-numeric data.

3.1.1
-----

*2026-12-23*

Bug Fixes
~~~~~~~~~

* `#292 <https://github.com/ESSS/pytest-regressions/pull/292>`__: ``--regen-from`` no longer skips text files as "changed locally" when they differ only in line endings, so artifacts collected on Linux can be applied to a Windows checkout and vice versa. Artifacts of different platforms can also be applied together, as they no longer disagree because of line endings, and updated references keep their local line endings.

3.1.0
-----

*2026-12-23*

Changes
~~~~~~~

* `#290 <https://github.com/ESSS/pytest-regressions/pull/290>`__: ``--regression-artifacts`` no longer deletes the indexes left in the directory by previous runs: clean the directory before reusing it. As a result, a run without failed checks leaves the directory untouched.
* `#290 <https://github.com/ESSS/pytest-regressions/pull/290>`__: ``--regression-artifacts`` now refuses directories named ``expected`` or ``obtained``, as ``--regen-from`` ignores indexes in folders with those names.
* `#290 <https://github.com/ESSS/pytest-regressions/pull/290>`__: The index files written by ``--regression-artifacts`` are now named ``regression-index-<worker>.json`` instead of ``index-<worker>.json``, to tell them apart from other files in the same directory. As a consequence, ``--regen-from`` does not read artifacts saved by version 3.0.0.

Features
~~~~~~~~

* `#290 <https://github.com/ESSS/pytest-regressions/pull/290>`__: ``--regen-from`` now also finds the artifacts in subdirectories of the given directory or zip file, so the artifacts of several pytest invocations can be uploaded together, even among other files.

3.0.0
-----

*2026-12-15*

Breaking Changes
~~~~~~~~~~~~~~~~

* ``pytest>=7.0`` is now required.
* `#267 <https://github.com/ESSS/pytest-regressions/pull/267>`__: Python 3.10 (EOL) is no longer supported.
* `#237 <https://github.com/ESSS/pytest-regressions/issues/237>`__: ``dataframe_regression`` now applies tolerances to DataFrames with ``MultiIndex`` columns, which are stored with one header row of flattened labels (e.g. ``"('a', 'x')"``) and without their level names; per-column tolerances are keyed by the column tuples. Existing baselines of such DataFrames must be regenerated with ``--force-regen``.
* `#277 <https://github.com/ESSS/pytest-regressions/pull/277>`__: ``dataframe_regression`` and ``num_regression`` now fail when a column of the recorded CSV is missing from the obtained data; previously such columns were silently ignored. Regenerate the baseline with ``--force-regen`` if the column was dropped on purpose.
* `#214 <https://github.com/ESSS/pytest-regressions/issues/214>`__: Regression checks now always compare against the recorded reference in the data directory, instead of a copy in ``tmp_path``, so a same-named file written by the test into ``tmp_path`` no longer replaces it. Custom ``check_fn`` callbacks now receive the recorded reference itself and must only read it.
* `#266 <https://github.com/ESSS/pytest-regressions/pull/266>`__: ``image_regression`` now normalizes the difference of grayscale (``L``) images by their actual band count; previously grayscale differences were under-reported by a factor of 3, so existing ``diff_threshold`` values for grayscale images may need adjusting.

Features
~~~~~~~~

* `#182 <https://github.com/ESSS/pytest-regressions/issues/182>`__: New ``--regression-artifacts=DIR`` command-line option, which copies the expected and obtained files of failed checks into ``DIR`` so they can be uploaded as CI artifacts, and ``--regen-from=PATH``, which applies such artifacts (a directory or zip file) to the local references.
* `#125 <https://github.com/ESSS/pytest-regressions/issues/125>`__: ``data_regression`` now ignores YAML presentation when comparing with the recorded file (indentation, quoting, flow style and mapping order); scalar text, tags and sequence order must still match.
* `#263 <https://github.com/ESSS/pytest-regressions/issues/263>`__: ``file_regression.copy()`` returns a copy of the fixture with some settings changed, e.g. ``file_regression.copy(regen_all=True)`` applies ``--regen-all`` to the checks done through it.
* `#267 <https://github.com/ESSS/pytest-regressions/pull/267>`__: Support for Python 3.15 has been added.

Bug Fixes
~~~~~~~~~

* `#208 <https://github.com/ESSS/pytest-regressions/issues/208>`__: Fixed support for ``pandas.StringDtype`` columns in ``dataframe_regression``, including when the first value is NA.
* `#97 <https://github.com/ESSS/pytest-regressions/issues/97>`__: ``dataframe_regression`` now applies tolerances to floating-point columns and index levels whose values are all whole numbers; previously ``%g`` wrote them without a decimal point, so they were read back as integers and compared exactly.
* ``dataframe_regression`` baselines that are empty or cannot be parsed as CSV now fail with a hint to use ``--force-regen``, which can now replace them; previously the parse error stopped ``--force-regen`` from working.

2.11.0
------

*2026-05-25*

* `#240 <https://github.com/ESSS/pytest-regressions/issues/240>`__: ``file_regression.check`` now short-circuits the pass path with an in-memory byte-exact comparison, skipping the ``.obtained`` write and ``difflib`` when contents already match the expected file. Suites with many ``file_regression`` checks see several-times-faster run times; behaviour on mismatch (and when a custom ``check_fn`` is supplied) is unchanged.

2.10.0
------

*2026-02-10*

* `#225 <https://github.com/ESSS/pytest-regressions/issues/225>`__: Add support for Pandas 3.0 to `dataframe_regression`.

2.9.1
-----

*2026-01-09*

* `#222 <https://github.com/ESSS/pytest-regressions/pull/222>`__: Fix type annotation for ``data_regression.check``.


2.9.0
-----

*2026-01-08*

* `#218 <https://github.com/ESSS/pytest-regressions/pull/218>`__: ``ImageRegression.check`` now supports receiving an ``PIL.Image`` object directly.
* `#220 <https://github.com/ESSS/pytest-regressions/pull/220>`__: Support for Python 3.14 has been added, while Python 3.9 (EOL) has been dropped.

2.8.3
-----

*2025-09-05*

* `#197 <https://github.com/ESSS/pytest-regressions/issues/197>`__: Fixed support for ``pandas.CategoricalDtype``, regressed in ``2.8.1``.

2.8.2
-----

*2025-08-13*

* `#200 <https://github.com/ESSS/pytest-regressions/issues/200>`__: Reintroduced support for ``datetime`` columns in ``dataframe_regression``.

2.8.1
-----

*2025-07-04*

* `#173 <https://github.com/ESSS/pytest-regressions/issues/173>`__: Removed check against numpy-2.0-deprecated ``a`` dtype alias.

2.8.0
-----

*2025-08-30*

* `#192 <https://github.com/ESSS/pytest-regressions/pull/192>`__: Replaced ``datadir`` with the ``lazy_datadir`` fixture for improved performance in test suites with large data directories.

  * **Breaking Change**: If your test suite modifies ``datadir``, you must now override ``lazy_datadir`` instead.


2.7.0
-----

*2025-01-10*

* Python 3.12 and 3.13 are now officially supported.
* Python 3.8 (EOL) is no longer supported.
* `#184 <https://github.com/ESSS/pytest-regressions/pull/184>`__: Added ``fullpath`` parameter to ``image_regression.check``.


2.6.0
-----

*2024-12-17*

* `#132 <https://github.com/ESSS/pytest-regressions/pull/132>`__: Added documentation for specifying custom data directories.
* `#177 <https://github.com/ESSS/pytest-regressions/pull/177>`__: Added new ``round_digits`` to ``data_regression.check``, which when given will round all float values to the given number of dicts (recursively) before saving the data to disk.

2.5.0 (2023-08-31)
------------------

* Dropped support for EOL Python 3.6 and Python 3.7.
* Added support for Python 3.11.

2.4.3 (2023-08-30)
------------------

* `#137 <https://github.com/ESSS/pytest-regressions/pull/137>`__: (Bugfix) Make ``dataframe_regression`` compatible with classes inheriting from ``pandas.DataFrame``.

2.4.2 (2023-01-12)
------------------

* `#119 <https://github.com/ESSS/pytest-regressions/pull/119>`__: (Bugfix) Properly handle missing index ``0``.

2.4.1 (2022-09-17)
------------------

* Compatibility fix for pytest 6.2.


2.4.0 (2022-09-16)
------------------

* New ``--regen-all`` flag, which regenerates all files without failing the tests. Useful to regenerate all files in
  the test suite with a single run.
* The public API is now fully type annotated.
* ``pytest>=6.2`` is now required.

2.3.1 (2022-01-18)
------------------

* `#84 <https://github.com/ESSS/pytest-regressions/pull/84>`__: (Bugfix) Properly handle empty and NaN values on num_regression and dataframe_regression.

2.3.0 (2022-01-04)
------------------

* `#54 <https://github.com/ESSS/pytest-regressions/pull/54>`__: New ``--with-test-class-names`` command-line flag to consider test class names when composing the expected and obtained data filenames. Needed when the same module contains different classes with the same method names.
* `#72 <https://github.com/ESSS/pytest-regressions/pull/72>`__: New ``ndarrays_regression``, for comparing NumPy arrays with arbitrary shape.
* `#74 <https://github.com/ESSS/pytest-regressions/pull/74>`__: Fix ``empty string bug`` on dataframe regression.

2.2.0 (2020-01-27)
------------------

* `#45 <https://github.com/ESSS/pytest-regressions/pull/45>`__: ``num_regression.check`` now accepts any object that can be coerced to a 1d ``numpy`` array with numeric ``dtype`` (e.g. list, tuple, etc).

2.1.1 (2020-12-7)
------------------

* `#35 <https://github.com/ESSS/pytest-regressions/pull/35>`__: New ``dataframe_regression`` fixture to check pandas DataFrames directly.

Note: `2.1.0` was not deployed due to a CI error.

2.0.2 (2020-10-07)
------------------

* `#34 <https://github.com/ESSS/pytest-regressions/pull/34>`__: Fix ``data_regression`` bug that creates empty file on serializing error.

2.0.1 (2020-05-18)
------------------

* `#28 <https://github.com/ESSS/pytest-regressions/pull/28>`__: Fix ``num_regression`` bug when comparing numpy shapes.

2.0.0 (2019-09-10)
------------------

* Drop support for Python 2.7 and 3.5.


1.0.6 (2019-09-10)
------------------

* `#18 <https://github.com/ESSS/pytest-regressions/pull/18>`__: When using ``fill_different_shape_with_nan=True``, a proper ``TypeError`` will be raised for non-float arrays instead of filling integer arrays with "garbage".

* `#22 <https://github.com/ESSS/pytest-regressions/issues/22>`__: Fix warning when comparing arrays of boolean values.

1.0.5 (2018-11-20)
------------------

* `#15 <https://github.com/ESSS/pytest-regressions/pull/15>`__: Remove some extra line separators from the diff output, which makes the representation more compact.

1.0.4 (2018-10-18)
------------------

* Fixed ``DeprecationWarning: invalid escape sequence \W``.

1.0.3 (2018-10-10)
------------------

* Set ``pandas`` ``display.max_columns`` option in ``num_regression`` to prevent
  ``pandas`` from truncating the output (`#3 <https://github.com/ESSS/pytest-regressions/issues/3>`_).


1.0.2 (2018-08-29)
------------------

* Hide traceback of internal functions when displaying failures.

1.0.1 (2018-07-27)
------------------

* Fixed some development dependencies being declared as runtime dependencies.

1.0.0 (2018-07-27)
------------------

* Introduce ``image_regression`` fixture.

0.1.0 (2018-07-26)
------------------

* Initial release.
