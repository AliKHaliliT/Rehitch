from importlib.metadata import entry_points


def discover_adapter_entry_points(
    group: str = "rehitch.harnesses",
) -> tuple[tuple[str, object], ...]:

    """

    Discover and load registered harness adapter entry points sorted by name.


    Parameters
    ----------
    group : str
        Python entry-point group name consulted for external harness plugins.


    Returns
    -------
    loaded : tuple[tuple[str, object], ...]
        Sorted pairs of entry-point name and loaded factory or adapter object.


    Raises
    ------
    None.

    """

    discovered = entry_points(group=group)
    ordered = sorted(discovered, key=lambda ep: ep.name)
    return tuple((ep.name, ep.load()) for ep in ordered)
