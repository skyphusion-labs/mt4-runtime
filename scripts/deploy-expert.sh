#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Copy one Expert source into the terminal and compile it with MetaEditor.
# The terminal runs /portable, so its data folder is the install folder.
#
# MetaEditor's exit code is not a result (1 on a clean compile, 0 on a
# failed one). This trusts only a fresh .ex4 and a log that says 0 errors.
set -eu

src="${1:?usage: deploy-expert.sh EXPERT.mq4}"
if [ ! -f "$src" ]; then
  echo "expert source $src is missing" >&2
  exit 1
fi

PREFIX="${WINEPREFIX:-/home/trader/.mt4}"
terminal=$(python3 -m mt4runtime find-terminal --prefix "$PREFIX")
install_dir=$(dirname "$terminal")
editor="$install_dir/metaeditor.exe"
if [ ! -f "$editor" ]; then
  echo "metaeditor.exe is not next to $terminal" >&2
  exit 1
fi

name=$(basename "$src" .mq4)
# MetaEditor splits its own command line on spaces, so a spaced name
# cannot be compiled from here. Attaching a prebuilt one still works.
case "$name" in
  *" "*)
    echo "expert file name '$name' has a space; rename it to compile it" >&2
    exit 1
    ;;
esac
experts="$install_dir/MQL4/Experts"
mkdir -p "$experts"
cp "$src" "$experts/$name.mq4"
rm -f "$experts/$name.ex4"

log="$install_dir/MQL4/Logs/compile-$name.log"
mkdir -p "$(dirname "$log")"
rm -f "$log"

# MetaEditor splits its own command line on spaces, and the install path
# is "Program Files (x86)". Run from the install folder with relative paths.
(
  cd "$install_dir"
  timeout 120 env -u WINEDEBUG wine metaeditor.exe /portable \
    "/compile:MQL4\\Experts\\$name.mq4" "/log:MQL4\\Logs\\compile-$name.log" \
    >/dev/null 2>&1
) || true

if ! python3 -m mt4runtime compile-log --path "$log"; then
  echo "compile of $name failed" >&2
  exit 1
fi
if [ ! -s "$experts/$name.ex4" ]; then
  echo "compile of $name left no .ex4" >&2
  exit 1
fi
printf '%s\n' "$experts/$name.ex4"
