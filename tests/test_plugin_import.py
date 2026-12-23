import subprocess
import sys


def test_plugin_import_without_terminal_reporter() -> None:
    """pytest versions before 8.4 do not expose TerminalReporter at the top level."""
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import pytest; "
            "vars(pytest).pop('TerminalReporter', None); "
            "import pytest_regressions.plugin",
        ],
        check=True,
    )
