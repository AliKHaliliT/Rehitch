import sys
from collections.abc import Sequence

from rehitch.facade.cli import main as cli_main


def main(argv: Sequence[str] | None = None) -> int:

    """

    Execute the `rehitch` command-line entry point.


    Parameters
    ----------
    argv : Sequence[str] | None
        Optional explicit CLI arguments; defaults to `sys.argv[1:]` when omitted.


    Returns
    -------
    exit_code : int
        Process exit status returned by the CLI facade.


    Raises
    ------
    None.

    """

    return cli_main(argv)


if __name__ == "__main__":
    sys.exit(main())
