from collections.abc import Mapping, Sequence

from rehitch.domain.exceptions import CorruptSessionError


def _add_segment_uuids(seg: object, out: set[str]) -> None:
    if isinstance(seg, Mapping):
        out.update(val for val in seg.values() if isinstance(val, str) and val)
    elif isinstance(seg, list):
        out.update(item for item in seg if isinstance(item, str) and item)


def _collect_preserved_uuids(records: Sequence[Mapping[str, object]]) -> set[str]:
    preserved: set[str] = set()
    for rec in records:
        if rec.get("type") != "system" or rec.get("subtype") != "compact_boundary":
            continue
        _add_segment_uuids(rec.get("preservedSegment"), preserved)
        meta = rec.get("compactMetadata")
        if isinstance(meta, Mapping):
            _add_segment_uuids(meta.get("preservedSegment"), preserved)
    return preserved


def _find_last_matching_uuid(
    records: Sequence[Mapping[str, object]],
    by_uuid: Mapping[str, tuple[int, Mapping[str, object]]],
    *,
    require_convo_type: bool,
    exclude_meta: bool,
) -> str | None:
    for rec in reversed(records):
        uid = rec.get("uuid")
        if not isinstance(uid, str) or uid not in by_uuid or bool(rec.get("isSidechain")):
            continue
        if exclude_meta and bool(rec.get("isMeta")):
            continue
        if require_convo_type and rec.get("type") not in {"user", "assistant"}:
            continue
        return uid
    return None


def _pick_leaf_uuid(
    records: Sequence[Mapping[str, object]],
    by_uuid: Mapping[str, tuple[int, Mapping[str, object]]],
) -> str | None:
    for rec in reversed(records):
        if rec.get("type") == "last-prompt":
            leaf = rec.get("leafUuid")
            if isinstance(leaf, str) and leaf in by_uuid and not bool(by_uuid[leaf][1].get("isSidechain")):
                return leaf
    return (
        _find_last_matching_uuid(records, by_uuid, require_convo_type=True, exclude_meta=True)
        or _find_last_matching_uuid(records, by_uuid, require_convo_type=False, exclude_meta=True)
        or _find_last_matching_uuid(records, by_uuid, require_convo_type=False, exclude_meta=False)
    )


def _next_parent_uuid(
    rec: Mapping[str, object],
    by_uuid: Mapping[str, tuple[int, Mapping[str, object]]],
    visited: set[str],
    preserved_uuids: set[str],
) -> tuple[str | None, bool]:
    is_compact = rec.get("type") == "system" and rec.get("subtype") == "compact_boundary"
    logical = rec.get("logicalParentUuid")
    parent = rec.get("parentUuid")
    if is_compact:
        if isinstance(logical, str) and logical in by_uuid:
            return (None, False) if logical in visited else (logical, False)
        if isinstance(parent, str) and parent in by_uuid:
            return (None, False) if parent in visited else (parent, False)
        return None, False
    if isinstance(parent, str) and parent in by_uuid:
        if parent in visited:
            rec_uid = rec.get("uuid")
            if parent in preserved_uuids or (isinstance(rec_uid, str) and rec_uid in preserved_uuids):
                return None, False
            return parent, True
        return parent, False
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

    preserved_uuids = _collect_preserved_uuids(records)
    walked: list[Mapping[str, object]] = []
    visited: set[str] = set()
    curr: str | None = leaf_uuid
    while curr is not None and curr in by_uuid:
        visited.add(curr)
        _, rec = by_uuid[curr]
        walked.append(rec)
        nxt, is_cycle = _next_parent_uuid(rec, by_uuid, visited, preserved_uuids)
        if is_cycle:
            raise CorruptSessionError("Cycle encountered in Claude session UUID parent chain.")
        curr = nxt

    walked.reverse()
    return walked
