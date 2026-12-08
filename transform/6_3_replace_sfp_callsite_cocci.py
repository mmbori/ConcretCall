#!/usr/bin/env python3
# utf-8
"""
Generate a Coccinelle .cocci file that transforms function pointer callsites
to switch-case based direct function calls.

Patterns:
    1. RETURN:     return E->fp(args);
    2. ASSIGN:     lhs = E->fp(args);
    3. STANDALONE: E->fp(args);
    (and the same with E.fp)

Transformation Example:
    Before:
        return pDb->xCallback(arg1, arg2);
    After:
        switch (pDb->xCallback_signature) {
        case sqlite3_xCallback_myFunc:    return myFunc(arg1, arg2);
        case sqlite3_xCallback_otherFunc: return otherFunc(arg1, arg2);
        default: invalidFunctionWasCalled();
        }

Function pointers are keyed by (struct_name, fp_name); case labels use the
same enum names as 6_2 (--enum-scheme). Field names shared by several
structs are matched with a typed metavariable (--typed).

NOTE: if/while conditions, ternaries and calls used as arguments are NOT
handled by these rules.

Usage:
  python3 6_3_replace_sfp_callsite_cocci.py --json sfp_with_signature.json -o sfp_callsite.cocci
  spatch --sp-file sfp_callsite.cocci --dir <SRC> --in-place --include-headers
"""

import argparse
import sys
from typing import List

from fp_common import (add_selection_args, enum_name, ensure_cocci_suffix,
                       load_json_list, null_case_values, select_sfp,
                       signature_field, typed_expression_decl)


def generate_header(scheme: str) -> str:
    return f"""//
// Generated Coccinelle rules: Transform SFP callsites to switch-case
//
// Supported:  return E->fp(args);  lhs = E->fp(args);  E->fp(args);  (and E.fp)
// Not supported: if/while conditions, ternaries, calls used as arguments.
// Enum scheme: {scheme}
//
// Usage:
//   spatch --sp-file <this>.cocci --dir <SRC> --in-place --include-headers
//
"""


def call_code(func: str, call_type: str) -> str:
    """Code executed for one target (without case label / break)."""
    if func in ("0", "NULL"):
        null = "0" if func == "0" else "NULL"
        return {"return": f"return {null};", "assign": f"LHS = {null};", "standalone": ";"}[call_type]
    return {"return": f"return {func}(ARGS);",
            "assign": f"LHS = {func}(ARGS);",
            "standalone": f"{func}(ARGS);"}[call_type]


def switch_body(scope: str, fp: str, funcs: List[str], call_type: str, scheme: str) -> str:
    cases = []
    for func in null_case_values(funcs):
        label = enum_name(scheme, scope, fp, func)
        code = call_code(func, call_type)
        if call_type == "return":
            cases.append(f"case {label}: {code}")
        else:
            cases.append(f"case {label}: {code} break;")
    default = " default: invalidFunctionWasCalled();"
    if call_type != "return":
        default += " break;"
    return " ".join(cases) + default


def expr_decl(names, typed: bool, arrow: bool) -> str:
    return typed_expression_decl(names, pointer=arrow) if typed else "expression E;"


def generate_rules(rid: str, e: dict, scheme: str, typed: bool) -> str:
    scope, fp, names, funcs = e["struct"], e["fp"], e["names"], e["funcs"]
    sig = signature_field(fp)
    single = len(funcs) == 1
    out = [f"""
// ============================================================
// {scope}::{fp}  ({'SINGLE: ' + funcs[0] if single else f'MULTIPLE: {len(funcs)}'})
// Assigned functions: {', '.join(funcs)}
// ============================================================
"""]
    shapes = [
        ("return",     "- return E{op}{fp}(ARGS);"),
        ("assign",     "- LHS = E{op}{fp}(ARGS);"),
        ("standalone", "- E{op}{fp}(ARGS);"),
    ]
    for op_tag, op, arrow in (("arrow", "->", True), ("dot", ".", False)):
        for call_type, minus in shapes:
            if single:
                plus = "+ " + call_code(funcs[0], call_type)
            else:
                plus = f"+ switch (E{op}{sig}) {{ {switch_body(scope, fp, funcs, call_type, scheme)} }}"
            lhs = "expression LHS;\n" if call_type == "assign" else ""
            out.append(f"""
@{rid}_{call_type}_{op_tag}@
{expr_decl(names, typed, arrow)}
{lhs}expression list ARGS;
@@
{minus.format(op=op, fp=fp)}
{plus}
""")
    return "".join(out)


def main():
    ap = argparse.ArgumentParser(
        description="Generate Coccinelle rules to transform SFP callsites to switch-case")
    ap.add_argument("--json", required=True, help="SFP JSON (after 5_add_func_signatures.py)")
    ap.add_argument("-o", "--output", required=True, help="Output .cocci path")
    add_selection_args(ap, with_enum=True, with_typed=True)
    ap.add_argument("--max-fps", type=int, default=5000, help="Safety limit for number of FPs")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    sel = select_sfp(load_json_list(args.json), args)
    sel.report("SFP members")
    entries = sorted(sel.entries, key=lambda e: (e["struct"], e["fp"]))
    if len(entries) > args.max_fps:
        print(f"[ERROR] too many fps: {len(entries)} > {args.max_fps}. Use --max-fps to override.",
              file=sys.stderr)
        sys.exit(1)

    single = sum(1 for e in entries if len(e["funcs"]) == 1)
    out_path = ensure_cocci_suffix(args.output)
    n_typed = 0
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(generate_header(args.enum_scheme))
        for i, e in enumerate(entries):
            typed = args.typed == "always" or (args.typed == "auto" and e["fp"] in sel.ambiguous_fps)
            n_typed += typed
            f.write(generate_rules(f"r{i}_{e['fp']}", e, args.enum_scheme, typed))
        f.write(f"\n// Total function pointers: {len(entries)} "
                f"(single: {single}, switch: {len(entries) - single}, typed: {n_typed})\n")

    print(f"\n[SUCCESS] Generated: {out_path}")
    print(f"[INFO] Function pointers: {len(entries)}  (single: {single}, "
          f"switch: {len(entries) - single}, typed matching: {n_typed})")
    print(f"[INFO] enum scheme: {args.enum_scheme}")
    print(f"\n[USAGE]\n  spatch --sp-file {out_path} --dir <SRC> --in-place --include-headers")


if __name__ == "__main__":
    main()
