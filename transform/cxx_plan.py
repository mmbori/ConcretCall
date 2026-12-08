#!/usr/bin/env python3
# utf-8
"""
cxx_plan.py - plan and render the C++ virtual-call transformation.

Design (paper §III-E2, class-ID dispatch in the manner of NoVT, done at the
source level):

  class IDs   Every class of a transformed hierarchy gets an ID (CID_*).
              The hierarchy root inherits ::cc_cid_holder (an int __cid__),
              and every class C inherits ::cc_cid_tag<C, CID_C, CID_parent>
              as its LAST base. Base subobjects are built in declaration
              order, so the tag of the most-derived class runs last and
              leaves __cid__ = CID_C. The tag also runs in implicit copy
              constructors, ignores assignment, and restores the parent's
              ID when the object is destroyed, which mirrors how C++ updates
              the vptr during construction, copying, assignment and
              destruction.

  methods     For a virtual method m introduced by class D (the family
              root), every declaration of m in D and its subclasses is
              renamed to m_impl (non-virtual) and replaced by a shim m that
              forwards to D::cc_dispatch_m(this, args...). The dispatcher
              switches on __cid__ and calls D::cc_case_m_j, a static member
              of D defined next to class j, which calls j::m_impl directly
              (static_cast + qualified call). A dispatcher with a single
              target calls it without a switch.

  Category I  (no library base): `virtual` is removed from the family, so
              calls become direct calls. Destructors keep `virtual`.
  Category II (derives from a library class): shims stay virtual so the
              library can still call in; application calls whose static
              receiver type is an application class are routed straight
              to the dispatcher.

  Qualified calls B::m(...) (static binding) are renamed to B::m_impl(...).

Hierarchies or methods the planner cannot rewrite safely are left untouched
and listed in the report: templates, local classes, multiple or virtual
inheritance of polymorphic bases, macro-generated declarations, operators,
ref-qualified or variadic methods, constexpr constructors, and hierarchies
used with dynamic_cast/typeid that would stop being polymorphic.
"""

import difflib
import hashlib
import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from cxx_ast import ANON_NS, Method, Program, Record

IDENT = re.compile(r"^[A-Za-z_]\w*$")

DEFAULT_NONPOLY = [
    r"^(::)?std::enable_shared_from_this<.*>$",
    r"^(::)?boost::noncopyable(_::noncopyable)?$",
]


# =============================================================================
# edits
# =============================================================================
@dataclass
class Edit:
    file: str
    start: int
    end: int            # == start for insertions
    text: str
    phase: int          # 8 or 9
    seq: int
    why: str = ""


def apply_edits(data: bytes, edits: List["Edit"]) -> bytes:
    """Apply non-overlapping edits given in original offsets."""
    edits = sorted(edits, key=lambda e: (e.start, e.end, e.phase, e.seq))
    out = []
    pos = 0
    for e in edits:
        if e.start < pos:
            raise ValueError(f"overlapping edits at {e.file}:{e.start} ({e.why})")
        out.append(data[pos:e.start])
        out.append(e.text.encode("utf-8"))
        pos = e.end
    out.append(data[pos:])
    return b"".join(out)


def unified_patch(root: str, before: Dict[str, bytes], after: Dict[str, bytes]) -> str:
    chunks = []
    for path in sorted(after):
        a = before[path].decode("utf-8", "surrogateescape").splitlines(keepends=True)
        b = after[path].decode("utf-8", "surrogateescape").splitlines(keepends=True)
        if a == b:
            continue
        rel = os.path.relpath(path, root)
        chunks.extend(difflib.unified_diff(a, b, f"a/{rel}", f"b/{rel}"))
        if chunks and not chunks[-1].endswith("\n"):
            chunks.append("\n\\ No newline at end of file\n")
    return "".join(chunks)


def sha1(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


# =============================================================================
# type-string helpers
# =============================================================================
def strip_anon(s: str) -> str:
    return s.replace(ANON_NS + "::", "")


def split_function_type(qual: str) -> Optional[Tuple[str, str, str]]:
    """'double (int, Kind) const' -> ('double', 'int, Kind', 'const')."""
    depth_a = depth_p = 0
    start = -1
    for i, ch in enumerate(qual):
        if ch == "<":
            depth_a += 1
        elif ch == ">":
            depth_a -= 1
        elif ch == "(":
            if depth_a == 0 and depth_p == 0 and i > 0 and qual[i - 1] in " *&":
                start = i
                break
            depth_p += 1
        elif ch == ")":
            depth_p -= 1
    if start < 0:
        return None
    depth = 0
    for j in range(start, len(qual)):
        if qual[j] == "(":
            depth += 1
        elif qual[j] == ")":
            depth -= 1
            if depth == 0:
                return qual[:start].strip(), qual[start + 1:j].strip(), qual[j + 1:].strip()
    return None


def tail_info(tail: str) -> Tuple[str, bool]:
    """-> (cv for signature matching, supported)."""
    t = re.sub(r"noexcept\s*\(.*\)|noexcept|throw\s*\(.*?\)", "", tail).strip()
    if "&" in t or "volatile" in t or "->" in t:
        return t, False
    return t, True


def canon_param(t: str) -> str:
    t = t.strip()
    if "*" not in t and "&" not in t and t.startswith("const "):
        t = t[6:]
    t = re.sub(r"\*\s*const$", "*", t)
    return re.sub(r"\s+", " ", t)


def base_name(t: str) -> str:
    t = re.sub(r"^(class|struct|union|enum)\s+", "", t.strip())
    return t[2:] if t.startswith("::") else t


# =============================================================================
# plan model
# =============================================================================
@dataclass
class ClassInfo:
    key: str
    qualname: str
    rec: Record
    parent: Optional[str] = None           # key of the polymorphic app base
    external_base: bool = False
    other_app_bases: List[str] = field(default_factory=list)   # further polymorphic app bases
    children: List[str] = field(default_factory=list)
    component: Optional[str] = None
    cid: str = ""
    unsupported: List[str] = field(default_factory=list)


@dataclass
class Family:
    fid: str
    root: str                               # class key of D
    name: str
    sig: Tuple
    decls: Dict[str, Method] = field(default_factory=dict)     # class key -> decl
    impl_name: str = ""
    dispatch_name: str = ""
    external: bool = False
    unsupported: List[str] = field(default_factory=list)
    cases: List[Tuple[str, Optional[str]]] = field(default_factory=list)  # (class key, impl class key)
    impl_classes: List[str] = field(default_factory=list)


class Planner:
    def __init__(self, prog: Program, app_dirs: List[str], header_include: str,
                 nonpoly: List[str], analyzer_classes: Optional[dict] = None,
                 prune_unconstructed: bool = False, route_calls: bool = True):
        self.prog = prog
        self.app_dirs = [os.path.realpath(d) for d in app_dirs]
        self.header_include = header_include
        self.nonpoly = [re.compile(p) for p in (DEFAULT_NONPOLY + list(nonpoly))]
        self.analyzer = analyzer_classes
        self.prune = prune_unconstructed
        self.route_calls = route_calls
        self.text: Dict[str, bytes] = {}
        self.classes: Dict[str, ClassInfo] = {}
        self.by_qual: Dict[str, str] = {}
        self.components: Dict[str, dict] = {}
        self.families: List[Family] = []
        self.edits: List[Edit] = []
        self.warnings: List[str] = []
        self.seq = 0

    # ------------------------------------------------------------------ text
    def src(self, path: str) -> bytes:
        if path not in self.text:
            with open(path, "rb") as f:
                self.text[path] = f.read()
        return self.text[path]

    def add(self, file, start, end, text, phase, why=""):
        self.seq += 1
        self.edits.append(Edit(file, start, end, text, phase, self.seq, why))

    def in_app(self, path: str) -> bool:
        p = os.path.realpath(path)
        return any(p == d or p.startswith(d + os.sep) for d in self.app_dirs)

    # ------------------------------------------------------------- hierarchy
    def build_hierarchy(self):
        for key, rec in self.prog.records.items():
            if not rec.polymorphic or not self.in_app(rec.file):
                continue
            ci = ClassInfo(key=key, qualname=rec.qualname, rec=rec)
            self.classes[key] = ci
            self.by_qual[rec.qualname] = key
        app_templates = {r.qualname for r in self.prog.records.values() if r.is_template}

        for ci in self.classes.values():
            rec = ci.rec
            if rec.is_template:
                ci.unsupported.append("class template or specialization")
            if rec.is_local:
                ci.unsupported.append("local class")
            if rec.macro:
                ci.unsupported.append("declared through a macro")
            if rec.tag == "union":
                ci.unsupported.append("union")
            if rec.has_constexpr_ctor:
                ci.unsupported.append("constexpr constructor")
            poly_bases = []
            for b in rec.bases:
                target = self.resolve_base(rec, b)
                if b["virtual"]:
                    ci.unsupported.append("virtual base class")
                if target is None:
                    bn = base_name(b["canon"])
                    if "<" in bn and bn.split("<", 1)[0] in {strip_anon(t) for t in app_templates} | app_templates:
                        ci.unsupported.append(f"derives from application template {bn}")
                        poly_bases.append(("ext", bn))
                    elif any(p.search(bn) for p in self.nonpoly):
                        continue
                    else:
                        poly_bases.append(("ext", bn))
                elif target in self.classes:
                    poly_bases.append(("app", target))
                # an application base that is not polymorphic does not count
            if len(poly_bases) > 1:
                ci.unsupported.append("more than one polymorphic base")
                ci.other_app_bases = [v for kind, v in poly_bases[1:] if kind == "app"]
            if poly_bases:
                kind, val = poly_bases[0]
                if kind == "app":
                    ci.parent = val
                else:
                    ci.external_base = True
        for ci in self.classes.values():
            if ci.parent:
                self.classes[ci.parent].children.append(ci.key)

    def resolve_base(self, rec: Record, b: dict) -> Optional[str]:
        names = [base_name(b["canon"]), base_name(b["written"])]
        scope = rec.qualname.split("::")[:-1]
        for n in names:
            if n in self.by_qual:
                return self.by_qual[n]
            for i in range(len(scope), -1, -1):
                cand = "::".join(scope[:i] + [n])
                if cand in self.by_qual:
                    return self.by_qual[cand]
        # application record that is not polymorphic
        for r in self.prog.records.values():
            if r.qualname in names:
                return r.key
        return None

    def subtree(self, key: str) -> List[str]:
        out, stack = [], [key]
        while stack:
            k = stack.pop()
            out.append(k)
            stack.extend(reversed(self.classes[k].children))
        return out

    def build_components(self):
        rtti_names = {base_name(re.sub(r"[\s*&]+$", "", re.sub(r"\bconst\b|\bvolatile\b", "", t)).strip())
                      for t in self.prog.rtti_types}
        roots = [ci for ci in self.classes.values() if ci.parent is None]
        for root in sorted(roots, key=lambda c: c.qualname):
            members = self.subtree(root.key)
            reasons = []
            for k in members:
                for r in self.classes[k].unsupported:
                    reasons.append(f"{self.classes[k].qualname}: {r}")
                if self.lbrace(self.classes[k].rec) is None:
                    reasons.append(f"{self.classes[k].qualname}: class body not found")
            category = "II" if root.external_base else "I"
            if category == "I":
                vdtor = any(m.kind == "dtor" and m.explicit_virtual for m in root.rec.methods)
                if not vdtor and any(self.classes[k].qualname in rtti_names or
                                     strip_anon(self.classes[k].qualname) in rtti_names
                                     for k in members):
                    reasons.append(f"{root.qualname}: used with dynamic_cast/typeid but has no "
                                   f"virtual destructor (would stop being polymorphic)")
            for k in members:
                self.classes[k].component = root.key
            self.components[root.key] = {
                "root": root.key, "root_name": root.qualname, "category": category,
                "members": members, "unsupported": reasons}
        # a class with several polymorphic bases blocks every hierarchy it derives from
        for ci in self.classes.values():
            for b in ci.other_app_bases:
                comp = self.components[self.classes[b].component]
                comp["unsupported"].append(
                    f"{ci.qualname}: also derives from {self.classes[b].qualname} "
                    f"(multiple polymorphic bases)")

    def assign_cids(self):
        used: Set[str] = set()
        for comp in self.components.values():
            if comp["unsupported"]:
                continue
            for k in comp["members"]:
                base = "CID_" + re.sub(r"\W", "_", strip_anon(self.classes[k].qualname).replace("::", "__"))
                name, n = base, 1
                while name in used:
                    n += 1
                    name = f"{base}_{n}"
                used.add(name)
                self.classes[k].cid = name

    # --------------------------------------------------------------- methods
    def sig_of(self, m: Method) -> Optional[Tuple]:
        parts = split_function_type(m.qual)
        if parts is None:
            return None
        _, _, tail = parts
        cv, _ = tail_info(tail)
        return (m.name, tuple(canon_param(p.canon) for p in m.params), cv)

    def build_families(self):
        fam_of: Dict[Tuple[str, Tuple], Family] = {}   # (class key, sig) -> family
        counter: Dict[str, int] = {}
        for comp in self.components.values():
            if comp["unsupported"]:
                continue
            external = comp["category"] == "II"
            for k in comp["members"]:            # pre-order: parents first
                ci = self.classes[k]
                for m in ci.rec.methods:
                    if m.kind != "method" or m.static or m.is_template or m.defaulted_or_deleted:
                        continue
                    if not IDENT.match(m.name):
                        continue
                    sig = self.sig_of(m)
                    if sig is None:
                        continue
                    fam = None
                    p = ci.parent
                    while p is not None:
                        fam = fam_of.get((p, sig))
                        if fam:
                            break
                        p = self.classes[p].parent
                    if fam is None:
                        if not (m.explicit_virtual or m.override_attr or m.final_attr):
                            continue
                        n = counter.get(k, 0)
                        counter[k] = n + 1
                        fam = Family(fid=f"{m.name}_{n}", root=k, name=m.name, sig=sig,
                                     external=external)
                        self.families.append(fam)
                    fam.decls[k] = m
                    fam_of[(k, sig)] = fam
        for fam in self.families:
            self.check_family(fam)
            if not fam.unsupported:
                self.compute_cases(fam)

    def has_impl(self, m: Method) -> bool:
        if m.body is not None:
            return True
        if m.pure:
            return m.usr in self.prog.defs_by_usr
        return True   # defined out of line (possibly in a TU we did not see)

    def check_family(self, fam: Family):
        root = self.classes[fam.root]
        members = set(self.subtree(fam.root))
        for k, m in fam.decls.items():
            where = f"{self.classes[k].qualname}::{m.name}"
            if m.macro:
                fam.unsupported.append(f"{where}: declared through a macro")
            if m.try_block:
                fam.unsupported.append(f"{where}: function-try-block")
            parts = split_function_type(m.qual)
            if parts is None:
                fam.unsupported.append(f"{where}: unsupported function type '{m.qual}'")
                continue
            ret, params, tail = parts
            _, ok = tail_info(tail)
            if not ok:
                fam.unsupported.append(f"{where}: ref-qualified/volatile/trailing return")
            if params.endswith("..."):
                fam.unsupported.append(f"{where}: variadic")
            if params.startswith(("*", "&")) or "(" in ret:
                fam.unsupported.append(f"{where}: function-pointer return type")
            if any(p.begin < 0 for p in m.params):
                fam.unsupported.append(f"{where}: parameter without source range")
            if not m.pure and m.body is None and m.usr not in self.prog.defs_by_usr:
                self.warnings.append(f"{where}: no definition found in the parsed TUs "
                                     f"(renamed anyway; a missing rename shows up at link time)")
            for d in self.prog.defs_by_usr.get(m.usr, []):
                if d.macro or not self.in_app(d.file):
                    fam.unsupported.append(f"{where}: out-of-line definition not editable")
        for cand in (fam.name + "_impl", fam.name + "_cc_impl"):
            if all(cand not in self.classes[k].rec.member_names for k in members):
                fam.impl_name = cand
                break
        else:
            fam.unsupported.append(f"{root.qualname}::{fam.name}: no free name for the implementation")
        fam.dispatch_name = f"cc_dispatch_{fam.fid}"

    def constructed(self, key: str) -> bool:
        if not (self.prune and self.analyzer):
            return True
        q = strip_anon(self.classes[key].qualname)
        info = self.analyzer.get(q)
        return info is None or info.get("constructed") is not False

    def compute_cases(self, fam: Family):
        impls: List[str] = []
        for k in self.subtree(fam.root):
            c = k
            impl = None
            while True:
                m = fam.decls.get(c)
                if m is not None:
                    impl = c if self.has_impl(m) else None
                    break
                if c == fam.root:
                    break
                c = self.classes[c].parent
            if impl is not None and not self.constructed(k):
                impl = None
            fam.cases.append((k, impl))
            if impl is not None and impl not in impls:
                impls.append(impl)
        fam.impl_classes = impls

    # ------------------------------------------------------------- home TUs
    def home_tu(self, key: str) -> str:
        rec = self.classes[key].rec
        cands = []
        for m in rec.methods:
            for d in self.prog.defs_by_usr.get(m.usr, []):
                if os.path.realpath(d.file) == d.tu:
                    cands.append(d.tu)
        if cands:
            return sorted(cands)[0]
        if rec.file in rec.tus:
            return rec.file
        return sorted(rec.tus)[0]

    # ================================================================= edits
    def qn(self, key: str, leading: bool = False) -> str:
        q = strip_anon(self.classes[key].qualname)
        return ("::" + q) if leading else q

    def lbrace(self, rec: Record) -> Optional[int]:
        data = self.src(rec.file)
        depth = 0
        for i in range(rec.name_off, rec.rbrace + 1):
            ch = data[i:i + 1]
            if ch in (b"(", b"<", b"["):
                depth += 1
            elif ch in (b")", b">", b"]"):
                depth -= 1
            elif ch == b"{" and depth <= 0:
                return i
        return None

    def include_edit(self, files: Set[str], phase: int):
        for f in sorted(files):
            self.add(f, 0, 0, f'#include "{self.header_include}" /* ConcretCall */\n', phase,
                     "include generated header")

    # ---- Step 8: class-ID bases ------------------------------------------
    def plan_step8(self) -> Set[str]:
        files = set()
        for comp in self.components.values():
            if comp["unsupported"]:
                continue
            for k in comp["members"]:
                ci = self.classes[k]
                rec = ci.rec
                data = self.src(rec.file)
                pos = self.lbrace(rec)
                while pos > 0 and data[pos - 1:pos] in (b" ", b"\t", b"\n", b"\r"):
                    pos -= 1
                parent_cid = self.classes[ci.parent].cid if ci.parent else "0"
                tag = f"public ::cc_cid_tag<{rec.name}, {ci.cid}, {parent_cid}>"
                if ci.parent is None:
                    tag = "public ::cc_cid_holder, " + tag
                text = (", " if rec.bases else " : ") + tag
                self.add(rec.file, pos, pos, text, 8, f"class id for {ci.qualname}")
                files.add(rec.file)
        self.include_edit(files, 8)
        return files

    # ---- Step 9: dispatch ------------------------------------------------
    def param_list(self, m: Method, with_defaults: bool, source_names: bool
                   ) -> Tuple[str, List[str]]:
        data = self.src(m.file)
        texts, names = [], []
        for i, p in enumerate(m.params):
            name = p.name if (source_names and p.name) else f"cc_a{i}"
            text = None
            if source_names and p.name:
                if p.default_begin is not None:
                    raw = data[p.begin:p.default_begin].decode("utf-8", "surrogateescape")
                    raw = raw.rstrip().rstrip("=").rstrip()
                else:
                    raw = data[p.begin:p.end].decode("utf-8", "surrogateescape")
                if "(" not in raw and "[" not in raw and raw.rstrip().endswith(p.name):
                    text = raw.strip()
            if text is None:
                text = f"::cc_identity_t<{strip_anon(p.qual)}> {name}"
            if with_defaults and p.default_begin is not None:
                text += " = " + data[p.default_begin:p.default_end].decode("utf-8", "surrogateescape")
            texts.append(text)
            names.append(name)
        return ", ".join(texts), names

    @staticmethod
    def fwd(names: List[str]) -> str:
        return ", ".join(f"static_cast<decltype({n})&&>({n})" for n in names)

    def decl_end(self, m: Method) -> int:
        data = self.src(m.file)
        if m.body is not None:
            return m.body[1] + 1
        i = m.range_end + m.range_end_len
        while i < len(data) and data[i:i + 1] in (b" ", b"\t", b"\r", b"\n"):
            i += 1
        if data[i:i + 1] == b";":
            return i + 1
        return m.range_end + m.range_end_len

    def remove_virtual_and_attrs(self, m: Method, fam: Family, why: str):
        data = self.src(m.file)
        head = data[m.range_begin:m.name_off]
        for mt in re.finditer(rb"\bvirtual\b\s*", head):
            self.add(m.file, m.range_begin + mt.start(), m.range_begin + mt.end(), "", 9, why)
        for attr in (m.override_attr, m.final_attr):
            if attr:
                s, n = attr
                while s > 0 and data[s - 1:s] in (b" ", b"\t"):
                    s -= 1
                self.add(m.file, s, attr[0] + n, "", 9, why)
        if m.pure:
            tail = data[m.name_off:m.range_end + m.range_end_len]
            mt = re.search(rb"\s*=\s*0\s*$", tail)
            if mt:
                self.add(m.file, m.name_off + mt.start(), m.range_end + m.range_end_len, "", 9, why)

    def plan_family(self, fam: Family, appends: Dict[str, List[str]], friends: Dict[str, Set[str]],
                    class_end: Dict[str, List[str]]):
        D = fam.root
        Dq = self.qn(D)
        dm = fam.decls[D]
        ret_d, _, tail_d = split_function_type(dm.qual)
        cv_d, _ = tail_info(tail_d)
        const = "const " if cv_d.startswith("const") else ""
        d_params, d_names = self.param_list(dm, with_defaults=False, source_names=False)
        self_param = f"{const}{Dq}* cc_self"
        sig_params = self_param + (", " + d_params if d_params else "")
        ret_d_txt = strip_anon(ret_d)

        # declarations of the dispatcher and case functions in D
        decls = [f"  static auto {fam.dispatch_name}({sig_params}) -> {ret_d_txt};"]
        case_name = {}
        for j, b in enumerate(fam.impl_classes):
            case_name[b] = f"cc_case_{fam.fid}_{j}"
            decls.append(f"  static auto {case_name[b]}({sig_params}) -> {ret_d_txt};")
        class_end.setdefault(D, []).extend(decls)

        fwd_d = self.fwd(d_names)
        args_d = ("cc_self" + (", " + fwd_d if fwd_d else ""))

        # dispatcher definition (home TU of D)
        groups: Dict[str, List[str]] = {}
        for k, impl in fam.cases:
            if impl is not None:
                groups.setdefault(impl, []).append(self.classes[k].cid)
        lines = [f"// ConcretCall: dispatcher for {self.qn(D)}::{fam.name}",
                 f"auto {Dq}::{fam.dispatch_name}({sig_params}) -> {ret_d_txt} {{"]
        if len(groups) == 1:
            (impl,) = groups
            lines.append(f"  return {self.qn(D, leading=True)}::{case_name[impl]}({args_d});")
        else:
            lines.append("  switch (cc_self->__cid__) {")
            for impl in fam.impl_classes:
                labels = " ".join(f"case {c}:" for c in groups.get(impl, []))
                if labels:
                    lines.append(f"  {labels}")
                    lines.append(f"    return {self.qn(D, leading=True)}::{case_name[impl]}({args_d});")
            lines.append("  default:")
            lines.append("    invalidFunctionWasCalled();")
            lines.append("  }")
        lines.append("}")
        appends.setdefault(self.home_tu(D), []).append("\n".join(lines))

        # case functions (home TU of each implementing class)
        for b in fam.impl_classes:
            Bq = self.qn(b, leading=True)
            body = (f"  return static_cast<{const}{Bq}*>(cc_self)->{Bq}::{fam.impl_name}({fwd_d});"
                    if b != D else f"  return cc_self->{self.qn(D, leading=True)}::{fam.impl_name}({fwd_d});")
            appends.setdefault(self.home_tu(b), []).append(
                f"// ConcretCall: {self.qn(b)}::{fam.name}\n"
                f"auto {Dq}::{case_name[b]}({sig_params}) -> {ret_d_txt} {{\n{body}\n}}")
            if b != D:
                friends.setdefault(b, set()).add(D)

        # every declaration: rename to impl, add a shim
        for k, m in fam.decls.items():
            why = f"{self.qn(k)}::{fam.name}"
            ret_k, _, tail_k = split_function_type(m.qual)
            shim_params, shim_names = self.param_list(m, with_defaults=True, source_names=True)
            call = (f"{self.qn(D, leading=True)}::{fam.dispatch_name}(this"
                    + (", " + self.fwd(shim_names) if shim_names else "") + ")")
            if ret_k.strip() != ret_d.strip() and ret_k.strip() != "void":
                call = f"static_cast<{ret_k}>({call})"
            virt = "virtual " if fam.external else ""
            ovr = " override" if (fam.external and m.override_attr) else ""
            fin = " final" if (fam.external and m.final_attr) else ""
            tail_txt = (" " + tail_k) if tail_k else ""
            shim = (f"\n  {virt}{ret_k} {m.name}({shim_params}){tail_txt}{ovr}{fin} "
                    f"{{ return {call}; }}  /* ConcretCall shim */")
            end = self.decl_end(m)
            if self.has_impl(m):
                self.add(m.file, m.name_off, m.name_off + m.name_len, fam.impl_name, 9, why)
                self.remove_virtual_and_attrs(m, fam, why)
                for d in self.prog.defs_by_usr.get(m.usr, []):
                    self.add(d.file, d.name_off, d.name_off + d.name_len, fam.impl_name, 9, why)
                self.add(m.file, end, end, shim, 9, why)
            else:
                # pure without a definition: the shim replaces the declaration
                self.add(m.file, m.range_begin, end, shim.lstrip("\n "), 9, why)

    def plan_calls(self, fam_by_usr: Dict[str, Family]):
        stats = {"qualified": 0, "routed": 0, "not_routed": 0}
        for c in self.prog.calls.values():
            fam = fam_by_usr.get(c.target_usr)
            if fam is None or c.macro or not self.in_app(c.file):
                continue
            data = self.src(c.file)
            before = data[max(0, c.name_off - 256):c.name_off].rstrip()
            qualified = before.endswith(b"::")
            decl_cls = next(k for k, m in fam.decls.items() if m.usr == c.target_usr)
            m = fam.decls[decl_cls]
            if qualified:
                self.add(c.file, c.name_off, c.name_off + len(c.name), fam.impl_name, 9,
                         "qualified call keeps static binding")
                stats["qualified"] += 1
                continue
            if not fam.external or not self.route_calls:
                continue
            # route application calls of library-derived methods to the dispatcher
            ret_k = split_function_type(m.qual)[0]
            ret_d = split_function_type(fam.decls[fam.root].qual)[0]
            paren = data.find(b"(", c.name_off + len(c.name))
            base_txt = None
            if not c.implicit_this and c.base_begin is not None:
                base_txt = data[c.base_begin:c.base_end + c.base_end_len].decode("utf-8", "surrogateescape")
            ok = (paren >= 0 and not c.uses_default_args and ret_k.strip() == ret_d.strip()
                  and data[c.name_off + len(c.name):paren].strip() == b"")
            if ok and not c.implicit_this:
                ok = (base_txt is not None and re.fullmatch(r"[\w\s\.\->\[\]:]+", base_txt) is not None
                      and (c.arrow or c.base_lvalue))
            if not ok:
                stats["not_routed"] += 1
                continue
            obj = "this" if c.implicit_this else (base_txt if c.arrow else f"&({base_txt})")
            sep = ", " if c.n_args > 0 else ""
            start = c.name_off if c.implicit_this else c.base_begin
            self.add(c.file, start, paren + 1,
                     f"{self.qn(fam.root, leading=True)}::{fam.dispatch_name}({obj}{sep}", 9,
                     "route application call to dispatcher")
            stats["routed"] += 1
        return stats

    def plan_step9(self) -> dict:
        appends: Dict[str, List[str]] = {}
        friends: Dict[str, Set[str]] = {}
        class_end: Dict[str, List[str]] = {}
        fam_by_usr: Dict[str, Family] = {}
        ok = [f for f in self.families
              if not f.unsupported and not self.components[self.classes[f.root].component]["unsupported"]]
        for fam in ok:
            self.plan_family(fam, appends, friends, class_end)
            for m in fam.decls.values():
                fam_by_usr[m.usr] = fam
        for k, lines in class_end.items():
            rec = self.classes[k].rec
            self.add(rec.file, rec.rbrace, rec.rbrace,
                     "\npublic:  /* ConcretCall: dispatch entry points */\n" + "\n".join(lines) + "\n",
                     9, "dispatcher declarations")
        for k, ds in friends.items():
            rec = self.classes[k].rec
            text = "".join(f"\n  friend class {self.qn(d, leading=True)};  /* ConcretCall */" for d in sorted(ds))
            self.add(rec.file, rec.rbrace, rec.rbrace, text + "\n", 9, "friend for case functions")
        for f, blocks in appends.items():
            end = len(self.src(f))
            self.add(f, end, end, "\n\n/* ===== ConcretCall: generated definitions ===== */\n"
                     + "\n\n".join(blocks) + "\n", 9, "generated definitions")
        calls = self.plan_calls(fam_by_usr)
        return {"families": len(ok), "calls": calls}

    # ================================================================ header
    def header_text(self) -> str:
        cids = []
        for comp in self.components.values():
            if comp["unsupported"]:
                continue
            for k in comp["members"]:
                cids.append((self.classes[k].cid, self.classes[k].qualname))
        enum = "\n".join(f"    {c} = {i},  /* {q} */" for i, (c, q) in enumerate(cids, 1))
        return f"""/* Generated by 8_cpp_vtable_signature.py (ConcretCall) -- do not edit. */
#ifndef CONCRETCALL_CXX_H
#define CONCRETCALL_CXX_H

extern "C" {{
#ifdef CONCRETCALL_EXTERNAL_INVALID_FUNCTION
[[noreturn]] void invalidFunctionWasCalled(void);
#else
[[noreturn]] inline void invalidFunctionWasCalled(void) {{ __builtin_trap(); }}
#endif
}}

/* T, spelled so that any declarator works as "cc_identity_t<T> name". */
template <class T> using cc_identity_t = T;

/* Class-ID storage, inherited by the root of each transformed hierarchy.
   Copying and assignment leave the ID alone: like a vptr, it describes the
   object's own dynamic type and is set only by cc_cid_tag. */
struct cc_cid_holder {{
    int __cid__ = 0;
    cc_cid_holder() noexcept = default;
    cc_cid_holder(const cc_cid_holder&) noexcept {{}}
    cc_cid_holder& operator=(const cc_cid_holder&) noexcept {{ return *this; }}
}};

/* Inherited LAST by every class Self of a transformed hierarchy. Its
   constructor runs after the other bases of Self, its destructor after
   Self's members are destroyed, so __cid__ follows the dynamic type exactly
   as the vptr would (also inside base constructors/destructors). */
template <class Self, int Id, int ParentId>
struct cc_cid_tag {{
    cc_cid_tag() noexcept {{ cc_set_cid(Id); }}
    cc_cid_tag(const cc_cid_tag&) noexcept {{ cc_set_cid(Id); }}
    cc_cid_tag& operator=(const cc_cid_tag&) noexcept {{ return *this; }}
    ~cc_cid_tag() {{ cc_set_cid(ParentId); }}
private:
    void cc_set_cid(int v) noexcept {{ static_cast<Self*>(this)->__cid__ = v; }}
}};

enum cc_class_ids : int {{
    CID_INVALID = 0,
{enum}
}};

#endif /* CONCRETCALL_CXX_H */
"""

    # ================================================================ report
    def report(self) -> dict:
        comps = []
        for comp in self.components.values():
            fams = [f for f in self.families if self.classes[f.root].component == comp["root"]]
            comps.append({
                "root": comp["root_name"], "category": comp["category"],
                "classes": [self.classes[k].qualname for k in comp["members"]],
                "transformed": not comp["unsupported"],
                "unsupported": comp["unsupported"],
                "families": [{
                    "method": f"{self.classes[f.root].qualname}::{f.name}",
                    "mode": "interface-preserving" if f.external else "devirtualized",
                    "declarations": [self.classes[k].qualname for k in f.decls],
                    "cases": {self.classes[k].qualname: (self.classes[i].qualname if i else None)
                              for k, i in f.cases},
                    "single_target": len(f.impl_classes) == 1,
                    "transformed": not f.unsupported and not comp["unsupported"],
                    "unsupported": f.unsupported,
                } for f in fams],
            })
        return {"components": comps, "warnings": self.warnings}

    # ================================================================= main
    def run(self) -> dict:
        self.build_hierarchy()
        self.build_components()
        self.assign_cids()
        self.build_families()
        files8 = self.plan_step8()
        stats9 = self.plan_step9()
        return {"step8_files": sorted(files8), "step9": stats9}
