#!/usr/bin/env python3
# utf-8

"""
Generate a Coccinelle .cocci file that replaces function pointer members
inside structs with int signature fields.

Transformation Example:
    Before:
        struct ngx_http_script_copy_code_t {
            void (*code)(ngx_http_script_engine_t *);
            ...
        };

    After:
        struct ngx_http_script_copy_code_t {
            int code_signature;
            ...
        };

Input:
  --json  sfp_with_signature.json   (struct_name, struct_aliases, fp_name, func_signature)
Output:
  -o sfp_decl.cocci

Selection (shared with 6_2 / 6_3 / 5_1 via fp_common.py; pass the same options):
  --skip-fp-list, --remove-list, --no-skip-multi-sig, --skip-unknown
  Only members whose call sites 6_3 will rewrite are retyped.

Usage:
  python3 6_1_replace_sfp_decl2sig_cocci.py --json sfp_with_signature.json -o sfp_decl.cocci
  spatch --sp-file sfp_decl.cocci --dir <SRC> --in-place --include-headers
"""

import argparse
import sys
from typing import List

from fp_common import (add_selection_args, ensure_cocci_suffix, load_json_list,
                       select_sfp, signature_field)


def generate_header() -> str:
    return r"""//
// Generated Coccinelle rules: Replace function pointer members with signature fields
//
//   struct foo { type (*fp_name)(args); };  ->  struct foo { int fp_name_signature; };
//
// Usage:
//   spatch --sp-file <this>.cocci --dir <SRC> --in-place --include-headers
//
"""


def generate_rules_for_member(rid: str, struct_name: str, fp_name: str) -> str:
    sig = signature_field(fp_name)
    shapes = [
        ("named",               "type T;\n", "T (*fp)(P);"),
        ("named_void",          "",          "void (*fp)(P);"),
        ("named_ptr_ret",       "type T;\n", "T *(*fp)(P);"),
        ("named_void_ptr_ret",  "",          "void *(*fp)(P);"),
        ("named_dbl_ptr_ret",   "type T;\n", "T **(*fp)(P);"),
    ]
    out = [f"\n// {struct_name}::{fp_name} -> int {sig}\n"]
    for tag, extra, decl in shapes:
        out.append(f"""
@{rid}_{tag}@
identifier fp = {fp_name};
{extra}parameter list P;
@@
struct {struct_name} {{
...
- {decl}
+ int {sig};
...
}}
""")
    return "".join(out)


def main():
    ap = argparse.ArgumentParser(
        description="Generate Coccinelle rules to replace FP struct members with signature fields")
    ap.add_argument("--json", required=True, help="SFP JSON (after 5_add_func_signatures.py)")
    ap.add_argument("-o", "--output", required=True, help="Output .cocci path")
    add_selection_args(ap, with_enum=False)
    ap.add_argument("--max-structs", type=int, default=5000, help="Safety limit for number of members")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    sel = select_sfp(load_json_list(args.json), args)
    sel.report("SFP members")
    if not sel.entries:
        print("[ERROR] No valid struct FP data found", file=sys.stderr)
        sys.exit(1)
    if len(sel.entries) > args.max_structs:
        print(f"[ERROR] too many members: {len(sel.entries)} > {args.max_structs}. "
              f"Use --max-structs to override.", file=sys.stderr)
        sys.exit(1)

    out_path = ensure_cocci_suffix(args.output)
    n_rules = 0
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(generate_header())
        for i, e in enumerate(sorted(sel.entries, key=lambda e: (e["struct"], e["fp"]))):
            # the member is declared under the tag name; aliases are tried too
            for j, name in enumerate(e["names"]):
                f.write(generate_rules_for_member(f"r{i}_{j}_{e['fp']}", name, e["fp"]))
                n_rules += 1
        f.write(f"\n// Total members: {len(sel.entries)}\n")

    print(f"\n[SUCCESS] Generated: {out_path}")
    print(f"[INFO] Members: {len(sel.entries)}  (rule groups: {n_rules})")
    if args.verbose:
        for e in sel.entries[:10]:
            print(f"[INFO]   {e['struct']}::{e['fp']}")
    print(f"\n[USAGE]\n  spatch --sp-file {out_path} --dir <SRC> --in-place --include-headers")


if __name__ == "__main__":
    main()
