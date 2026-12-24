#!/bin/sh
# Builds the link firmware with the ESP-IDF container and packs it.  Needs Docker and python3.
#   build.sh [esp32|esp32s3] [WORK_DIR]      esp32: Dongle-M (default), esp32s3: Dongle-MP10
set -eu
here=$(cd "$(dirname "$0")" && pwd)
target=${1:-esp32}
work=${2:-$(mktemp -d)}
mkdir -p "$work/src" "$work/home"
for name in CMakeLists.txt partitions.csv sdkconfig.defaults "sdkconfig.defaults.$target" main "dependencies.$target.lock"; do
  if [ -e "$here/$name" ]; then cp -R "$here/$name" "$work/src/"; fi
done
docker run --rm -u "$(id -u):$(id -g)" -e HOME=/home/build -e IDF_TARGET="$target" -v "$work/home:/home/build" \
  -v "$work/src:/project" -w /project espressif/idf:v5.5.1 idf.py build
cp "$work/src/dependencies.$target.lock" "$here/dependencies.$target.lock"
python3 "$here/pack.py" "$target" "$work/src/build"
