import logging

PACKAGE_LOGGER_NAME = "rehitch"


def get_package_logger(name: str | None = None) -> logging.Logger:

    """

    Return a logger rooted under the `rehitch` namespace without attaching handlers.


    Parameters
    ----------
    name : str | None
        Optional child logger suffix appended after `rehitch.`.


    Returns
    -------
    logging.Logger
        Namespaced logger instance delegating propagation to the root `NullHandler`.


    Raises
    ------
    None.

    """

    return logging.getLogger(PACKAGE_LOGGER_NAME if not name else f"{PACKAGE_LOGGER_NAME}.{name}")
