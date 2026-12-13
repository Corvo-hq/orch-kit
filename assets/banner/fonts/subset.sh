#!/bin/bash
# usage: assets/banner/fonts/subset.sh      (needs: pip install fonttools brotli)
# Rebuilds the font subsets banner.html embeds, from every character in banner.html. Run it after changing any text.
# Source fonts (SIL Open Font License, see OFL-*.txt) are downloaded once from google/fonts into fonts/.src/.
set -euo pipefail
here=$(cd -P "$(dirname "$0")" && pwd -P)
src=$here/.src
mkdir -p "$src"
get() { [ -s "$src/$2" ] || curl -sSLf -o "$src/$2" "https://github.com/google/fonts/raw/main/ofl/$1"; }
get "notosanstc/NotoSansTC%5Bwght%5D.ttf" NotoSansTC.ttf
get ibmplexmono/IBMPlexMono-Bold.ttf IBMPlexMono-Bold.ttf
get ibmplexmono/IBMPlexMono-Medium.ttf IBMPlexMono-Medium.ttf
text=$(python3 -c 'import sys; print("".join(sorted(set(open(sys.argv[1], encoding="utf-8").read()) | set(map(chr, range(32, 127))))))' "$here/../banner.html")
sub() { pyftsubset "$src/$1" --text="$text" --layout-features='*' --flavor=woff2 --output-file="$here/$2"; }
sub NotoSansTC.ttf NotoSansTC.subset.woff2
sub IBMPlexMono-Bold.ttf IBMPlexMono-Bold.subset.woff2
sub IBMPlexMono-Medium.ttf IBMPlexMono-Medium.subset.woff2
ls -la "$here"/*.woff2
