#!/bin/sh
# Run Steps 8 and 9 on an example program in a scratch copy and check that
# the transformed program behaves exactly like the original.
#   usage: run_example.sh [shapes|edge] [scratch-dir]   (needs clang++, python3, patch)
#     shapes : two hierarchies, one deriving from a "library" class (lib/)
#     edge   : corner cases + hierarchies that must be left unchanged
set -e
EX=${1:-shapes}
HERE=$(cd "$(dirname "$0")" && pwd)
T=$(cd "$HERE/../.." && pwd)
W=${2:-$(mktemp -d)}
mkdir -p "$W"; W=$(cd "$W" && pwd)
rm -rf "$W/app" "$W/lib" "$W/work"
cp -r "$HERE/$EX/app" "$W/"
[ -d "$HERE/$EX/lib" ] && cp -r "$HERE/$EX/lib" "$W/"

# compile_commands.json for the scratch copy
python3 - "$W/app" <<'PY'
import json, shlex, sys
d = sys.argv[1]
flags = shlex.split(open(f"{d}/flags.txt").read())
tus = open(f"{d}/tus.txt").read().split()
json.dump([{"directory": d, "file": f"src/{f}",
            "arguments": ["clang++"] + flags + ["-c", f"src/{f}", "-o", f"/tmp/{f}.o"]}
           for f in tus], open(f"{d}/compile_commands.json", "w"), indent=1)
PY

count_indirect() {   # $1 = app dir
  for f in $(cat "$1/tus.txt"); do
    (cd "$1" && clang++ $(cat flags.txt) -g0 -S -emit-llvm "src/$f" -o - 2>/dev/null)
  done | grep -cE '(call|invoke) [^@]*%[A-Za-z0-9_.]+\(' || true
}

echo "== original ($EX)"; "$W/app/build.sh" "$W/orig.bin"; "$W/orig.bin" > "$W/orig.out"
echo "   indirect calls in IR: $(count_indirect "$W/app")"

echo "== Step 8"
python3 "$T/8_cpp_vtable_signature.py" -p "$W/app/compile_commands.json" \
    --app-dir "$W/app" --work-dir "$W/work" --apply | sed -n '/summary/,$p'
"$W/app/build.sh" "$W/s8.bin"; "$W/s8.bin" > "$W/s8.out"
cmp -s "$W/orig.out" "$W/s8.out" && echo "   output identical to the original" || { echo "   OUTPUT DIFFERS"; exit 1; }

echo "== Step 9"
python3 "$T/9_cpp_vcall_transform.py" --work-dir "$W/work" --apply
"$W/app/build.sh" "$W/s9.bin"; "$W/s9.bin" > "$W/s9.out"
cmp -s "$W/orig.out" "$W/s9.out" && echo "   output identical to the original" || { echo "   OUTPUT DIFFERS"; exit 1; }
echo "   indirect calls in IR: $(count_indirect "$W/app")"
echo "   patches: $W/work/cpp_cid.patch, $W/work/cpp_vcall.patch"
