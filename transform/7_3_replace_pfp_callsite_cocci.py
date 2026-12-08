#!/usr/bin/env python3
# utf-8

"""
Generate a Coccinelle .cocci file that transforms function pointer parameter
usage inside function bodies.

Transformations:
  1. Calls to fp_name:
     fp_name(args);
     -> switch (fp_name_signature) { case <enum>: func1(args); break; ... }
  2. fp_name passed as a function argument:
     some_func(arg1, fp_name, arg3);
     -> some_func(arg1, fp_name_signature, arg3);

NOT handled: xx->yy = fp_name  (Coccinelle cannot build the member name
yy_signature from a metavariable).

Value flow between FPs: with --enum-scheme scoped (default) or legacy, the
enum values of different FPs are distinct, so a value passed on by rule 2
to another FP parameter is not one of that parameter's case labels. Use
--enum-scheme global (one id per function) when FP values flow between
parameters or into struct members.

Input:
  --json  pfp_with_signature.json   (fn_name, fp_name, assigned_fn, func_signature)
Output:
  -o pfp_callsite.cocci

Usage:
  python3 7_3_replace_pfp_callsite_cocci.py --json pfp_with_signature.json -o pfp_callsite.cocci
  spatch --sp-file pfp_callsite.cocci --dir <SRC> --in-place
"""

import argparse
import sys
from typing import List

from fp_common import (add_selection_args, enum_name, ensure_cocci_suffix,
                       load_json_list, select_pfp, signature_field)


def generate_header(scheme: str) -> str:
    return f"""//
// Generated Coccinelle rules: Transform FP parameter usage in function bodies
//
//   1. fp_name(args)              -> switch (fp_name_signature) {{ ... }} / direct call
//   2. callee(..., fp_name, ...)  -> callee(..., fp_name_signature, ...)
//   Not handled: E->field = fp_name
//   Enum scheme: {scheme}
//
// Usage:
//   spatch --sp-file <this>.cocci --dir <SRC> --in-place
//
"""


def generate_rules(i: int, e: dict, scheme: str) -> str:
    fn, fp, funcs = e["fn"], e["fp"], e["funcs"]
    sig = signature_field(fp)
    rid = f"r{i}_{fp}"
    out = [f"""
// ============================================================
// {fn}::{fp}
// Assigned functions: {', '.join(funcs)}
// ============================================================
"""]
    if len(funcs) == 1:
        ret_plus = f"+ return {funcs[0]}(ARGS);"
        std_plus = f"+ {funcs[0]}(ARGS);"
    else:
        ret_cases = " ".join(f"case {enum_name(scheme, fn, fp, f)}: return {f}(ARGS);" for f in funcs)
        std_cases = " ".join(f"case {enum_name(scheme, fn, fp, f)}: {f}(ARGS); break;" for f in funcs)
        ret_plus = f"+ switch ({sig}) {{ {ret_cases} default: invalidFunctionWasCalled(); }}"
        std_plus = f"+ switch ({sig}) {{ {std_cases} default: invalidFunctionWasCalled(); break; }}"

    out.append(f"""
@{rid}_call_return@
identifier func = {fn};
identifier fp = {fp};
expression list ARGS;
@@
  func(...) {{
  <...
- return fp(ARGS);
{ret_plus}
  ...>
  }}

@{rid}_call_standalone@
identifier func = {fn};
identifier fp = {fp};
expression list ARGS;
@@
  func(...) {{
  <...
- fp(ARGS);
{std_plus}
  ...>
  }}
""")

    arg_shapes = [
        ("arg",       "expression list E1, E2;\n", "callee(E1,", "  ,E2)"),
        ("arg_first", "expression list E2;\n",     "callee(",    "  ,E2)"),
        ("arg_last",  "expression list E1;\n",     "callee(E1,", "  )"),
        ("arg_only",  "",                          "callee(",    "  )"),
    ]
    for tag, decls, head, tail in arg_shapes:
        out.append(f"""
@{rid}_{tag}@
identifier func = {fn};
identifier fp = {fp};
identifier callee;
{decls}@@
  func(...) {{
  <...
  {head}
- fp
+ {sig}
{tail}
  ...>
  }}
""")
    return "".join(out)


def main():
    ap = argparse.ArgumentParser(
        description="Generate Coccinelle rules to transform FP parameter usage in function bodies")
    ap.add_argument("--json", required=True, help="PFP JSON (after 5_add_func_signatures.py)")
    ap.add_argument("-o", "--output", required=True, help="Output .cocci path")
    add_selection_args(ap, with_enum=True)
    ap.add_argument("--max-fps", type=int, default=5000, help="Safety limit for number of FP parameters")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    sel = select_pfp(load_json_list(args.json), args)
    sel.report("PFP parameters")
    entries = sorted(sel.entries, key=lambda e: (e["fn"], e["fp"]))
    if len(entries) > args.max_fps:
        print(f"[ERROR] too many FP params: {len(entries)} > {args.max_fps}. "
              f"Use --max-fps to override.", file=sys.stderr)
        sys.exit(1)

    out_path = ensure_cocci_suffix(args.output)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(generate_header(args.enum_scheme))
        for i, e in enumerate(entries):
            f.write(generate_rules(i, e, args.enum_scheme))
        f.write(f"\n// Total FP parameters: {len(entries)}\n")

    print(f"\n[SUCCESS] Generated: {out_path}")
    print(f"[INFO] Functions: {len({e['fn'] for e in entries})}, FP parameters: {len(entries)}")
    print(f"[INFO] enum scheme: {args.enum_scheme}")
    if args.enum_scheme != "global":
        print("[NOTE] FP values passed on to other FPs need --enum-scheme global to stay valid.")
    print(f"\n[USAGE]\n  spatch --sp-file {out_path} --dir <SRC> --in-place")


if __name__ == "__main__":
    main()
