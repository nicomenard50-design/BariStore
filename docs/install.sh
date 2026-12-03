#!/bin/sh
# BariStore for a-Shell and a-Shell mini (the install line):
#   curl -fsSL https://raw.githubusercontent.com/nicomenard50-design/BariStore/main/docs/install.sh | sh
# Puts BariStore in Documents/.baristore/app and the `baristore` command in
# Documents/bin (a-Shell looks for commands there). Run it again to install
# the newest build; `baristore update` does the same from BariStore.
#
# What is installed is a fixed release: the file LATEST on main names its
# version, and the code comes from the tag v<version>, never from a branch.
#
# a-Shell's `sh` without -c is dash, so a piped script runs as it is. No `exit`
# in a-Shell (it could close a-Shell's window), no `cd` (the terminal would
# stay in the folder it went to), no `python3 -c` (ios_system joins and splits
# a command's arguments again). The store is not started from here: it would
# read this pipe instead of the terminal. a-Shell names itself in
# TERM_PROGRAM, as BariStore reads it (baristore/ashell.py); a-Shell mini too.

REPOSITORY="nicomenard50-design/BariStore"
LINE="curl -fsSL https://raw.githubusercontent.com/$REPOSITORY/main/docs/install.sh | sh"

if [ "$TERM_PROGRAM" != "a-Shell" ]; then
  echo "BariStore runs in a-Shell or a-Shell mini (free on the App Store)."
  echo "Open one of them and run this line there:"
  echo "  $LINE"
  exit 0
fi

DOCS="$HOME/Documents"
APP="$DOCS/.baristore/app"
WORK="$DOCS/.baristore/install"

ok=1
rm -rf "$WORK"
if ! mkdir -p "$WORK" "$DOCS/bin" 2>/dev/null; then
  echo "Cannot write in $DOCS."
  ok=0
fi
TARBALL="$BARISTORE_TARBALL"
if [ "$ok" = 1 ] && [ -z "$TARBALL" ]; then
  VERSION="$(curl -fsSL "https://raw.githubusercontent.com/$REPOSITORY/main/LATEST" | tr -d ' \r\n')"
  case "$VERSION" in
    ""|*[!0-9a-z.-]*) echo "The newest version cannot be read: check the connection and run the line again."; ok=0;;
    *) TARBALL="https://codeload.github.com/$REPOSITORY/tar.gz/refs/tags/v$VERSION";;
  esac
fi
if [ "$ok" = 1 ]; then
  echo "Downloading BariStore $VERSION..."
  curl -fsSL -o "$WORK/baristore.tar.gz" "$TARBALL" || { echo "The download failed: check the connection and run the line again."; ok=0; }
fi
if [ "$ok" = 1 ]; then
  tar -xzf "$WORK/baristore.tar.gz" -C "$WORK" || { echo "The download is damaged: run the line again."; ok=0; }
fi
SRC=""
if [ "$ok" = 1 ]; then
  for d in "$WORK"/*/baristore; do
    [ -f "$d/__init__.py" ] && [ -f "$d/command.py" ] && SRC="$d"
  done
  [ -n "$SRC" ] || { echo "The download holds no BariStore."; ok=0; }
fi
if [ "$ok" = 1 ] && [ -n "$VERSION" ] && ! grep -q "^VERSION = \"$VERSION\"" "$SRC/__init__.py"; then
  echo "The download is not BariStore $VERSION: nothing was changed."
  ok=0
fi
if [ "$ok" = 1 ]; then
  rm -rf "$APP.old"
  [ -d "$APP" ] && mv "$APP" "$APP.old"
  mkdir -p "$APP" && mv "$SRC" "$APP/baristore" && cp "$APP/baristore/command.py" "$DOCS/bin/baristore" && chmod 755 "$DOCS/bin/baristore" || ok=0
  if [ "$ok" = 1 ]; then
    rm -rf "$APP.old"
  else
    echo "Could not put BariStore in place."
    [ -d "$APP.old" ] && rm -rf "$APP" && mv "$APP.old" "$APP"
  fi
fi
rm -rf "$WORK"
if [ "$ok" = 1 ]; then
  # The pairing tool an early a-Shell build held (its pairing is taken over by BariStore at its first start).
  rm -rf "$DOCS/BariStore/pair.py" "$DOCS/BariStore/page.html" "$DOCS/BariStore/pairing"
  python3 "$DOCS/bin/baristore" --version
  echo "Installed. Type baristore and press Return to open it."
fi
