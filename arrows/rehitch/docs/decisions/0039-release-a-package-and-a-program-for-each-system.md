# 0039. Release a package and a program for each system

Status: Accepted
Date: 2026-12-27

## Context

The package followed the style's rule of a version that stays at 0.0.1, because nobody upgraded through releases ([0013. Pin the style's version at 0.0.1](../inherited/0013-pin-the-styles-version-at-0-0-1.md)). It now gets users. Most of them have a harness and no Python 3.14, and the harnesses themselves are installed with one line that fetches a program.

## Options considered

- Publish on PyPI alone. Rejected because `pipx` needs a Python most machines do not have yet.
- Pack the program into a single file. Rejected because it unpacks itself at every start, which took 1.35 seconds against 0.45 for a folder, and `rehitch` is often called by another program.
- Sign the programs. Put off because certificates cost money every year. A file fetched by the installers is not marked as a download, so Windows and macOS do not warn about it. One saved by a browser is marked, and they do.
- Keep an upload token in the repository. Rejected because PyPI accepts the identity of the workflow itself, which cannot leak.

## Decision

1. The version stands once, in `core/version`, and starts at 0.1.0. The build, the command, and the bundles read it there.
2. A tag publishes the wheel and the source archive on PyPI, and a GitHub release with those, a program for five systems, two installers, and the checksums.
3. PyInstaller builds each program from the wheel of the same release, on the system it is for. The archive holds the licenses of Python and of every package inside, and the build stops when one is missing.
4. The installers write into the user's own folders, ask for no rights, refuse a file whose checksum differs, start the new program before they put it in place, and leave a folder alone that holds something else.
5. Every run that is not a tag builds and installs the same files and publishes nothing.

## Consequences

The programs need glibc 2.35 on Linux and are not made for Alpine, 32-bit systems, or Windows on ARM, which runs the x64 one. The checksums show damage on the way. They come from the same page as the files, so they do not prove who made them. A program is brought up to date by running the installer again.
