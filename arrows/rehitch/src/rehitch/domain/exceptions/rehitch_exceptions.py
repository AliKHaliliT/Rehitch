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

    Raised when a target session file or identifier already exists, or a file to extend cannot be read as text.

    """

    exit_code: int = 3


class VerificationFailedError(RehitchError):

    """

    Raised when post-write target read-back fails after transactional rollback completes.

    """

    exit_code: int = 4


class WorkspaceResolutionError(RehitchError):

    """

    Raised when an import has no workspace to bind, because the bundle's own is absent or a network path
    and no `--cwd` override was supplied, or because the supplied one does not exist.


    Attributes
    ----------
    exit_code : int
        Exit code returned by the CLI facade.
    source_cwd : str | None
        Original workspace path recorded inside the exported bundle.
    source_os : str
        Operating system family (`linux`, `darwin`, `nt`, or `unknown`) where the bundle was exported.
    git_remote : str | None
        Sanitized origin remote URL recorded for cloning hints, if available.
    git_branch : str | None
        Active git branch recorded at export time, if available.

    """

    exit_code: int = 1
    source_cwd: str | None
    source_os: str
    git_remote: str | None
    git_branch: str | None

    def __init__(
        self,
        message: str,
        *,
        source_cwd: str | None = None,
        source_os: str = "unknown",
        git_remote: str | None = None,
        git_branch: str | None = None,
    ) -> None:

        """

        Store diagnostic workspace and git hints on the exception for interactive or scripted recovery.


        Parameters
        ----------
        message : str
            Human-readable explanation including recovery instructions.
        source_cwd : str | None
            Workspace directory recorded in the source bundle.
        source_os : str
            Source operating system identifier recorded in the bundle manifest.
        git_remote : str | None
            Sanitized git origin remote URL, when available.
        git_branch : str | None
            Git branch name at export time, when available.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        super().__init__(message)
        self.source_cwd = source_cwd
        self.source_os = source_os
        self.git_remote = git_remote
        self.git_branch = git_branch

