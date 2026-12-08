#!/usr/bin/env python3
# utf-8

"""
Generate a Coccinelle .cocci file that transforms function pointer arguments
to signature enum values at call sites.

Transformation Example (enum scheme 'scoped'):
    Before:
        ngx_http_read_client_request_body(r, ngx_http_upstream_init);
    After:
        ngx_http_read_client_request_body(r,
            ngx_http_read_client_request_body_post_handler_ngx_http_upstream_init);

Also handles &func, NULL and 0.

Input:
  --json  pfp_with_signature.json   (fn_name, fp_name, fp_sequence, assigned_fn)
Output:
  -o pfp_assign.cocci

Selection and enum naming are shared with 7_1 / 7_3 / 5_1 (fp_common.py);
pass the same --skip-fp-list / --remove-list / --no-skip-multi-sig /
--skip-unknown / --enum-scheme options to all of them.

Usage:
  python3 7_2_replace_pfp_assignment_cocci.py --json pfp_with_signature.json -o pfp_assign.cocci
  spatch --sp-file pfp_assign.cocci --dir <SRC> --in-place
"""

import argparse
import sys
from collections import defaultdict
from typing import List

from fp_common import (add_selection_args, enum_name, ensure_cocci_suffix,
                       load_json_list, select_pfp)


def generate_header(scheme: str) -> str:
    return f"""//
// Generated Coccinelle rules: Transform function pointer arguments to signature enums
//
//   func_call(arg1, assigned_fn, arg2)  ->  func_call(arg1, <enum>, arg2)
//   (&assigned_fn, NULL and 0 are handled as well; enum scheme: {scheme})
//
// Usage:
//   spatch --sp-file <this>.cocci --dir <SRC> --in-place
//
"""


def arg_rule(rid: str, fn_name: str, seq: int, minus: str, plus: str, ident: str = "") -> str:
    ident_decl = f"identifier arg = {ident};\n" if ident else ""
    return f"""
@{rid}@
identifier func = {fn_name};
{ident_decl}expression list[{seq - 1}] E1;
expression list E2;
@@
  func(E1,
- {minus}
+ {plus}
  ,E2)
"""


def generate_rules_for_entry(i: int, e: dict, scheme: str) -> str:
    fn, fp, seq, funcs = e["fn"], e["fp"], e["seq"], e["funcs"]
    out = [f"""
// ============================================================
// {fn}: arg {seq} ({fp}) <- {', '.join(funcs)}
// ============================================================
"""]
    for j, func in enumerate(funcs):
        enum = enum_name(scheme, fn, fp, func)
        out.append(arg_rule(f"r{i}_{j}_direct", fn, seq, "arg", enum, func))
        out.append(arg_rule(f"r{i}_{j}_addr", fn, seq, "&arg", enum, func))
    out.append(arg_rule(f"r{i}_null", fn, seq, "NULL", enum_name(scheme, fn, fp, "NULL")))
    out.append(arg_rule(f"r{i}_zero", fn, seq, "0", enum_name(scheme, fn, fp, "0")))
    return "".join(out)


def main():
    ap = argparse.ArgumentParser(
        description="Generate Coccinelle rules to transform FP arguments to signature enums")
    ap.add_argument("--json", required=True, help="PFP JSON (after 5_add_func_signatures.py)")
    ap.add_argument("-o", "--output", required=True, help="Output .cocci path")
    add_selection_args(ap, with_enum=True)
    ap.add_argument("--max-pairs", type=int, default=500000,
                    help="Safety limit for number of (fn, assigned_fn) pairs")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    sel = select_pfp(load_json_list(args.json), args)
    sel.report("PFP parameters")
    entries = sorted(sel.entries, key=lambda e: (e["fn"], e["seq"], e["fp"]))

    total_pairs = sum(len(e["funcs"]) for e in entries)
    if total_pairs > args.max_pairs:
        print(f"[ERROR] too many pairs: {total_pairs} > {args.max_pairs}. "
              f"Use --max-pairs to override.", file=sys.stderr)
        sys.exit(1)

    out_path = ensure_cocci_suffix(args.output)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(generate_header(args.enum_scheme))
        for i, e in enumerate(entries):
            f.write(generate_rules_for_entry(i, e, args.enum_scheme))
        f.write(f"\n// Total parameters: {len(entries)}, (fn, assigned_fn) pairs: {total_pairs}\n")

    n_fns = len({e["fn"] for e in entries})
    print(f"\n[SUCCESS] Generated: {out_path}")
    print(f"[INFO] Functions: {n_fns}, parameters: {len(entries)}, pairs: {total_pairs}")
    print(f"[INFO] enum scheme: {args.enum_scheme}")
    if args.verbose:
        for e in entries[:5]:
            print(f"[INFO]   {e['fn']}: {e['fp']}@{e['seq']} -> {', '.join(e['funcs'][:3])}")
    print(f"\n[USAGE]\n  spatch --sp-file {out_path} --dir <SRC> --in-place")


if __name__ == "__main__":
    main()
