#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
3_1_merge_analyzer_targets.py

Merge the per-call-site target sets of the analyzer (icstat JSONL) into the
per-function-pointer records of 3_fp_map_extracter.py, so that Steps 4-7
can use them unchanged.

    analyzer  : one line per IR indirect call site   (site -> targets)
    extractor : one record per FP declaration        (SFP: struct::fp,
                                                       PFP: fn::fp@seq)

Each call site is mapped to the FP record it calls through:

  1. analyzer origin (preferred)
       origin.kind == "param" and origin.func == src_func
           -> PFP (fn_name = src_func, fp_sequence = origin.index)
       origin.kind == "field" with a field name
           -> SFP (fp_name = origin.field, struct in origin.struct_names)
  2. source text at loc / col (fallback; e.g. inlined calls, LLVM versions
     whose GEPs carry no struct type)
       ...->fp( / ....fp( / (*...->fp)(   -> SFP with that fp_name
       fp( / (*fp)(                        -> PFP (src_func, fp)

Several IR sites can map to one source site (inlining); their target sets
are unioned. A source call site that the optimiser removed has no analyzer
record; its FP keeps the extractor's set.

Target names are normalised: suffixes added by llvm-link / LTO
(".123", ".llvm.456") are removed.

Policies (--policy) for assigned_fn of a record that has mapped sites:
  union      extractor U analyzer U extern            (default, safest)
  analyzer   analyzer U extern                          (+ extractor's NULL/0)
  intersect  extractor ^ (analyzer U extern)            (+ extractor's NULL/0)
Records without mapped sites keep the extractor's set under every policy.

A record is NOT transformable (listed in skip_fp_list.txt) if one of its
live mapped sites has no target at all (analyzer categories such as
Library Producer, Runtime Origin, Upstream Cascade, Undetermined,
Field Collapse (unresolved)). Dead sites (unreachable from main) are ignored.

Input:
  --sites  <tag>.stage2_recovered.jsonl     (icstat output; JSONL only)
  --pfp    pfp_resolved.json                (3_fp_map_extracter.py)
  --sfp    sfp_resolved.json                (3_fp_map_extracter.py)

Output (in --out-dir):
  pfp_merged.json / sfp_merged.json   same schema as the input + fields:
        assigned_fn          merged set (used by Steps 4-7)
        extractor_targets    the extractor's set
        analyzer_targets     union of mapped sites' targets + extern targets
        analyzer_sites       [{site_id, loc, category, dead, n_targets, via}]
        transformable        false -> also listed in skip_fp_list.txt
        synthesized          true for SFP records created from the analyzer
  all_assigned_functions.txt          input for 4_extract_fn_declarations.py
  extern_functions.txt                library functions added by the analyzer;
                                      give their declarations to Step 5
  skip_fp_list.txt                    --skip-fp-list for Steps 5_1 / 6 / 7
  merge_report.json                   summary, unmapped / ambiguous sites,
                                      per-record differences

Usage:
  python3 3_1_merge_analyzer_targets.py \\
      --sites out/app.stage2_recovered.jsonl \\
      --pfp pfp_resolved.json --sfp sfp_resolved.json \\
      --out-dir merged/ [--policy union] [--path-map /build/src=/home/me/src]
"""

import argparse
import json
import os
import re
import sys
from collections import OrderedDict, defaultdict
from typing import Dict, List, Optional, Set, Tuple

VALID_IDENT = re.compile(r"^[A-Za-z_]\w*$")
NULL_VALUES = ("0", "NULL")
C_KEYWORDS = {
    "if", "for", "while", "switch", "return", "sizeof", "do", "case", "else",
    "_Alignof", "alignof", "typeof", "__typeof__", "__builtin_expect",
}


# =============================================================================
# names
# =============================================================================
_SUFFIX_LLVM = re.compile(r"\.llvm\.\d+$")
_SUFFIX_NUM = re.compile(r"\.\d+$")


def normalize_fn(name: str) -> str:
    """'foo.12' / 'foo.llvm.345' -> 'foo'"""
    n = _SUFFIX_LLVM.sub("", name or "")
    while _SUFFIX_NUM.search(n):
        n = _SUFFIX_NUM.sub("", n)
    return n


# =============================================================================
# input
# =============================================================================
def load_sites(path: str) -> List[dict]:
    sites = []
    with open(path, "r", encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as e:
                print(f"[ERROR] {path}:{n}: invalid JSON: {e}", file=sys.stderr)
                sys.exit(1)
            if "targets" not in rec or "loc" not in rec:
                print(f"[ERROR] {path}:{n}: not an icstat site record", file=sys.stderr)
                sys.exit(1)
            sites.append(rec)
    return sites


def load_records(path: Optional[str]) -> List[dict]:
    if not path:
        return []
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        print(f"[ERROR] {path}: expected a JSON list", file=sys.stderr)
        sys.exit(1)
    return data


def parse_path_maps(items: List[str]) -> List[Tuple[str, str]]:
    maps = []
    for it in items or []:
        if "=" not in it:
            print(f"[ERROR] --path-map expects OLD=NEW, got: {it}", file=sys.stderr)
            sys.exit(1)
        old, new = it.split("=", 1)
        maps.append((old, new))
    return maps


# =============================================================================
# source-text fallback
# =============================================================================
class SourceReader:
    RE_MEMBER = re.compile(r"(?:->|\.)\s*([A-Za-z_]\w*)\s*\)?\s*\(")
    RE_DEREF = re.compile(r"\(\s*\*\s*([A-Za-z_]\w*)\s*\)\s*\(")
    RE_BARE = re.compile(r"(?<![\w.>])([A-Za-z_]\w*)\s*\(")

    def __init__(self, path_maps: List[Tuple[str, str]], enabled: bool):
        self.path_maps = path_maps
        self.enabled = enabled
        self.cache: Dict[str, Optional[List[str]]] = {}

    def _resolve(self, path: str) -> str:
        for old, new in self.path_maps:
            if path.startswith(old):
                return new + path[len(old):]
        return path

    def line(self, loc: str) -> Optional[str]:
        if not self.enabled or ":" not in loc:
            return None
        path, _, ln = loc.rpartition(":")
        try:
            ln = int(ln)
        except ValueError:
            return None
        if ln <= 0:
            return None
        path = self._resolve(path)
        if path not in self.cache:
            try:
                with open(path, "r", encoding="utf-8", errors="ignore") as f:
                    self.cache[path] = f.read().split("\n")
            except OSError:
                self.cache[path] = None
        lines = self.cache[path]
        if not lines or ln > len(lines):
            return None
        return lines[ln - 1]

    def callees(self, loc: str, col: int) -> List[Tuple[str, str, int]]:
        """
        Call-like expressions on the source line, as (kind, name, distance)
        sorted by distance from the call's column. kind: 'member' | 'ident'.
        """
        text = self.line(loc)
        if text is None:
            return []
        found = []
        for m in self.RE_MEMBER.finditer(text):
            found.append(("member", m.group(1), m.start(), m.end()))
        for m in self.RE_DEREF.finditer(text):
            found.append(("ident", m.group(1), m.start(), m.end()))
        for m in self.RE_BARE.finditer(text):
            if m.group(1) not in C_KEYWORDS:
                found.append(("ident", m.group(1), m.start(1), m.end()))
        c = max(col - 1, 0)
        out = []
        for kind, name, s, e in found:
            dist = 0 if s <= c < e else min(abs(c - s), abs(c - e))
            out.append((kind, name, dist))
        out.sort(key=lambda t: t[2])
        return out


# =============================================================================
# merge
# =============================================================================
class Merger:
    UNMAPPED = "unmapped"

    def __init__(self, pfp: List[dict], sfp: List[dict], args):
        self.args = args
        self.pfp = pfp
        self.sfp = sfp
        self.src = SourceReader(parse_path_maps(args.path_map), not args.no_text_fallback)

        # PFP indices
        self.pfp_by_fn_seq: Dict[Tuple[str, int], List[int]] = defaultdict(list)
        self.pfp_by_fn_name: Dict[Tuple[str, str], List[int]] = defaultdict(list)
        for i, r in enumerate(pfp):
            fn, fp = r.get("fn_name"), r.get("fp_name")
            if not fn or not fp:
                continue
            self.pfp_by_fn_seq[(fn, int(r.get("fp_sequence", 0) or 0))].append(i)
            self.pfp_by_fn_name[(fn, fp)].append(i)

        # SFP indices
        self.sfp_by_fp: Dict[str, List[int]] = defaultdict(list)
        self.sfp_names: List[Set[str]] = []
        for i, r in enumerate(sfp):
            names = {r.get("struct_name")} | set(r.get("struct_aliases", []) or [])
            self.sfp_names.append({n for n in names if n})
            if r.get("fp_name"):
                self.sfp_by_fp[r["fp_name"]].append(i)

        # per-record accumulators: kind -> idx -> data
        self.acc = {"pfp": defaultdict(lambda: {"targets": set(), "extern": set(), "sites": []}),
                    "sfp": defaultdict(lambda: {"targets": set(), "extern": set(), "sites": []})}

        self.report = {
            "summary": defaultdict(int),
            "unmapped_sites": [],
            "ambiguous_sites": [],
            "renamed_functions": {},
            "record_diffs": [],
            "untransformable": [],
            "synthesized_records": [],
        }
        self.extern_functions: Set[str] = set()

    # ---------------------------------------------------------------- mapping
    def _sfp_candidates(self, field: str, struct_names: List[str]) -> List[int]:
        cands = self.sfp_by_fp.get(field, [])
        if struct_names:
            names = set(struct_names)
            cands = [i for i in cands if self.sfp_names[i] & names]
        return list(cands)

    def _can_synthesize(self, struct_names: List[str]) -> bool:
        # 'anon' is clang's IR name for an unnamed record without debug info
        names = [n for n in struct_names if VALID_IDENT.match(n) and n != "anon"]
        return bool(names) and not self.args.no_synthesize

    def _synthesize_sfp(self, field: str, struct_names: List[str]) -> int:
        struct_names = [n for n in struct_names if VALID_IDENT.match(n) and n != "anon"]
        """New SFP record for a struct the extractor did not report."""
        for i in self.sfp_by_fp.get(field, []):          # created earlier
            if self.sfp[i].get("synthesized") and self.sfp_names[i] & set(struct_names):
                return i
        rec = OrderedDict([
            ("fp_name", field),
            ("struct_name", struct_names[0]),
            ("struct_aliases", list(struct_names)),
            ("fp_index", None),
            ("assigned_fn", []),
            ("synthesized", True),
        ])
        self.sfp.append(rec)
        i = len(self.sfp) - 1
        self.sfp_names.append(set(struct_names))
        self.sfp_by_fp[field].append(i)
        self.report["synthesized_records"].append(f"{struct_names[0]}::{field}")
        return i

    def map_site(self, s: dict) -> Tuple[str, List[int], str]:
        """-> (kind 'pfp'|'sfp'|UNMAPPED, record indices, via)"""
        o = s.get("origin") or {}
        src_func = normalize_fn(s.get("src_func") or s.get("func") or "")
        kind = o.get("kind")
        struct_names = [n for n in (o.get("struct_names") or []) if n]

        # 1) analyzer origin
        if kind == "param" and normalize_fn(o.get("func", "")) == src_func:
            cands = self.pfp_by_fn_seq.get((src_func, int(o.get("index", 0) or 0)), [])
            if not cands and o.get("name"):
                cands = self.pfp_by_fn_name.get((src_func, o["name"]), [])
            if cands:
                return "pfp", list(cands), "origin"
        if kind == "field" and o.get("field"):
            cands = self._sfp_candidates(o["field"], struct_names)
            if cands:
                return "sfp", cands, "origin"
            if self._can_synthesize(struct_names):
                return "sfp", [self._synthesize_sfp(o["field"], struct_names)], "origin+synthesized"

        # 2) source text
        for ckind, name, _ in self.src.callees(s.get("loc", ""), int(s.get("col", 0) or 0)):
            if ckind == "member":
                cands = self._sfp_candidates(name, struct_names)
                if cands:
                    return "sfp", cands, "text"
                if kind == "field" and self._can_synthesize(struct_names):
                    return "sfp", [self._synthesize_sfp(name, struct_names)], "text+synthesized"
            else:
                cands = self.pfp_by_fn_name.get((src_func, name), [])
                if cands:
                    return "pfp", list(cands), "text"
        return self.UNMAPPED, [], ""

    # ------------------------------------------------------------------ sites
    def presynthesize(self, sites: List[dict]) -> None:
        """
        Create the SFP records for (struct, field) pairs that the analyzer
        identified but the extractor did not, BEFORE mapping any site, so
        that text-fallback sites see every candidate regardless of order.
        """
        for s in sites:
            o = s.get("origin") or {}
            if s.get("kind") == "vcall" or o.get("kind") != "field" or not o.get("field"):
                continue
            names = [n for n in (o.get("struct_names") or []) if n]
            if names and not self._sfp_candidates(o["field"], names) and self._can_synthesize(names):
                self._synthesize_sfp(o["field"], names)

    def add_sites(self, sites: List[dict]) -> None:
        S = self.report["summary"]
        self.presynthesize(sites)
        for s in sites:
            S["sites_total"] += 1
            if s.get("kind") == "vcall":
                S["sites_vcall_ignored"] += 1
                continue
            targets = set()
            for t in s.get("targets", []):
                n = normalize_fn(t)
                if n != t:
                    self.report["renamed_functions"][t] = n
                targets.add(n)
            extern = {normalize_fn(t) for t in s.get("extern_targets", [])}

            kind, idxs, via = self.map_site(s)
            if kind == self.UNMAPPED:
                S["sites_unmapped"] += 1
                self.report["unmapped_sites"].append({
                    "site_id": s.get("site_id"), "loc": s.get("loc"), "col": s.get("col"),
                    "src_func": s.get("src_func"), "origin": s.get("origin"),
                    "category": s.get("category", ""), "targets": sorted(targets),
                })
                continue
            S[f"sites_mapped_{kind}"] += 1
            S[f"sites_via_{via}"] += 1
            if len(idxs) > 1:
                # adding to every candidate keeps each switch a superset
                S["sites_ambiguous"] += 1
                recs = self.pfp if kind == "pfp" else self.sfp
                self.report["ambiguous_sites"].append({
                    "site_id": s.get("site_id"), "loc": s.get("loc"),
                    "candidates": [self._key(kind, recs[i]) for i in idxs],
                })
            info = {
                "site_id": s.get("site_id"), "loc": s.get("loc"),
                "category": s.get("category", ""), "dead": bool(s.get("dead", False)),
                "n_targets": len(targets) + len(extern), "via": via,
            }
            for i in idxs:
                a = self.acc[kind][i]
                a["targets"] |= targets
                a["extern"] |= extern
                a["sites"].append(info)

    # ---------------------------------------------------------------- records
    @staticmethod
    def _key(kind: str, r: dict) -> str:
        if kind == "pfp":
            return f"{r.get('fn_name')}::{r.get('fp_name')}"
        return f"{r.get('struct_name')}::{r.get('fp_name')}"

    def _merge_one(self, kind: str, i: int, r: dict) -> dict:
        policy = self.args.policy
        extractor = [f for f in (r.get("assigned_fn") or []) if f]
        ext_set = set(extractor)
        nulls = {f for f in extractor if f in NULL_VALUES}
        out = OrderedDict(r)
        out["extractor_targets"] = sorted(ext_set)

        a = self.acc[kind].get(i)
        if not a or not a["sites"]:
            out["analyzer_targets"] = []
            out["analyzer_sites"] = []
            out["assigned_fn"] = sorted(ext_set)
            out["transformable"] = True
            self.report["summary"][f"{kind}_records_without_sites"] += 1
            return out

        analyzer = a["targets"] | a["extern"]
        self.extern_functions |= (a["extern"] - ext_set)
        if policy == "union":
            merged = ext_set | analyzer
        elif policy == "analyzer":
            merged = analyzer | nulls
        else:
            merged = (ext_set & analyzer) | nulls

        unresolved = [x for x in a["sites"] if x["n_targets"] == 0 and not x["dead"]]
        transformable = not unresolved

        out["assigned_fn"] = sorted(merged)
        out["analyzer_targets"] = sorted(analyzer)
        out["analyzer_sites"] = a["sites"]
        out["transformable"] = transformable

        key = self._key(kind, r)
        only_ext = sorted(ext_set - analyzer - set(NULL_VALUES))
        only_ana = sorted(analyzer - ext_set)
        if only_ext or only_ana:
            self.report["record_diffs"].append({
                "kind": kind, "key": key,
                "only_extractor": only_ext, "only_analyzer": only_ana,
                "final": sorted(merged),
            })
        if not transformable:
            self.report["untransformable"].append({
                "kind": kind, "key": key,
                "sites": [{"site_id": x["site_id"], "loc": x["loc"], "category": x["category"]}
                          for x in unresolved],
            })
        self.report["summary"][f"{kind}_records_with_sites"] += 1
        if set(out["assigned_fn"]) != ext_set:
            self.report["summary"][f"{kind}_records_changed"] += 1
        return out

    def merged_records(self, kind: str) -> List[dict]:
        recs = self.pfp if kind == "pfp" else self.sfp
        return [self._merge_one(kind, i, r) for i, r in enumerate(recs)]


# =============================================================================
# output
# =============================================================================
def write_json(path: str, data) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


def write_lines(path: str, lines) -> None:
    with open(path, "w", encoding="utf-8") as f:
        for l in lines:
            f.write(l + "\n")


def main():
    ap = argparse.ArgumentParser(
        description="Merge icstat per-site targets (JSONL) into the SFP/PFP records of 3_fp_map_extracter.py",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sites", required=True,
                    help="icstat JSONL; use <tag>.stage2_recovered.jsonl")
    ap.add_argument("--pfp", help="pfp_resolved.json from 3_fp_map_extracter.py")
    ap.add_argument("--sfp", help="sfp_resolved.json from 3_fp_map_extracter.py")
    ap.add_argument("--out-dir", required=True, help="output directory")
    ap.add_argument("--policy", choices=("union", "analyzer", "intersect"), default="union",
                    help="how to combine extractor and analyzer targets (default: union)")
    ap.add_argument("--path-map", action="append", default=[], metavar="OLD=NEW",
                    help="rewrite source path prefixes in 'loc' for the text fallback (repeatable)")
    ap.add_argument("--no-text-fallback", action="store_true",
                    help="map sites only through the analyzer's origin field")
    ap.add_argument("--no-synthesize", action="store_true",
                    help="do not create SFP records for structs the extractor missed")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    if not args.pfp and not args.sfp:
        print("[ERROR] give --pfp and/or --sfp", file=sys.stderr)
        sys.exit(1)
    if args.sites.endswith(".csv"):
        print("[ERROR] only icstat JSONL is supported", file=sys.stderr)
        sys.exit(1)
    os.makedirs(args.out_dir, exist_ok=True)

    sites = load_sites(args.sites)
    if sites and "origin" not in sites[0]:
        print("[WARN] sites carry no 'origin' field (older icstat); "
              "mapping relies on the source-text fallback", file=sys.stderr)
    pfp, sfp = load_records(args.pfp), load_records(args.sfp)
    print(f"[1/3] loaded: {len(sites)} sites, {len(pfp)} PFP records, {len(sfp)} SFP records")

    m = Merger(pfp, sfp, args)
    m.add_sites(sites)
    S = m.report["summary"]
    print(f"[2/3] mapped sites: PFP {S['sites_mapped_pfp']}, SFP {S['sites_mapped_sfp']}, "
          f"unmapped {S['sites_unmapped']}, ambiguous {S['sites_ambiguous']}")

    pfp_out = m.merged_records("pfp") if args.pfp else []
    sfp_out = m.merged_records("sfp") if args.sfp else []

    # ---- files ----
    if args.pfp:
        write_json(os.path.join(args.out_dir, "pfp_merged.json"), pfp_out)
    if args.sfp:
        write_json(os.path.join(args.out_dir, "sfp_merged.json"), sfp_out)

    fp_names = {r.get("fp_name") for r in pfp_out + sfp_out if r.get("fp_name")}
    all_fns = set()
    for r in pfp_out + sfp_out:
        for f in r.get("assigned_fn", []):
            if f and f not in NULL_VALUES and VALID_IDENT.match(f):
                all_fns.add(f)
    write_lines(os.path.join(args.out_dir, "all_assigned_functions.txt"), sorted(all_fns - fp_names))
    write_lines(os.path.join(args.out_dir, "extern_functions.txt"), sorted(m.extern_functions))

    skip = []
    for r in sfp_out:
        if not r.get("transformable", True):
            skip.append(f"sfp:{r.get('struct_name')}::{r.get('fp_name')}")
    for r in pfp_out:
        if not r.get("transformable", True):
            skip.append(f"pfp:{r.get('fn_name')}::{r.get('fp_name')}")
    write_lines(os.path.join(args.out_dir, "skip_fp_list.txt"),
                ["# FPs with a live call site whose targets are unknown (from 3_1)"] + sorted(set(skip)))

    S["policy"] = args.policy
    S["skip_fp_list"] = len(set(skip))
    S["extern_functions"] = len(m.extern_functions)
    S["synthesized_sfp_records"] = len(m.report["synthesized_records"])
    report = dict(m.report)
    report["summary"] = dict(S)
    write_json(os.path.join(args.out_dir, "merge_report.json"), report)

    print(f"[3/3] wrote {args.out_dir}/")
    print(f"      records changed: PFP {S['pfp_records_changed']}, SFP {S['sfp_records_changed']}"
          f"  (synthesized SFP: {S['synthesized_sfp_records']})")
    print(f"      skip list: {S['skip_fp_list']}   extern functions: {S['extern_functions']}"
          f"   policy: {args.policy}")
    if m.extern_functions:
        print("      -> add declarations for extern_functions.txt to Step 5 (--declarations)")
    if args.verbose:
        for d in m.report["record_diffs"][:20]:
            print(f"      [{d['kind']}] {d['key']}: +{d['only_analyzer']} -{d['only_extractor']}")


if __name__ == "__main__":
    main()
