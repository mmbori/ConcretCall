#!/usr/bin/env python3
# utf-8
"""
Step 9 - C++ virtual-call transformation (dispatchers, delegation,
vtable-emission control).

Renders the Step 9 edits recorded by 8_cpp_vtable_signature.py:

  - each virtual method m of a transformed hierarchy is renamed to m_impl
    and gets a shim m that forwards to <Root>::cc_dispatch_m(this, ...)
  - <Root>::cc_dispatch_m switches on __cid__ and calls <Root>::cc_case_m_j,
    which calls Class_j::m_impl directly (generated at the end of the
    class's home translation unit); a single target needs no switch
  - qualified calls B::m(...) become B::m_impl(...) (static binding kept)
  - category I: `virtual`/`override` are removed (destructors keep
    `virtual`), so no vtable dispatch is left for these methods
  - category II: shims stay virtual for the library; application calls are
    routed to the dispatcher

The patch is relative to the Step 8 result. If Step 8 was not applied, the
patch contains both steps.

Usage:
  python3 9_cpp_vcall_transform.py --work-dir cxx_work [--apply]
"""

import argparse
import json
import os
import sys

from cxx_plan import Edit, apply_edits, sha1, unified_patch


def main():
    ap = argparse.ArgumentParser(description="ConcretCall Step 9: C++ virtual-call transformation")
    ap.add_argument("--work-dir", default="cxx_work", help="directory written by Step 8")
    ap.add_argument("-o", "--output", help="patch path (default: <work>/cpp_vcall.patch)")
    ap.add_argument("--apply", action="store_true", help="also write the result in place")
    args = ap.parse_args()

    work = os.path.abspath(args.work_dir)
    with open(os.path.join(work, "plan.json"), "r", encoding="utf-8") as f:
        plan = json.load(f)
    edits = [Edit(**e) for e in plan["edits"]]
    out_path = args.output or os.path.join(work, "cpp_vcall.patch")

    before, after = {}, {}
    step8_missing = []
    for path, info in plan["files"].items():
        with open(os.path.join(work, "orig", info["orig"]), "rb") as f:
            orig = f.read()
        mine = [e for e in edits if e.file == path]
        t8 = apply_edits(orig, [e for e in mine if e.phase == 8])
        t89 = apply_edits(orig, mine)
        try:
            with open(path, "rb") as f:
                current = f.read()
        except OSError:
            print(f"[ERROR] {path}: missing", file=sys.stderr)
            sys.exit(1)
        if current == t8:
            before[path] = t8
        elif current == orig:
            before[path] = orig
            if t8 != orig:
                step8_missing.append(path)
        elif current == t89:
            print(f"[INFO] {path}: already transformed")
            before[path] = t89
        else:
            print(f"[ERROR] {path} changed since Step 8 (neither original nor Step 8 result); "
                  f"re-run Step 8", file=sys.stderr)
            sys.exit(1)
        after[path] = t89

    if step8_missing:
        print(f"[WARN] Step 8 is not applied to {len(step8_missing)} file(s); the patch includes it")

    patch = unified_patch(plan["root"], before, after)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(patch)
    if args.apply:
        for path, data in after.items():
            if data != before[path]:
                with open(path, "wb") as f:
                    f.write(data)

    st = plan["stats"]["step9"]
    rep = plan["report"]
    n_meth = sum(1 for c in rep["components"] for f in c["families"] if f["transformed"])
    n_single = sum(1 for c in rep["components"] for f in c["families"]
                   if f["transformed"] and f["single_target"])
    print(f"[SUCCESS] {out_path}" + ("  (applied)" if args.apply else ""))
    print(f"[INFO] methods transformed: {n_meth} (single target: {n_single})")
    print(f"[INFO] qualified calls kept static: {st['calls']['qualified']}, "
          f"application calls routed: {st['calls']['routed']} "
          f"(left on the virtual shim: {st['calls']['not_routed']})")
    print(f"[INFO] build with the header visible: {plan['header']}")


if __name__ == "__main__":
    main()
