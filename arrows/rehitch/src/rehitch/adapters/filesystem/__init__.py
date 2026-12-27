from rehitch.adapters.filesystem.atomic_fs import FileTransactionJournal
from rehitch.adapters.filesystem.jsonl_io import (
    MAX_RECORD_BYTES,
    MAX_RECORDS,
    MAX_SOURCE_BYTES,
    parse_jsonl_records,
    read_bounded_bytes,
    read_bounded_jsonl,
    write_jsonl_atomic,
)
from rehitch.adapters.filesystem.memory_fences import drop_memory_fences
from rehitch.adapters.filesystem.open_files import is_file_open, is_named_by_program
from rehitch.adapters.filesystem.os_paths import (
    RehitchPaths,
    RehitchPathStrings,
    claude_project_slug,
    file_uri_to_path,
    normalize_cwd_path,
    path_to_file_uri,
    paths_match,
    resolve_path_strings,
    resolve_paths,
)
from rehitch.adapters.filesystem.path_mentions import (
    is_absolute_anywhere,
    names_project_place,
    path_verdict,
)
from rehitch.adapters.filesystem.programs import find_program, program_env
from rehitch.adapters.filesystem.safe_names import is_safe_file_name, is_safe_relpath, storable_relpath
from rehitch.adapters.filesystem.text_search import find_in_database, find_in_files
from rehitch.adapters.filesystem.user_text import read_text_to_extend
