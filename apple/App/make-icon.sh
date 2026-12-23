#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Draws the icons from the lines and circles of android/app/src/main/res/drawable (needs ImageMagick).
set -eu
cd "$(dirname "$0")/Resources/Assets.xcassets/AppIcon.appiconset"
sign() { # scale of the drawing; the rest are options for the background
    scale=$1; shift
    magick -size 1024x1024 "$@" -fill none -stroke white \
        -draw "stroke-linecap round translate 512,512 scale $scale,$scale translate -55,-52 stroke-width 4
            line 36,66 47,44 line 47,44 66,60 line 66,60 74,38" \
        -fill white -stroke none \
        -draw "translate 512,512 scale $scale,$scale translate -55,-52
            circle 36,66 44,66 circle 47,44 53,44 circle 66,60 72,60 circle 74,38 82,38" -depth 8 -strip "$out"
}
out=PNG24:ios.png; sign 12.8 'xc:#0B5C7A'
# On a Mac the picture itself has the round corners and the margin.
out=PNG32:mac1024.png; sign 10.3 xc:none -fill '#0B5C7A' -draw 'roundrectangle 100,100 923,923 185,185'
for size in 16 32 64 128 256 512; do magick mac1024.png -resize "${size}x$size" -strip "PNG32:mac$size.png"; done
