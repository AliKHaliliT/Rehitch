# Releasing

How a version of `rehitch` reaches its users, and what the owner sets up once. [0039. Release a package and a program for each system](decisions/0039-release-a-package-and-a-program-for-each-system.md) holds the reasons.

## What a release holds

| File | For |
| --- | --- |
| The wheel and the source archive, on PyPI and on the release page | `pipx install rehitch`, `uv tool install rehitch`, `pip install rehitch` |
| `rehitch-<system>-<processor>`, a `.zip` for Windows and a `.tar.gz` for macOS and Linux | Everybody without Python 3.14. The folder inside holds the program, its libraries, and their licenses |
| `install.sh` and `install.ps1` | The one-line installation. They fetch the archive, check it, and put the command on the `PATH` |
| `SHA256SUMS.txt` | The checksums the installers compare |

## Set up once

1. In the GitHub settings of the repository, under Environments, create `pypi` and `testpypi`. A required reviewer on `pypi` makes every upload wait for a person.
2. On [pypi.org](https://pypi.org/manage/account/publishing/) and [test.pypi.org](https://test.pypi.org/manage/account/publishing/), add a pending publisher for the project `rehitch`, with the owner `AliKHaliliT`, the repository `Rehitch`, the workflow `release.yml`, and the environment of the same name. No token is stored anywhere.

## Release a version

1. Set `VERSION` in `src/rehitch/core/version/version.py`, and write the section of that version at the top of `CHANGELOG.md`. A test compares the two. Read `README.md` from top to bottom as well, because the page on PyPI shows it unchanged until the next version. Land everything like any other change.
2. Start the Release workflow by hand on `main` with the test index chosen, and try the result in a new virtual environment. Run `pip install "pydantic>=2" "questionary>=2.0"` first and `pip install --no-deps --index-url https://test.pypi.org/simple/ rehitch` after it. Anybody can upload a package of any name to the test index, so nothing but `rehitch` itself may come from there.
3. Tag the commit on `main` as `v<version>` and push the tag. The workflow refuses a tag that names another version, and a commit whose checks have not passed.
4. Try both installers from the release page.

A version on PyPI can be withdrawn and never replaced, so a mistake is mended by the next version.

Any change to the packaging files builds everything on all five systems and publishes nothing.
