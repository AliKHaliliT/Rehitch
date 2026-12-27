#!/bin/sh
# Install the standalone rehitch program for this user on macOS or Linux, or bring it up to date.
#
#   curl -fsSL https://github.com/AliKHaliliT/Rehitch/releases/latest/download/install.sh | sh
#
# REHITCH_INSTALL_DIR   folder the program goes into       (default: ~/.local/lib/rehitch)
# REHITCH_BIN_DIR       folder the command is linked from  (default: ~/.local/bin)
# REHITCH_DOWNLOAD_URL  address of the release files       (default: the latest release)

set -eu

stop() {
    printf 'rehitch was not installed: %s\n' "$1" >&2
    exit 1
}

fetch() {
    if command -v curl >/dev/null 2>&1; then
        curl -fsSL "$1" -o "$2" || stop "$1 could not be downloaded."
    elif command -v wget >/dev/null 2>&1; then
        wget -q "$1" -O "$2" || stop "$1 could not be downloaded."
    else
        stop "neither curl nor wget is installed."
    fi
}

hash_of() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$1" | cut -d ' ' -f 1
    else
        shasum -a 256 "$1" | cut -d ' ' -f 1
    fi
}

name_target() {
    case "$(uname -s)" in
        Darwin) system=macos ;;
        Linux) system=linux ;;
        *) stop "there is no program for $(uname -s). Use pipx install rehitch." ;;
    esac
    case "$(uname -m)" in
        x86_64 | amd64) machine=x64 ;;
        arm64 | aarch64) machine=arm64 ;;
        *) stop "there is no program for a $(uname -m) processor. Use pipx install rehitch." ;;
    esac
    # A terminal under Rosetta reports the wrong processor.
    if [ "$system" = macos ] && [ "$(sysctl -n sysctl.proc_translated 2>/dev/null || echo 0)" = 1 ]; then
        machine=arm64
    fi
    if [ "$system" = linux ] && ldd --version 2>&1 | grep -qi musl; then
        stop "the program needs glibc, and this system uses musl. Use pipx install rehitch."
    fi
    printf '%s-%s\n' "$system" "$machine"
}

main() {
    source_url=${REHITCH_DOWNLOAD_URL:-https://github.com/AliKHaliliT/Rehitch/releases/latest/download}
    install_dir=${REHITCH_INSTALL_DIR:-$HOME/.local/lib/rehitch}
    bin_dir=${REHITCH_BIN_DIR:-$HOME/.local/bin}
    target=$(name_target)
    archive="rehitch-$target.tar.gz"

    if [ -e "$install_dir" ] && [ ! -f "$install_dir/rehitch" ]; then
        stop "$install_dir exists and holds something else."
    fi
    if [ -e "$bin_dir/rehitch" ] && [ ! -L "$bin_dir/rehitch" ]; then
        stop "$bin_dir/rehitch exists and was not put there by this installer."
    fi

    mkdir -p "$(dirname "$install_dir")" "$bin_dir"
    # On the same disk as the target, so that the last step is a rename.
    work=$(mktemp -d "$(dirname "$install_dir")/.rehitch-install.XXXXXX")
    trap 'rm -rf "$work"' EXIT
    trap 'exit 1' HUP INT TERM

    printf 'Downloading %s\n' "$archive"
    fetch "$source_url/$archive" "$work/$archive"
    fetch "$source_url/SHA256SUMS.txt" "$work/SHA256SUMS.txt"
    expected=$(grep " [* ]*$archive\$" "$work/SHA256SUMS.txt" | cut -d ' ' -f 1)
    [ -n "$expected" ] || stop "the release names no checksum for $archive."
    [ "$(hash_of "$work/$archive")" = "$expected" ] || stop "$archive is damaged. Its checksum does not match."

    tar -xzf "$work/$archive" -C "$work"
    version=$("$work/rehitch/rehitch" --version) || stop "the program does not start on this system. Use pipx install rehitch."
    if [ -e "$install_dir" ]; then
        mv "$install_dir" "$work/previous"
    fi
    mv "$work/rehitch" "$install_dir"
    ln -sf "$install_dir/rehitch" "$bin_dir/rehitch"
    printf 'Installed %s in %s\n' "$version" "$install_dir"

    case ":$PATH:" in
        *":$bin_dir:"*) printf 'Run: rehitch providers\n' ;;
        *) printf 'Add this line to the settings file of your shell, then open a new terminal:\n  export PATH="%s:$PATH"\n' "$bin_dir" ;;
    esac
}

main
