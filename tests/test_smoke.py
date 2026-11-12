import pytest

import teststand
from teststand.cli import main


def test_version() -> None:
    assert teststand.__version__


def test_cli_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert teststand.__version__ in capsys.readouterr().out
