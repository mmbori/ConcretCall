#!/usr/bin/env python3
# utf-8
"""
fp_common.py - shared helpers for the Step 5/6/7 generators.

Every generator that touches the same function pointers must agree on
  (1) WHICH function pointers are transformed, and
  (2) HOW the enum value of a (function pointer, function) pair is named.
Both are defined here once:

  select_sfp() / select_pfp()  : the selection (skip list, remove list,
                                 multi-signature and 'unknown' handling)
  enum_name()                  : the enum naming scheme

Pass the SAME selection options (--remove-list, --skip-fp-list,
--no-skip-multi-sig, --skip-unknown, --enum-scheme) to 5_1, 6_1..6_3 and
7_1..7_3; otherwise a member may be retyped without its call sites being
rewritten (compile error), or an enum value may be used but not defined.
"""

import json
import os
import re
import sys
from collections import OrderedDict
from typing import Dict, Iterable, List, Optional, Set, Tuple

VALID_IDENT = re.compile(r"^[A-Za-z_]\w*$")
NULL_VALUES = ("0", "NULL")
UNKNOWN_KEY = "unknown"

# ---------------------------------------------------------------------------
# enum naming
# ---------------------------------------------------------------------------
ENUM_SCHEMES = ("scoped", "legacy", "global")
DEFAULT_ENUM_SCHEME = "scoped"

ENUM_SCHEME_HELP = (
    "enum naming: 'scoped' = <scope>_<fp>_<func> where scope is the struct "
    "(SFP) or the function (PFP) [default]; 'legacy' = <fp>_<func> (old "
    "names; same-named FPs collide); 'global' = FID_<func> (one id per "
    "function, so values stay valid when passed between FPs)"
)


def enum_name(scheme: str, scope: str, fp: str, func: str) -> str:
    """Enum constant for assigning `func` to function pointer `fp`."""
    if scheme == "legacy":
        return f"{fp}_{func}"
    if scheme == "global":
        return f"FID_{func}"
    return f"{scope}_{fp}_{func}"


def signature_field(fp: str) -> str:
    """Name of the integer member/parameter that replaces `fp`."""
    return f"{fp}_signature"


# ---------------------------------------------------------------------------
# CLI helpers
# ---------------------------------------------------------------------------
def add_selection_args(ap, with_enum: bool = True, with_typed: bool = False) -> None:
    ap.add_argument("--remove-list", default="remove_fn_list.txt",
                    help="functions to exclude, one per line (default: remove_fn_list.txt if present)")
    ap.add_argument("--skip-fp-list", default=None,
                    help="function pointers to leave untouched, one per line: "
                         "'sfp:<struct>::<fp>' or 'pfp:<fn>::<fp>' "
                         "(e.g. skip_fp_list.txt from 3_1_merge_analyzer_targets.py)")
    ap.add_argument("--no-skip-multi-sig", action="store_true",
                    help="also transform FPs whose targets have several signatures")
    ap.add_argument("--skip-unknown", action="store_true",
                    help="skip FPs with targets of unknown signature")
    if with_enum:
        ap.add_argument("--enum-scheme", choices=ENUM_SCHEMES, default=DEFAULT_ENUM_SCHEME,
                        help=ENUM_SCHEME_HELP)
    if with_typed:
        ap.add_argument("--typed", choices=("auto", "always", "never"), default="auto",
                        help="match E in E->fp / E.fp with a typed metavariable "
                             "(struct type). auto = only for field names shared by "
                             "several structs [default]")


# ---------------------------------------------------------------------------
# input files
# ---------------------------------------------------------------------------
def load_json_list(path: str) -> List[dict]:
    if not os.path.exists(path):
        print(f"[ERROR] JSON not found: {path}", file=sys.stderr)
        sys.exit(1)
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        print(f"[ERROR] {path}: expected a JSON list", file=sys.stderr)
        sys.exit(1)
    return data


def read_remove_list(file_path: Optional[str]) -> Set[str]:
    """Functions to exclude (one per line, '#' or '//' comments)."""
    removed: Set[str] = set()
    if not file_path or not os.path.exists(file_path):
        return removed
    with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#") or s.startswith("//"):
                continue
            s = re.sub(r"[^\w]", "", s)
            if s:
                removed.add(s)
    return removed


def read_skip_fp_list(file_path: Optional[str]) -> Tuple[Set[Tuple[str, str]], Set[Tuple[str, str]]]:
    """
    Returns (sfp_keys, pfp_keys):
      sfp_keys : {(struct_name, fp_name)}   from lines 'sfp:<struct>::<fp>'
      pfp_keys : {(fn_name, fp_name)}       from lines 'pfp:<fn>::<fp>'
    """
    sfp: Set[Tuple[str, str]] = set()
    pfp: Set[Tuple[str, str]] = set()
    if not file_path:
        return sfp, pfp
    if not os.path.exists(file_path):
        print(f"[ERROR] skip list not found: {file_path}", file=sys.stderr)
        sys.exit(1)
    with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
        for n, line in enumerate(f, 1):
            s = line.split("#", 1)[0].strip()
            if not s:
                continue
            m = re.match(r"^(sfp|pfp)\s*:\s*([A-Za-z_]\w*)\s*::\s*([A-Za-z_]\w*)$", s)
            if not m:
                print(f"[WARN] {file_path}:{n}: ignored malformed line: {s}", file=sys.stderr)
                continue
            (sfp if m.group(1) == "sfp" else pfp).add((m.group(2), m.group(3)))
    return sfp, pfp


# ---------------------------------------------------------------------------
# signatures
# ---------------------------------------------------------------------------
def real_signatures(item: dict) -> List[str]:
    """func_signature keys except 'unknown' (unknown is not a signature)."""
    fs = item.get("func_signature", {})
    if not isinstance(fs, dict):
        return []
    return [k for k in fs.keys() if k != UNKNOWN_KEY]


def has_multiple_signatures(item: dict) -> bool:
    return len(real_signatures(item)) > 1


def has_unknown(item: dict) -> bool:
    fs = item.get("func_signature", {})
    if isinstance(fs, dict) and fs.get(UNKNOWN_KEY):
        return True
    # legacy marker inside assigned_fn
    return any(fn and UNKNOWN_KEY in fn.lower() for fn in item.get("assigned_fn", []) or [])


# ---------------------------------------------------------------------------
# selection
# ---------------------------------------------------------------------------
class Selection:
    def __init__(self):
        self.entries: List[dict] = []
        self.skipped_list: Set[str] = set()
        self.skipped_multi_sig: Set[str] = set()
        self.skipped_unknown: Set[str] = set()
        self.skipped_empty: Set[str] = set()
        self.ambiguous_fps: Set[str] = set()   # SFP only

    def report(self, kind: str) -> None:
        print(f"[INFO] {kind} selected: {len(self.entries)}")
        for label, s in (("skip list", self.skipped_list),
                         ("multiple signatures", self.skipped_multi_sig),
                         ("unknown signature", self.skipped_unknown),
                         ("no functions left", self.skipped_empty)):
            if s:
                print(f"[INFO]   skipped ({label}): {len(s)}")
        if self.ambiguous_fps:
            print(f"[INFO]   field names shared by several structs: {len(self.ambiguous_fps)}")


def struct_names_of(item: dict) -> List[str]:
    names: List[str] = []
    for n in [item.get("struct_name")] + list(item.get("struct_aliases", []) or []):
        if n and VALID_IDENT.match(n) and n not in names:
            names.append(n)
    return names


def _clean_funcs(funcs: Iterable[str], removed: Set[str], keep_null: bool) -> List[str]:
    out = []
    for fn in funcs or []:
        if not fn or fn in removed:
            continue
        if fn in NULL_VALUES:
            if keep_null and fn not in out:
                out.append(fn)
            continue
        if VALID_IDENT.match(fn) and fn not in out:
            out.append(fn)
    return sorted(out)


def select_sfp(data: List[dict], args) -> Selection:
    """
    SFP entries: {"struct", "names", "fp", "funcs"} keyed by (struct_name, fp).
    funcs keep '0' / 'NULL' (assignments of null are rewritten too).
    """
    removed = read_remove_list(getattr(args, "remove_list", None))
    skip_sfp, _ = read_skip_fp_list(getattr(args, "skip_fp_list", None))
    skip_multi = not getattr(args, "no_skip_multi_sig", False)
    skip_unknown = getattr(args, "skip_unknown", False)

    sel = Selection()
    merged: "OrderedDict[Tuple[str, str], dict]" = OrderedDict()
    structs_per_fp: Dict[str, Set[str]] = {}

    for item in data:
        struct, fp = item.get("struct_name"), item.get("fp_name")
        if not struct or not fp or not VALID_IDENT.match(struct) or not VALID_IDENT.match(fp):
            continue
        structs_per_fp.setdefault(fp, set()).add(struct)
        key = f"{struct}::{fp}"
        if (struct, fp) in skip_sfp:
            sel.skipped_list.add(key)
            continue
        if skip_multi and has_multiple_signatures(item):
            sel.skipped_multi_sig.add(key)
            continue
        if skip_unknown and has_unknown(item):
            sel.skipped_unknown.add(key)
            continue
        e = merged.setdefault((struct, fp), {"struct": struct, "names": [], "fp": fp, "funcs": []})
        for n in struct_names_of(item):
            if n not in e["names"]:
                e["names"].append(n)
        e["funcs"] = sorted(set(e["funcs"]) | set(_clean_funcs(item.get("assigned_fn"), removed, True)))

    for (struct, fp), e in merged.items():
        if not e["funcs"]:
            sel.skipped_empty.add(f"{struct}::{fp}")
            continue
        sel.entries.append(e)

    # computed over ALL records, including skipped ones: an untyped rule for
    # a transformed struct must not touch a same-named field elsewhere
    sel.ambiguous_fps = {fp for fp, s in structs_per_fp.items() if len(s) > 1}
    return sel


def select_pfp(data: List[dict], args) -> Selection:
    """
    PFP entries: {"fn", "fp", "seq", "funcs"} keyed by (fn_name, fp_name).
    funcs exclude '0' / 'NULL' (null arguments have dedicated rules).
    """
    removed = read_remove_list(getattr(args, "remove_list", None))
    _, skip_pfp = read_skip_fp_list(getattr(args, "skip_fp_list", None))
    skip_multi = not getattr(args, "no_skip_multi_sig", False)
    skip_unknown = getattr(args, "skip_unknown", False)

    sel = Selection()
    merged: "OrderedDict[Tuple[str, str], dict]" = OrderedDict()

    for item in data:
        fn, fp = item.get("fn_name"), item.get("fp_name")
        if not fn or not fp or not VALID_IDENT.match(fn) or not VALID_IDENT.match(fp):
            continue
        key = f"{fn}::{fp}"
        if (fn, fp) in skip_pfp:
            sel.skipped_list.add(key)
            continue
        if skip_multi and has_multiple_signatures(item):
            sel.skipped_multi_sig.add(key)
            continue
        if skip_unknown and has_unknown(item):
            sel.skipped_unknown.add(key)
            continue
        seq = item.get("fp_sequence", 1) or 1
        e = merged.setdefault((fn, fp), {"fn": fn, "fp": fp, "seq": seq, "funcs": []})
        e["seq"] = min(e["seq"], seq)
        e["funcs"] = sorted(set(e["funcs"]) | set(_clean_funcs(item.get("assigned_fn"), removed, False)))

    for (fn, fp), e in merged.items():
        if not e["funcs"]:
            sel.skipped_empty.add(f"{fn}::{fp}")
            continue
        sel.entries.append(e)
    return sel


def null_case_values(funcs: List[str]) -> List[str]:
    """Drop '0' when 'NULL' is also present (both map to the same value)."""
    if "NULL" in funcs and "0" in funcs:
        return [f for f in funcs if f != "0"]
    return funcs


# ---------------------------------------------------------------------------
# Coccinelle helpers
# ---------------------------------------------------------------------------
def typed_expression_decl(names: List[str], pointer: bool, var: str = "E") -> str:
    """
    SmPL metavariable lines declaring `var` as an expression of any of the
    struct types `names` (each tried as a struct tag and as a typedef).
    """
    star = " *" if pointer else ""
    types: List[str] = []
    for n in names:
        types.append(f"struct {n}{star}")
        types.append(f"{n}{star}")
    lines = [f"typedef {n};" for n in names]
    lines.append("{" + ", ".join(types) + "} " + var + ";")
    return "\n".join(lines)


def ensure_cocci_suffix(path: str) -> str:
    return path if path.endswith(".cocci") else path + ".cocci"
