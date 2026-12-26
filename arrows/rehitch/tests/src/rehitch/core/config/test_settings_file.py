from pathlib import Path

import pytest

from rehitch.core.config import FILE_KINDS, load_settings


def test_settings_file_sets_defaults_and_a_value_given_for_one_run_wins(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    assert load_settings(path).files == FILE_KINDS
    path.write_text('files = ["images", "text"]\nmax_records = 7\n', encoding="utf-8")
    config = load_settings(path, max_records=9)
    assert (config.files, config.max_records) == (("images", "text"), 9)


@pytest.mark.parametrize(
    ("text", "named"),
    [('files = ["pictures"]', "files.0"), ("max_record = 7", "max_record"), ("files = [", "Cannot read"), ("max_records = 0", "max_records")],
)
def test_settings_file_with_a_mistake_is_refused_and_the_mistake_named(tmp_path: Path, text: str, named: str) -> None:
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=named):
        load_settings(path)
