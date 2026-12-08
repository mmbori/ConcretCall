#!/bin/sh
# usage: build.sh <output-binary>
set -e
cd "$(dirname "$0")"
${CXX:-clang++} $(cat flags.txt) src/shape.cpp src/tri.cpp src/main.cpp -o "$1"
