import tomllib
from pathlib import Path

from pydantic import ValidationError

from rehitch.core.config.rehitch_config import RehitchConfig

SETTINGS_FILE_NAME = "config.toml"


def load_settings(path: Path, **overrides: object) -> RehitchConfig:

    """

    Read the user's settings file, with values given for one run on top.


    Parameters
    ----------
    path : Path
        Settings file; one that does not exist leaves every default in place.
    **overrides : object
        Fields of `RehitchConfig` that win over the file.


    Returns
    -------
    config : RehitchConfig
        Validated settings.


    Raises
    ------
    ValueError
        When the file is not valid TOML, names a setting that does not exist, or gives one a value it cannot have.

    """

    stored: dict[str, object] = {}
    if path.is_file():
        try:
            with path.open("rb") as handle:
                stored = tomllib.load(handle)
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
            raise ValueError(f"Cannot read the settings in {path}: {exc}") from exc
    try:
        return RehitchConfig.model_validate({**stored, **overrides})
    except ValidationError as exc:
        first = exc.errors(include_url=False)[0]
        name = ".".join(str(part) for part in first["loc"])
        raise ValueError(f"Setting `{name}` in {path} is not valid: {first['msg']}") from exc
