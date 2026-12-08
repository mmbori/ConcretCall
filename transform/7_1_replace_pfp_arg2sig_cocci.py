#!/usr/bin/env python3
# utf-8

"""
Generate a Coccinelle .cocci file that transforms function pointer parameters
to signature integer parameters.

Transformation Example:
    Before:
        void setup(THREAD *t, void(*cb)(int, short, void *));
    
    After:
        void setup(THREAD *t, int cb_signature);

Input:
  --json  pfp_resolved.json   (containing fn_name, fp_name, fp_sequence)
Output:
  -o replace_pfp_arg2sig.cocci

Usage:
  python3 7_1_replace_pfp_arg2sig_cocci.py --json pfp_with_signature.json -o pfp_arg2sig.cocci
  spatch --sp-file pfp_arg2sig.cocci --dir <SRC> --in-place

Selection (shared with 7_2 / 7_3 / 5_1 via fp_common.py; pass the same options):
  --skip-fp-list, --remove-list, --no-skip-multi-sig, --skip-unknown
  Only parameters whose uses 7_3 will rewrite are retyped.

JSON Format:
  [
    {
      "fn_name": "ngx_http_read_client_request_body",
      "fp_name": "post_handler",
      "fp_sequence": 2,
      "assigned_fn": [...],
      "func_signature": {...}
    },
    ...
  ]
"""

import argparse
import sys
from collections import defaultdict
from typing import Dict, List, Tuple

from fp_common import (add_selection_args, ensure_cocci_suffix, load_json_list,
                       select_pfp)


def load_fp_param_data(json_path: str, args) -> Dict[str, List[Tuple[str, int]]]:
    """
    fn_name -> [(fp_name, fp_sequence), ...] for the PFPs selected by
    fp_common.select_pfp (the same selection 7_2 / 7_3 use).
    """
    sel = select_pfp(load_json_list(json_path), args)
    sel.report("PFP parameters")
    fn_to_fps = defaultdict(list)
    for e in sel.entries:
        fn_to_fps[e["fn"]].append((e["fp"], e["seq"]))
    for fn_name in fn_to_fps:
        fn_to_fps[fn_name].sort(key=lambda x: x[1])
    return dict(fn_to_fps)


def generate_header() -> str:
    """Generate the header for the Coccinelle file."""
    return r"""//
// Generated Coccinelle rules: Transform function pointer parameters to signature integers
//
// This script transforms function pointer parameters in function declarations
// and definitions into integer signature parameters for CFI compliance.
//
// Transformation:
//   void func(type1 arg1, void(*fp)(args), type2 arg2)
//   ->
//   void func(type1 arg1, int fp_signature, type2 arg2)
//
// Usage:
//   spatch --sp-file <this>.cocci --dir <SRC> --in-place
//

@initialize:python@
@@
processed_count = 0

def log_transform(fn_name, fp_name):
    global processed_count
    processed_count += 1
    print("[TRANSFORM] %s: %s -> %s_signature" % (fn_name, fp_name, fp_name))

"""


def generate_rules_for_function(fn_name: str, fp_params: List[Tuple[str, int]]) -> str:
    """
    Generate Coccinelle rules for a function with FP parameters.
    
    Since Coccinelle cannot directly match function pointer syntax like void(*fp)(args),
    we need to use a workaround with identifier matching.
    
    Args:
        fn_name: Function name
        fp_params: List of (fp_name, fp_sequence) tuples
    
    Returns:
        Coccinelle rule string
    """
    rules = []
    rules.append(f"""
// ============================================================
// Rules for function: {fn_name}
// FP parameters: {', '.join(f'{fp}(seq={seq})' for fp, seq in fp_params)}
// ============================================================
""")

    for fp_name, fp_seq in fp_params:
        # Generate rules for different function pointer patterns
        # Pattern 1: void (*fp)(args) - with space
        # Pattern 2: void(*fp)(args) - without space
        # Pattern 3: type *(*fp)(args) - returning pointer
        
        # Coccinelle can match function pointer parameters using type metavariables
        # We need to match the parameter and replace it
        # IMPORTANT: Declare fp_name as identifier to avoid metavariable warning
        
        rules.append(f"""
// {fn_name}: Replace FP parameter '{fp_name}' (sequence {fp_seq})

// Rule: Match function definition/declaration with FP parameter
// Pattern: any_type (*{fp_name})(any_params)
@r_{fn_name}_{fp_name}_def@
identifier func = {fn_name};
identifier fp = {fp_name};
type T;
parameter list[n] P1;
parameter list[m] P2;
type FPR;
parameter list FPP;
@@
  T func(P1,
- FPR (*fp)(FPP)
+ int {fp_name}_signature
  ,P2)
  {{ ... }}

@r_{fn_name}_{fp_name}_decl@
identifier func = {fn_name};
identifier fp = {fp_name};
type T;
parameter list[n] P1;
parameter list[m] P2;
type FPR;
parameter list FPP;
@@
  T func(P1,
- FPR (*fp)(FPP)
+ int {fp_name}_signature
  ,P2);

// Handle case where FP param is first parameter
@r_{fn_name}_{fp_name}_first_def@
identifier func = {fn_name};
identifier fp = {fp_name};
type T;
parameter list[m] P2;
type FPR;
parameter list FPP;
@@
  T func(
- FPR (*fp)(FPP)
+ int {fp_name}_signature
  ,P2)
  {{ ... }}

@r_{fn_name}_{fp_name}_first_decl@
identifier func = {fn_name};
identifier fp = {fp_name};
type T;
parameter list[m] P2;
type FPR;
parameter list FPP;
@@
  T func(
- FPR (*fp)(FPP)
+ int {fp_name}_signature
  ,P2);

// Handle case where FP param is last parameter
@r_{fn_name}_{fp_name}_last_def@
identifier func = {fn_name};
identifier fp = {fp_name};
type T;
parameter list[n] P1;
type FPR;
parameter list FPP;
@@
  T func(P1,
- FPR (*fp)(FPP)
+ int {fp_name}_signature
  )
  {{ ... }}

@r_{fn_name}_{fp_name}_last_decl@
identifier func = {fn_name};
identifier fp = {fp_name};
type T;
parameter list[n] P1;
type FPR;
parameter list FPP;
@@
  T func(P1,
- FPR (*fp)(FPP)
+ int {fp_name}_signature
  );

// Handle case where FP param is only parameter
@r_{fn_name}_{fp_name}_only_def@
identifier func = {fn_name};
identifier fp = {fp_name};
type T;
type FPR;
parameter list FPP;
@@
  T func(
- FPR (*fp)(FPP)
+ int {fp_name}_signature
  )
  {{ ... }}

@r_{fn_name}_{fp_name}_only_decl@
identifier func = {fn_name};
identifier fp = {fp_name};
type T;
type FPR;
parameter list FPP;
@@
  T func(
- FPR (*fp)(FPP)
+ int {fp_name}_signature
  );

// Handle pointer return type: type *(*fp)(args)
@r_{fn_name}_{fp_name}_ptr_ret_def@
identifier func = {fn_name};
identifier fp = {fp_name};
type T;
parameter list[n] P1;
parameter list[m] P2;
type FPR;
parameter list FPP;
@@
  T func(P1,
- FPR *(*fp)(FPP)
+ int {fp_name}_signature
  ,P2)
  {{ ... }}

@r_{fn_name}_{fp_name}_ptr_ret_decl@
identifier func = {fn_name};
identifier fp = {fp_name};
type T;
parameter list[n] P1;
parameter list[m] P2;
type FPR;
parameter list FPP;
@@
  T func(P1,
- FPR *(*fp)(FPP)
+ int {fp_name}_signature
  ,P2);
""")

    return "".join(rules)


def generate_footer(fn_count: int, fp_count: int) -> str:
    """Generate footer with summary."""
    return f"""
// ============================================================
// Summary
// ============================================================
// Total functions processed: {fn_count}
// Total FP parameters to transform: {fp_count}

@finalize:python@
@@
print("\\n>>> PROCESSING COMPLETE")
print(">>> Total transformations: %d" % processed_count)
"""


def main():
    ap = argparse.ArgumentParser(
        description="Generate Coccinelle rules to transform FP parameters to signature integers"
    )
    ap.add_argument("--json", required=True, help="Path to JSON file with FP parameter data")
    ap.add_argument("-o", "--output", required=True, help="Output .cocci path")
    add_selection_args(ap, with_enum=False)
    ap.add_argument("--max-functions", type=int, default=5000,
                    help="Safety limit for number of functions")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    fn_to_fps = load_fp_param_data(args.json, args)

    if not fn_to_fps:
        print("[ERROR] No valid function pointer parameter data found", file=sys.stderr)
        sys.exit(1)

    if len(fn_to_fps) > args.max_functions:
        print(f"[ERROR] too many functions: {len(fn_to_fps)} > {args.max_functions}. "
              f"Use --max-functions to override.", file=sys.stderr)
        sys.exit(1)

    total_fps = sum(len(fps) for fps in fn_to_fps.values())

    print(f"[INFO] Functions with FP parameters: {len(fn_to_fps)}")
    print(f"[INFO] Total FP parameters: {total_fps}")

    out_path = ensure_cocci_suffix(args.output)

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(generate_header())

        for i, (fn_name, fp_params) in enumerate(sorted(fn_to_fps.items())):
            if args.verbose and (i + 1) % 50 == 0:
                print(f"[INFO] Generating rules: {i + 1}/{len(fn_to_fps)}")
            f.write(generate_rules_for_function(fn_name, fp_params))

        f.write(generate_footer(len(fn_to_fps), total_fps))

    print(f"\n[SUCCESS] Generated: {out_path}")
    print(f"[INFO] Functions: {len(fn_to_fps)}")
    print(f"[INFO] FP parameters: {total_fps}")

    # Show sample
    sample_fns = list(fn_to_fps.keys())[:3]
    if sample_fns:
        print(f"[INFO] Sample functions:")
        for fn in sample_fns:
            fps = fn_to_fps[fn]
            print(f"[INFO]   {fn}: {', '.join(fp for fp, _ in fps)}")

    print(f"\n[USAGE]")
    print(f"  spatch --sp-file {out_path} --dir <SRC> --in-place --include-headers")
    print(f"\n[TRANSFORMATION]")
    print(f"  void func(..., type (*fp_name)(args), ...)  ->  void func(..., int fp_name_signature, ...)")


if __name__ == "__main__":
    main()