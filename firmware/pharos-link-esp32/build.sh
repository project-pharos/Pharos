#!/bin/sh
# Builds the link firmware with the ESP-IDF container and packs it.  Needs Docker and python3.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
work=${1:-$(mktemp -d)}
mkdir -p "$work/src" "$work/home"
for name in CMakeLists.txt partitions.csv sdkconfig.defaults main dependencies.lock; do
  if [ -e "$here/$name" ]; then cp -R "$here/$name" "$work/src/"; fi
done
docker run --rm -u "$(id -u):$(id -g)" -e HOME=/home/build -v "$work/home:/home/build" -v "$work/src:/project" -w /project \
  espressif/idf:v5.5.1 idf.py build
cp "$work/src/dependencies.lock" "$here/dependencies.lock"
python3 "$here/pack.py" "$work/src/build"
