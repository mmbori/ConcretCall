#!/usr/bin/env python3
# utf-8
"""
Step 8 - C++ class identifiers (and the plan for Step 9).

Parses every C++ translation unit of compile_commands.json with Clang,
reconstructs the polymorphic class hierarchies of the application,
categorises them, and writes:

  <work>/plan.json          every edit of Steps 8 and 9 (original offsets),
                            the hierarchy/method report, file checksums
  <work>/orig/              copies of the original files that will change
  <work>/concretcall_cxx.h  generated header: class-ID enum, cc_cid_holder,
                            cc_cid_tag, invalidFunctionWasCalled()
  <work>/cpp_cid.patch      Step 8 edits: each class of a transformed
                            hierarchy inherits its class-ID tag

Step 8 alone does not change behaviour (classes stay virtual); apply it,
recompile, then run 9_cpp_vcall_transform.py.

Categories (paper §III-E2):
  I    every polymorphic base is an application class -> devirtualized
  II   the hierarchy derives from a library class      -> interface kept
  --   unsupported hierarchies are reported and left unchanged

Usage:
  python3 8_cpp_vtable_signature.py -p build/compile_commands.json \\
      --app-dir /path/to/program/src --work-dir cxx_work \\
      [--classes out/app.cxx_classes.json] [--apply]
"""

import argparse
import json
import os
import re
import shutil
import sys

import cxx_ast
from cxx_plan import Planner, apply_edits, sha1, strip_anon, unified_patch


def load_analyzer_classes(path):
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    by_name = {}
    for c in data.get("classes", []):
        name = strip_anon(c.get("name", ""))
        if name:
            by_name[name] = c
    return data, by_name


def completeness_check(planner, data, by_name):
    """Every analyzer class deriving from a transformed class must be in the plan."""
    transformed = {}
    for comp in planner.components.values():
        if not comp["unsupported"]:
            for k in comp["members"]:
                transformed[strip_anon(planner.classes[k].qualname)] = True
    by_key = {c.get("key"): c for c in data.get("classes", [])}
    missing = []
    for c in data.get("classes", []):
        name = strip_anon(c.get("name", ""))
        if name in transformed:
            continue
        # walk the analyzer's bases
        stack, seen, hit = list(c.get("bases", [])), set(), None
        while stack:
            b = stack.pop()
            if b in seen:
                continue
            seen.add(b)
            bc = by_key.get(b)
            if bc is None:
                continue
            if strip_anon(bc.get("name", "")) in transformed:
                hit = bc.get("name")
                break
            stack.extend(bc.get("bases", []))
        if hit:
            missing.append(f"{name or c.get('key')} (derives from {hit})")
    return missing


def main():
    ap = argparse.ArgumentParser(description="ConcretCall Step 8: C++ class identifiers + plan")
    ap.add_argument("-p", "--compile-commands", required=True, help="compile_commands.json")
    ap.add_argument("--app-dir", action="append", required=True,
                    help="application source directory (repeatable); everything else is library")
    ap.add_argument("--work-dir", default="cxx_work", help="output directory (default: cxx_work)")
    ap.add_argument("--root", help="directory patch paths are relative to (default: common app dir)")
    ap.add_argument("--clang", default="clang++", help="clang++ used to dump the AST")
    ap.add_argument("--clang-arg", action="append", default=[], help="extra argument for clang (repeatable)")
    ap.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 1)
    ap.add_argument("--tu-filter", help="regex: only parse TUs whose path matches")
    ap.add_argument("--include-as", help="text of the #include for the generated header "
                    "(default: its absolute path)")
    ap.add_argument("--nonpolymorphic-base", action="append", default=[], metavar="REGEX",
                    help="library base classes known to be non-polymorphic (repeatable)")
    ap.add_argument("--classes", help="analyzer <tag>.cxx_classes.json: completeness check "
                    "and --prune-unconstructed")
    ap.add_argument("--prune-unconstructed", action="store_true",
                    help="drop dispatcher cases of classes the analyzer never saw constructed")
    ap.add_argument("--no-route-calls", action="store_true",
                    help="category II: keep application calls on the (shim) virtual function")
    ap.add_argument("--allow-parse-errors", action="store_true",
                    help="continue when some TU fails to parse (classes defined there are missed!)")
    ap.add_argument("--allow-incomplete", action="store_true",
                    help="continue when the analyzer reports classes missing from the plan")
    ap.add_argument("--apply", action="store_true", help="also write the Step 8 result in place")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    work = os.path.abspath(args.work_dir)
    os.makedirs(os.path.join(work, "orig"), exist_ok=True)
    header_path = os.path.join(work, "concretcall_cxx.h")
    app_dirs = [os.path.realpath(d) for d in args.app_dir]
    root = os.path.realpath(args.root) if args.root else os.path.commonpath(app_dirs)

    # ---- parse ----
    entries = [e for e in cxx_ast.load_compile_commands(args.compile_commands)
               if cxx_ast.is_cxx_source(e["file"])]
    if args.tu_filter:
        rx = re.compile(args.tu_filter)
        entries = [e for e in entries if rx.search(e["file"])]
    print(f"[1/4] parsing {len(entries)} C++ translation units with {args.clang} (-j {args.jobs})")
    prog = cxx_ast.parse_program(entries, args.clang, app_dirs, args.jobs, args.clang_arg, args.verbose)
    if prog.failed:
        for tu, err in prog.failed:
            print(f"[ERROR] {tu}: {err.strip()[:500]}", file=sys.stderr)
        if not args.allow_parse_errors:
            print("[ERROR] classes defined in a failed TU would be missed; fix the build flags "
                  "or pass --allow-parse-errors", file=sys.stderr)
            sys.exit(1)
    print(f"      records: {len(prog.records)}  out-of-line definitions: "
          f"{sum(len(v) for v in prog.defs_by_usr.values())}  member calls: {len(prog.calls)}")

    # ---- plan ----
    analyzer_data = by_name = None
    if args.classes:
        analyzer_data, by_name = load_analyzer_classes(args.classes)
    include_text = args.include_as or header_path
    planner = Planner(prog, app_dirs, include_text, args.nonpolymorphic_base,
                      analyzer_classes=by_name, prune_unconstructed=args.prune_unconstructed,
                      route_calls=not args.no_route_calls)
    print("[2/4] planning")
    stats = planner.run()
    rep = planner.report()

    if analyzer_data is not None:
        missing = completeness_check(planner, analyzer_data, by_name)
        if missing:
            for m in missing:
                print(f"[ERROR] not in the plan but derives from a transformed class: {m}",
                      file=sys.stderr)
            if not args.allow_incomplete:
                print("[ERROR] such classes would get the wrong class ID; make sure every TU is in "
                      "compile_commands.json (or pass --allow-incomplete)", file=sys.stderr)
                sys.exit(1)

    # ---- files ----
    files = sorted({e.file for e in planner.edits})
    originals = {}
    file_map = {}
    for f in files:
        data = planner.src(f)
        originals[f] = data
        name = sha1(f.encode()) + ".orig"
        with open(os.path.join(work, "orig", name), "wb") as out:
            out.write(data)
        file_map[f] = {"orig": name, "sha1": sha1(data)}

    with open(header_path, "w", encoding="utf-8") as f:
        f.write(planner.header_text())

    plan = {
        "version": 1,
        "root": root,
        "app_dirs": app_dirs,
        "header": header_path,
        "files": file_map,
        "edits": [e.__dict__ for e in planner.edits],
        "stats": stats,
        "report": rep,
    }
    with open(os.path.join(work, "plan.json"), "w", encoding="utf-8") as f:
        json.dump(plan, f, indent=1)

    # ---- step 8 patch ----
    print("[3/4] writing Step 8 patch")
    after8 = {}
    for f in files:
        e8 = [e for e in planner.edits if e.file == f and e.phase == 8]
        after8[f] = apply_edits(originals[f], e8)
    patch = unified_patch(root, originals, after8)
    with open(os.path.join(work, "cpp_cid.patch"), "w", encoding="utf-8") as f:
        f.write(patch)
    if args.apply:
        for f, data in after8.items():
            if data != originals[f]:
                with open(f, "wb") as out:
                    out.write(data)

    # ---- summary ----
    print("[4/4] summary")
    n_ok = sum(1 for c in rep["components"] if c["transformed"])
    for c in rep["components"]:
        state = "transformed" if c["transformed"] else "UNCHANGED"
        nf = sum(1 for f in c["families"] if f["transformed"])
        print(f"      [{c['category']:>2}] {c['root']}: {len(c['classes'])} classes, "
              f"{nf}/{len(c['families'])} methods -> {state}")
        for r in c["unsupported"][:5]:
            print(f"            - {r}")
        for f in c["families"]:
            for r in f["unsupported"][:3]:
                print(f"            - {r}")
    for w in rep["warnings"]:
        print(f"[WARN] {w}")
    print(f"\n[SUCCESS] {n_ok}/{len(rep['components'])} hierarchies planned; "
          f"files to change: {len(files)}")
    print(f"  plan   : {os.path.join(work, 'plan.json')}")
    print(f"  header : {header_path}")
    print(f"  patch  : {os.path.join(work, 'cpp_cid.patch')}"
          + ("  (applied)" if args.apply else f"   apply: patch -p1 -d {root} < ..."))


if __name__ == "__main__":
    main()
