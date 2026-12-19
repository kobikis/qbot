from pathlib import Path

from qbot.settings import Settings


def test_defaults_are_the_owners_data_dir_and_port_3100() -> None:
    settings = Settings.from_env({})

    assert settings.data_dir == Path.home() / ".local" / "share" / "qbot"
    assert settings.db_path == settings.data_dir / "qbot.db"
    assert settings.port == 3100
    assert settings.origin == "http://localhost:3100"


def test_the_data_dir_and_port_can_be_moved(tmp_path: Path) -> None:
    settings = Settings.from_env({"QBOT_DATA_DIR": str(tmp_path), "QBOT_PORT": "3803"})

    assert settings.db_path == tmp_path / "qbot.db"
    assert settings.origin == "http://localhost:3803"


def test_in_dev_the_browser_uses_vites_port() -> None:
    settings = Settings.from_env({"QBOT_PORT": "3101", "QBOT_UI_PORT": "5173"})

    assert settings.port == 3101
    assert settings.origin == "http://localhost:5173"
