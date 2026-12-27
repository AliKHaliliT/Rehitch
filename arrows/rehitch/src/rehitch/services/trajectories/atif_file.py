import io
import json
import tarfile
from compression import zstd

from rehitch.services.trajectories.atif_records import AtifDocument

ATIF_LINES_SUFFIX = ".atif.jsonl"
ATIF_ARCHIVE_SUFFIX = ".atif.tar.zst"


def name_atif_file(path: str, *, holds_files: bool) -> str:

    """

    Complete an output path with the ending that says which of the two forms an ATIF document takes.


    Parameters
    ----------
    path : str
        Path the user gave.
    holds_files : bool
        Whether the session has attached files, which only the archive can carry.


    Returns
    -------
    completed : str
        The same path, with an ending added if it had neither.


    Raises
    ------
    None.

    """

    if path.lower().endswith((".jsonl", ".tar.zst")):
        return path
    return path + (ATIF_ARCHIVE_SUFFIX if holds_files else ATIF_LINES_SUFFIX)


def pack_atif_file(path: str, document: AtifDocument) -> bytes:

    """

    Write an ATIF document as lines of JSON, or as an archive with its attached files.


    Parameters
    ----------
    path : str
        Output path, whose ending chooses the form.
    document : AtifDocument
        Records and files to write.


    Returns
    -------
    packed : bytes
        Contents of the output file, the same for the same document.


    Raises
    ------
    None.

    """

    lines = "".join(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n" for record in document.records)
    text = lines.encode("utf-8")
    if not path.lower().endswith(".tar.zst"):
        return text
    members = [("atif.jsonl", text)]
    members += [(f"blobs/sha256/{digest[:2]}/{digest}", data) for digest, data in sorted(document.blobs.items())]
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w", format=tarfile.PAX_FORMAT) as archive:
        for name, data in members:
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))
    return zstd.compress(packed.getvalue())
