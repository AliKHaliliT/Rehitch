from collections.abc import Sequence


class RehitchError(Exception):

    """

    Base domain exception carrying a deterministic CLI exit status.


    Attributes
    ----------
    exit_code : int
        Exit code returned by the CLI facade when this error escapes unhandled.

    """

    exit_code: int = 1


class SessionNotFoundError(RehitchError):

    """

    Raised when a requested session ID or path matches zero discoverable sessions.

    """

    exit_code: int = 1


class AmbiguousSessionError(RehitchError):

    """

    Raised when a short session prefix or title matches multiple sessions.


    Attributes
    ----------
    exit_code : int
        Exit code returned by the CLI facade.
    candidates : tuple[str, ...]
        Candidate session identifiers or labels matching the ambiguous lookup.

    """

    exit_code: int = 1
    candidates: tuple[str, ...]

    def __init__(self, message: str, candidates: Sequence[str] = ()) -> None:

        """

        Store the message and matching candidate identifiers on the exception.


        Parameters
        ----------
        message : str
            Human-readable description of the ambiguous match.
        candidates : Sequence[str]
            Candidate session identifiers matched during lookup.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        super().__init__(message)
        self.candidates = tuple(candidates)


class CorruptSessionError(RehitchError):

    """

    Raised when source transcripts fail structural bounds, UTF-8 decoding, graph checks, or binary parsing.

    """

    exit_code: int = 1


class EmptyTimelineError(RehitchError):

    """

    Raised when zero resumable user and assistant exchanges remain after normalization.

    """

    exit_code: int = 1


class TurnBoundaryError(RehitchError):

    """

    Raised when strict mode encounters an unsettled trailing turn and truncation is disallowed.

    """

    exit_code: int = 1


class UnsupportedVersionError(RehitchError):

    """

    Raised when an installed harness CLI or schema version sits outside verified bounds.

    """

    exit_code: int = 1


class TargetConflictError(RehitchError):

    """

    Raised when a target session output file or identifier already exists on disk.

    """

    exit_code: int = 3


class VerificationFailedError(RehitchError):

    """

    Raised when post-write target read-back fails after transactional rollback completes.

    """

    exit_code: int = 4
