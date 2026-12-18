#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -ne 3 ]; then
  echo "Usage: $0 <top_left.png> <top_right.png> <bottom_ui.png>"
  exit 1
fi

TOP_OVERLAP="-100"
ROW_OVERLAP="-90"
UI_WIDTH="$(magick "$1" "$2" -background none +smush "$TOP_OVERLAP" \
  -alpha extract -threshold 95% -format "%@" info: | cut -dx -f1)"

magick \
  -gravity center \
  \( "$1" "$2" -background none +smush "$TOP_OVERLAP" \) \
  \( "$3" -filter Lanczos -resize "${UI_WIDTH}x>" \( +clone -background black -shadow 60x32+0+12 \) +swap -background none -layers merge +repage \) \
  -background none -smush "$ROW_OVERLAP" \
  "readme_grid.png"
