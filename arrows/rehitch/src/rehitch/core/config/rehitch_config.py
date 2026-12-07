from pydantic import BaseModel, ConfigDict, Field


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

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    max_source_bytes: int = 268_435_456
    max_record_bytes: int = 67_108_864
    max_records: int = 100_000
    default_search_limit: int = 25
    max_tokens_by_harness: dict[str, int] = Field(
        default_factory=lambda: {
            "claude": 160_000,
            "codex": 220_000,
            "antigravity": 800_000,
            "opencode": 160_000,
        }
    )

    def budget_for(self, harness_id: str) -> int:

        """

        Return the configured default token budget for `harness_id`.


        Parameters
        ----------
        harness_id : str
            Target harness identifier.


        Returns
        -------
        budget : int
            Target context token budget for window fitting.


        Raises
        ------
        None.

        """

        return self.max_tokens_by_harness.get(harness_id, 160_000)
