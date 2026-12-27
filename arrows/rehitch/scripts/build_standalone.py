"""Build the standalone program for the system this runs on.

Run it in an environment that holds the built wheel and PyInstaller:

    python scripts/build_standalone.py <output folder>

The archive holds one folder, `rehitch`, with the program, its libraries, and the licenses of everything inside.
"""

import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

ENTRY = Path(__file__).resolve().parents[1] / "packaging" / "standalone_entry.py"
SYSTEMS = {"win32": "windows", "darwin": "macos", "linux": "linux"}
MACHINES = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}
REQUIREMENT_NAME = re.compile(r"[A-Za-z0-9._-]+")
LICENSE_NAME = re.compile(r"(?i)(licen[cs]e|copying|notice)")


def name_target() -> str:
    """The system and the processor as the archive's name gives them."""
    return f"{SYSTEMS[sys.platform]}-{MACHINES[platform.machine().lower()]}"


def bundled_distributions() -> list[str]:
    """The package and everything it needs at run time, by name, as this environment holds them."""
    found: list[str] = []
    waiting = ["rehitch"]
    while waiting:
        name = waiting.pop().lower().replace("_", "-")
        if name in found:
            continue
        try:
            requirements = distribution(name).requires or []
        except PackageNotFoundError:
            continue
        found.append(name)
        waiting += [match[0] for item in requirements if "extra ==" not in item and (match := REQUIREMENT_NAME.match(item))]
    return sorted(found)


def read_licenses() -> str:
    """The license of Python and of every bundled package, or an error naming the one that has none."""
    python_license = next(
        (path for path in (Path(sys.base_prefix) / "LICENSE.txt", Path(os.__file__).parent / "LICENSE.txt") if path.is_file()), None
    )
    if python_license is None:
        raise SystemExit("The license of Python was not found, so the program must not be handed on.")
    parts = [f"Python {platform.python_version()}\n\n{python_license.read_text(encoding='utf-8', errors='replace')}"]
    for name in bundled_distributions():
        held = distribution(name)
        texts = [Path(str(held.locate_file(file))) for file in held.files or [] if LICENSE_NAME.search(file.name) and file.suffix != ".py"]
        if not texts:
            raise SystemExit(f"The license of {name} was not found, so the program must not be handed on.")
        parts += [f"{name} {held.version}\n\n{path.read_text(encoding='utf-8', errors='replace')}" for path in texts]
    return f"\n\n{'=' * 78}\n\n".join(parts)


def build(output: Path) -> Path:
    """Build the program, pack it, and say where the archive is."""
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        options = ["--noconfirm", "--onedir", "--console", "--name", "rehitch", "--log-level", "WARN"]
        places = ["--distpath", str(work / "dist"), "--workpath", str(work / "build"), "--specpath", str(work)]
        subprocess.run([sys.executable, "-m", "PyInstaller", *options, *places, str(ENTRY)], check=True)  # noqa: S603  # this interpreter, without a shell
        program = work / "dist" / "rehitch"
        (program / "LICENSES.txt").write_text(read_licenses(), encoding="utf-8")
        name = f"rehitch-{name_target()}"
        if sys.platform == "win32":
            archive = output / f"{name}.zip"
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as packed:
                for path in sorted(program.rglob("*")):
                    packed.write(path, Path("rehitch") / path.relative_to(program))
        else:
            archive = output / f"{name}.tar.gz"
            with tarfile.open(archive, "w:gz") as packed:
                packed.add(program, "rehitch")
        shutil.rmtree(program)
    return archive


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python scripts/build_standalone.py <output folder>")
    print(build(Path(sys.argv[1])))
