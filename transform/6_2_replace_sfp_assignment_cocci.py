#!/usr/bin/env python3
# utf-8

"""
Generate a Coccinelle .cocci file that replaces SFP assignments

    E->fp = func;     /   E.fp = func;     (also &func, NULL, 0)

with

    E->fp_signature = <enum>;   /   E.fp_signature = <enum>;

The member is renamed to match 6_1 (which retypes `fp` into
`int fp_signature`), and the right-hand side becomes the enum value of
(struct, fp, func); see --enum-scheme.

Function pointers are keyed by (struct_name, fp_name). When the same field
name exists in several structs, E is matched with a typed metavariable so
that only expressions of the right struct type are rewritten (--typed).
Typed matching needs Coccinelle to infer the type of E, so run spatch with
--include-headers (or --all-includes).

NOTE: Designated initializers (.fp = func,) are NOT matched by these rules.

Usage:
  python3 6_2_replace_sfp_assignment_cocci.py --json sfp_with_signature.json -o sfp_assign.cocci
  spatch --sp-file sfp_assign.cocci --dir <SRC> --in-place --include-headers
"""

import argparse
import sys

from fp_common import (add_selection_args, enum_name, ensure_cocci_suffix,
                       load_json_list, select_sfp, signature_field,
                       typed_expression_decl)


def cocci_header(scheme: str) -> str:
    return f"""//
// Generated Coccinelle rules: replace SFP assignments with enum values
//
//   E->fp = func;  /  E.fp = func;
//   ->
//   E->fp_signature = <enum>;   (enum scheme: {scheme})
//
// Handles '->' and '.', '&func', and NULL / 0.
// Designated initializers (.fp = func,) are NOT handled.
//
// Usage:
//   spatch --sp-file <this>.cocci --dir <SRC> --in-place --include-headers
//
"""


def expr_decl(names, typed: bool, arrow: bool) -> str:
    if typed:
        return typed_expression_decl(names, pointer=arrow)
    return "expression E;"


def rules_for_pair(rid: str, names, fp: str, func: str, enum: str, typed: bool) -> str:
    sig = signature_field(fp)
    out = [f"""
// ============================================================
// {names[0]}::{fp} := {func}  ==>  {sig} := {enum}
// ============================================================
"""]
    forms = [("arrow", "->", True), ("dot", ".", False)]
    if func in ("NULL", "0"):
        for tag, op, arrow in forms:
            out.append(f"""
@{rid}_{tag}@
{expr_decl(names, typed, arrow)}
@@
- E{op}{fp} = {func}
+ E{op}{sig} = {enum}
  ;
""")
        return "".join(out)

    for tag, op, arrow in forms:
        for amp_tag, amp in (("noamp", ""), ("amp", "&")):
            out.append(f"""
@{rid}_{tag}_{amp_tag}@
{expr_decl(names, typed, arrow)}
identifier func = {func};
@@
- E{op}{fp} = {amp}func
+ E{op}{sig} = {enum}
  ;
""")
    return "".join(out)


def main():
    ap = argparse.ArgumentParser(
        description="Generate cocci rules to replace E.fp/E->fp assignments with enum values")
    ap.add_argument("--json", required=True, help="SFP JSON (after 5_add_func_signatures.py)")
    ap.add_argument("-o", "--output", required=True, help="Output .cocci path")
    add_selection_args(ap, with_enum=True, with_typed=True)
    ap.add_argument("--max-pairs", type=int, default=500000, help="Safety limit for (fp, fn) pairs")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    sel = select_sfp(load_json_list(args.json), args)
    sel.report("SFP members")

    pairs = [(e, fn) for e in sorted(sel.entries, key=lambda e: (e["struct"], e["fp"]))
             for fn in e["funcs"]]
    if len(pairs) > args.max_pairs:
        print(f"[ERROR] too many pairs: {len(pairs)} > {args.max_pairs}. Use --max-pairs to override.",
              file=sys.stderr)
        sys.exit(1)

    out_path = ensure_cocci_suffix(args.output)
    n_typed = 0
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(cocci_header(args.enum_scheme))
        for i, (e, fn) in enumerate(pairs):
            typed = args.typed == "always" or (args.typed == "auto" and e["fp"] in sel.ambiguous_fps)
            n_typed += typed
            enum = enum_name(args.enum_scheme, e["struct"], e["fp"], fn)
            f.write(rules_for_pair(f"r{i}_{e['fp']}", e["names"], e["fp"], fn, enum, typed))
        f.write(f"\n// [DONE] total pairs: {len(pairs)} (typed: {n_typed})\n")

    print(f"[SUCCESS] generated: {out_path}")
    print(f"[INFO] total pairs: {len(pairs)} (typed matching: {n_typed})")
    print(f"[INFO] enum scheme: {args.enum_scheme}")
    print(f"[USAGE] spatch --sp-file {out_path} --dir <SRC> --in-place --include-headers")
    print("[WARNING] Designated initializers (.fp = func,) are not handled by these rules.")


if __name__ == "__main__":
    main()
