from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

FileKind = Literal["images", "text", "documents", "other"]
FILE_KINDS: tuple[FileKind, ...] = ("images", "text", "documents", "other")


_DEFAULT_MAX_TOKENS_BY_HARNESS: dict[str, int] = {
    "claude": 160_000,
    "codex": 220_000,
    "antigravity": 160_000,
    "opencode": 160_000,
}
_LARGE_CONTEXT_BUDGET = 800_000


def _model_aware_budget(harness_id: str, base_budget: int, model: str | None) -> int:
    if not model or not model.strip():
        return base_budget
    normalized = model.strip().lower()
    if harness_id in {"claude", "opencode"} and "[1m]" in normalized:
        return max(base_budget, _LARGE_CONTEXT_BUDGET)
    if harness_id == "opencode" and normalized.startswith("gemini-"):
        return max(base_budget, _LARGE_CONTEXT_BUDGET)
    return base_budget


class RehitchConfig(BaseModel):

    """

    Immutable runtime bounds and default per-harness token budgets for `rehitch`.


    Usage
    -----
    Pass a `RehitchConfig` instance into `RehitchEngineBuilder.with_config` to
    adjust file limits or default target token budgets without reading environment
    variables at import time.
    ```python
    from rehitch import RehitchConfig

    config = RehitchConfig(default_search_limit=50)
    budget = config.budget_for("claude")
    ```


    Attributes
    ----------
    max_source_bytes : int
        Maximum source session file size permitted before parsing.
    max_record_bytes : int
        Maximum byte length permitted for a single JSONL line or protobuf value.
    max_records : int
        Maximum number of records parsed from one source transcript or database.
    default_search_limit : int
        Default maximum session rows returned by catalog search and listing calls.
    max_tokens_by_harness : dict[str, int]
        Default target context token budgets indexed by harness identifier.
    files : tuple[FileKind, ...]
        Kinds of attached files a move between two harnesses carries along.
    redact : tuple[str, ...]
        The user's own words, or patterns that start with `regex:`, that count as secrets in an export.
    backup_days : int
        Days a copy that was replaced stays in the backup folder.
    last_backup_days : int
        Days the newest backup of a session stays there.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    max_source_bytes: int = Field(default=268_435_456, gt=0)
    max_record_bytes: int = Field(default=67_108_864, gt=0)
    max_records: int = Field(default=100_000, gt=0)
    default_search_limit: int = Field(default=25, gt=0)
    max_tokens_by_harness: dict[str, int] = Field(
        default_factory=lambda: dict(_DEFAULT_MAX_TOKENS_BY_HARNESS)
    )
    files: tuple[FileKind, ...] = FILE_KINDS
    redact: tuple[Annotated[str, Field(min_length=3)], ...] = ()
    backup_days: int = Field(default=30, gt=0, le=36_500)
    last_backup_days: int = Field(default=90, gt=0, le=36_500)

    @field_validator("max_tokens_by_harness")
    @classmethod
    def _validate_positive_budgets(cls, value: dict[str, int]) -> dict[str, int]:
        for harness, budget in value.items():
            if budget <= 0:
                raise ValueError(f"Token budget for '{harness}' must be positive, got {budget}.")
        return dict(value)

    def budget_for(self, harness_id: str, model: str | None = None) -> int:

        """

        Return the configured default token budget for `harness_id`, adjusted for known 1M models.


        Parameters
        ----------
        harness_id : str
            Target harness identifier.
        model : str | None
            Optional active model identifier used to recognize larger context windows when using defaults.


        Returns
        -------
        budget : int
            Target context token budget for window fitting.


        Raises
        ------
        None.

        """

        base = self.max_tokens_by_harness.get(harness_id, 160_000)
        default_for_harness = _DEFAULT_MAX_TOKENS_BY_HARNESS.get(harness_id)
        if default_for_harness is not None and base == default_for_harness:
            return _model_aware_budget(harness_id, base, model)
        return base
