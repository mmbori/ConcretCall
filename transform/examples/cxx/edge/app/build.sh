#!/bin/sh
# usage: build.sh <output-binary>
set -e
cd "$(dirname "$0")"
${CXX:-clang++} $(cat flags.txt) src/a.cpp src/b.cpp -o "$1"
