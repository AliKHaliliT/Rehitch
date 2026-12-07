import logging
from importlib.metadata import PackageNotFoundError, version

logging.getLogger("rehitch").addHandler(logging.NullHandler())

try:
    __version__ = version("rehitch")
except PackageNotFoundError:
    __version__ = "0.0.1"

__all__ = ["__version__"]
