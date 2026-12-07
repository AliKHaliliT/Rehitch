from collections.abc import Mapping, Sequence

from rehitch.domain.exceptions import CorruptSessionError


def _pick_leaf_uuid(
    records: Sequence[Mapping[str, object]],
    by_uuid: Mapping[str, tuple[int, Mapping[str, object]]],
) -> str | None:
    for rec in reversed(records):
        if rec.get("type") == "last-prompt":
            leaf = rec.get("leafUuid")
            if isinstance(leaf, str) and leaf in by_uuid:
                return leaf
    for rec in reversed(records):
        uid = rec.get("uuid")
        rec_type = rec.get("type")
        if (
            isinstance(uid, str)
            and uid in by_uuid
            and not bool(rec.get("isSidechain"))
            and rec_type in {"user", "assistant", "system"}
        ):
            return uid
    for rec in reversed(records):
        uid = rec.get("uuid")
        if isinstance(uid, str) and uid in by_uuid and not bool(rec.get("isSidechain")):
            return uid
    return None


def _next_parent_uuid(
    rec: Mapping[str, object],
    by_uuid: Mapping[str, tuple[int, Mapping[str, object]]],
    visited: set[str],
) -> tuple[str | None, bool]:
    logical = rec.get("logicalParentUuid")
    parent = rec.get("parentUuid")
    if (
        rec.get("type") == "system"
        and rec.get("subtype") == "compact_boundary"
        and isinstance(logical, str)
        and logical in by_uuid
    ):
        return logical, logical in visited
    if isinstance(parent, str) and parent in by_uuid:
        if parent in visited and rec.get("type") == "system" and rec.get("subtype") == "compact_boundary":
            return None, False
        return parent, parent in visited
    return None, False


def extract_active_records(
    records: Sequence[Mapping[str, object]],
) -> list[Mapping[str, object]]:

    """

    Walk from the active leaf record back to the root to discard abandoned branches.


    Parameters
    ----------
    records : Sequence[Mapping[str, object]]
        Parsed JSONL transcript objects in file append order.


    Returns
    -------
    active : list[Mapping[str, object]]
        Chronological root-to-leaf records representing the active conversation branch.


    Raises
    ------
    CorruptSessionError
        When the parent UUID graph contains a non-compaction cycle.

    """

    by_uuid: dict[str, tuple[int, Mapping[str, object]]] = {}
    for idx, rec in enumerate(records):
        uid = rec.get("uuid")
        if isinstance(uid, str) and uid:
            by_uuid[uid] = (idx, rec)

    if not by_uuid:
        return list(records)

    leaf_uuid = _pick_leaf_uuid(records, by_uuid)
    if leaf_uuid is None:
        return list(records)

    walked: list[Mapping[str, object]] = []
    visited: set[str] = set()
    curr: str | None = leaf_uuid
    while curr is not None and curr in by_uuid:
        visited.add(curr)
        _, rec = by_uuid[curr]
        walked.append(rec)
        nxt, is_cycle = _next_parent_uuid(rec, by_uuid, visited)
        if is_cycle:
            raise CorruptSessionError("Cycle encountered in Claude session UUID parent chain.")
        curr = nxt

    walked.reverse()
    return walked
