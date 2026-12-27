"""Start of the standalone program, which carries its own Python."""

import os
import sys

from rehitch.facade.cli import main


def restore_surroundings() -> None:
    """Give the harnesses this program starts the library paths of the system instead of its own."""
    original = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
    if original is not None:
        os.environ["LD_LIBRARY_PATH"] = original
    elif sys.platform == "linux":
        os.environ.pop("LD_LIBRARY_PATH", None)


if __name__ == "__main__":
    restore_surroundings()
    sys.exit(main())
