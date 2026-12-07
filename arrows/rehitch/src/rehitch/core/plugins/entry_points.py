from importlib.metadata import entry_points

from rehitch.core.logging import get_package_logger

logger = get_package_logger("core.plugins")


def discover_adapter_entry_points(
    group: str = "rehitch.harnesses",
) -> tuple[tuple[str, object], ...]:

    """

    Discover and load registered harness adapter entry points with fault isolation.


    Usage
    -----
    Discovery logs and skips any third-party entry point whose loader raises,
    so one broken installed distribution never breaks the built-in harnesses.
    ```python
    from rehitch.core.plugins import discover_adapter_entry_points

    plugins = discover_adapter_entry_points()
    ```


    Parameters
    ----------
    group : str
        Python entry-point group name consulted for external harness plugins.


    Returns
    -------
    loaded : tuple[tuple[str, object], ...]
        Sorted pairs of entry-point name and successfully loaded factory or adapter object.


    Raises
    ------
    ValueError
        If `group` is not a non-empty string.

    """

    if not isinstance(group, str) or not group.strip():
        raise ValueError(f"group must be a non-empty string. Received: {group} with type {type(group)}")

    discovered = entry_points(group=group)
    ordered = sorted(discovered, key=lambda ep: ep.name)
    loaded_pairs: list[tuple[str, object]] = []
    for ep in ordered:
        try:
            loaded_pairs.append((ep.name, ep.load()))
        except Exception:
            logger.exception("Skipping plugin '%s': failed to load entry point", ep.name)
    return tuple(loaded_pairs)
