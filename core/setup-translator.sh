#!/bin/sh
# The translator of the core server (mt_bergamot.py) and the language check's word lists (foreign.py), on this Mac:
#   1. Firefox's translator engine (mozilla/translations, inference/, the commit Hebrew Live for Android 0.35 builds),
#      built as libbergamot_c.dylib (bergamot/CMakeLists.txt; needs cmake, ninja or make, and Xcode's clang);
#   2. Mozilla's models: tiny he→en 1.0 and en→ru 3.0 from Firefox's CDN, each file checked by SHA-256;
#   3. the most frequent words of Hebrew, Russian and English (FrequencyWords, CC BY-SA 4.0) as Hebrew Live for Android
#      ships them.
# Nothing it fetches is committed (see .gitignore). The shared dictionary and the word list are private and are not
# fetched here: see README.md.
set -eu
cd "$(dirname "$0")"
TRANSLATIONS_COMMIT=69c16b73f5e907466799d79e14b8df2241479c41
MOBILE_COMMIT=1b8ddaa72011e2f3949fce22080e9551dccd33c1                      # igor-markin/tirgum-live-android, 0.36.0: assets/lex
CDN=https://firefox-settings-attachments.cdn.mozilla.net/main-workspace/translations-models
BUILD=${TIRGUM_BUILD:-$HOME/.cache/tirgum-core-build}

check() { echo "$2  $1" | shasum -a 256 -c - >/dev/null || { echo "SHA-256 mismatch: $1" >&2; rm -f "$1"; exit 1; }; }

if [ ! -f libbergamot_c.dylib ]; then
    SRC=$BUILD/translations
    if [ "$(git -C "$SRC" rev-parse HEAD 2>/dev/null || true)" != "$TRANSLATIONS_COMMIT" ]; then
        rm -rf "$SRC"; mkdir -p "$SRC"; git -C "$SRC" init -q
        git -C "$SRC" remote add origin https://github.com/mozilla/translations
        git -C "$SRC" fetch -q --depth 1 origin "$TRANSLATIONS_COMMIT"; git -C "$SRC" checkout -q FETCH_HEAD
        git -C "$SRC" submodule update -q --init --recursive --depth 1 inference
    fi
    cmake -S bergamot -B "$BUILD/bergamot-c" -DBERGAMOT_SRC="$SRC/inference" -DCMAKE_BUILD_TYPE=Release
    cmake --build "$BUILD/bergamot-c" --target bergamot_c -j 6
    cp "$BUILD/bergamot-c/libbergamot_c.dylib" .
fi

while read -r pair name file sha; do
    mkdir -p "models/bergamot/$pair"; f="models/bergamot/$pair/$name"
    if [ ! -f "$f" ]; then curl -fsSL -o "$f" "$CDN/$file"; fi
    check "$f" "$sha"
done <<EOF
heen model.bin eb972efb-b367-4196-b695-ff7dc92272a6.bin 7291cab3ec483b8cf524da96201fe947dca8c550132be21a06badeb946b5c079
heen lex.bin f565a912-e45d-476c-a94d-c69ec0224b25.bin 427c88732cb93b28d2a947cace79f62aabceb7d6f4438516e85994b14a73b68e
heen vocab.spm b8975592-4c98-4b56-8111-83125b8200d1.spm 45f5d413b9208c5f24340ab0e20a63604a572784d289baa2d788deea946f79a2
enru model.bin a6257317-71eb-4ca0-83ce-279c77f7b613.bin 0ef9a209c5edc46692750e7505b3695655b1c7c3ec73058b641201ef18c481ce
enru lex.bin bec0fc43-6cb1-4e63-a37f-7f6653fdda77.bin 3587f93c10c1d457f874c2ba7ff4d5e2686fdaf7f3fd179cfefeacab3c6990b9
enru vocab.spm fcd0f93e-defa-4990-9592-370fb368e81d.spm 56ee63e14e8cb926c394242adc3ed7cc602644c3d33058cff2ce2959d52a6258
EOF

mkdir -p lex
for l in he ru en; do
    [ -s "lex/$l.txt" ] || curl -fsSL -o "lex/$l.txt" \
        "https://raw.githubusercontent.com/igor-markin/tirgum-live-android/$MOBILE_COMMIT/app/src/main/assets/lex/$l.txt"
done
./venv/bin/python -c "import mt_bergamot as m; print(m.Bergamot()('שלום וברוכים הבאים'))"
