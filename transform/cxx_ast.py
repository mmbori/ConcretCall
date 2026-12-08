#!/usr/bin/env python3
# utf-8
"""
cxx_ast.py - read the C++ facts needed by Steps 8/9 from Clang's JSON AST.

For every C++ translation unit in compile_commands.json, Clang is run with
`-fsyntax-only -Xclang -ast-dump=json` and its output is streamed: each
top-level declaration is parsed only if it involves an application file
(--app-dir), so system and library headers cost almost nothing.

Collected (application files only):
  Record          class/struct definitions: bases, polymorphism, members
  Method          in-class member function declarations
  OutOfLineDef    out-of-line member function definitions (by mangled name)
  MemberCall      member calls  obj->f(...), obj.f(...), f(...), B::f(...)
  rtti_types      class types used with dynamic_cast / typeid

All positions are byte offsets in the original files, as reported by Clang.

Clang's JSON writes "file" in a location only when it changes, so the
current file is tracked in print order, also across skipped declarations.
"""

import json
import os
import re
import shlex
import subprocess
import sys
import threading
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

CXX_EXTS = (".cc", ".cpp", ".cxx", ".c++", ".C", ".CPP", ".cp")

ANON_NS = "(anonymous namespace)"


# =============================================================================
# data model
# =============================================================================
@dataclass
class Param:
    name: Optional[str]
    qual: str                      # type as written (sugared)
    canon: str                     # canonical type (for signature matching)
    begin: int                     # declaration text, without default argument
    end: int
    default_begin: Optional[int] = None
    default_end: Optional[int] = None


@dataclass
class Method:
    usr: str                       # mangled name ("" if none)
    name: str
    kind: str                      # method | ctor | dtor | conv
    record: str                    # Record.key
    file: str
    name_off: int
    name_len: int
    range_begin: int
    range_end: int                 # offset of the last token
    range_end_len: int
    access: str
    explicit_virtual: bool
    pure: bool
    static: bool
    constexpr: bool
    defaulted_or_deleted: bool
    qual: str                      # function type, e.g. "double () const"
    params: List[Param]
    body: Optional[Tuple[int, int]] = None      # '{' and '}' offsets (in-class body)
    override_attr: Optional[Tuple[int, int]] = None
    final_attr: Optional[Tuple[int, int]] = None
    macro: bool = False
    try_block: bool = False
    is_template: bool = False


@dataclass
class Record:
    key: str                       # "<file>:<name offset>"
    name: str
    qualname: str                  # with "(anonymous namespace)" components
    tag: str                       # class | struct | union
    file: str
    name_off: int
    range_begin: int
    rbrace: int
    bases: List[dict]              # {written, canon, access, virtual}
    polymorphic: bool
    abstract: bool
    is_template: bool
    is_local: bool
    macro: bool
    methods: List[Method] = field(default_factory=list)
    member_names: Set[str] = field(default_factory=set)
    has_constexpr_ctor: bool = False
    tus: Set[str] = field(default_factory=set)


@dataclass
class OutOfLineDef:
    usr: str
    name: str
    file: str
    name_off: int
    name_len: int
    body: Optional[Tuple[int, int]]
    macro: bool
    tu: str


@dataclass
class MemberCall:
    file: str
    call_begin: int
    call_end: int                  # offset of ')'
    me_begin: int                  # MemberExpr begin
    name_off: int                  # member name token
    name: str
    arrow: bool
    target_usr: str
    base_begin: Optional[int]
    base_end: Optional[int]        # offset of the last token of the base
    base_end_len: int
    implicit_this: bool
    base_lvalue: bool
    macro: bool
    tu: str
    n_args: int = 0                # arguments written at the call
    uses_default_args: bool = False


@dataclass
class TUResult:
    tu: str
    ok: bool
    error: str = ""
    records: List[Record] = field(default_factory=list)
    defs: List[OutOfLineDef] = field(default_factory=list)
    calls: List[MemberCall] = field(default_factory=list)
    rtti_types: List[str] = field(default_factory=list)


# =============================================================================
# compile_commands.json
# =============================================================================
DROP_WITH_ARG = {"-o", "-MF", "-MT", "-MQ", "-Xclang-dep"}
DROP_ALONE = {"-c", "-MD", "-MMD", "-MP", "-M", "-MM", "-fsyntax-only", "-S", "-E"}


def load_compile_commands(path: str) -> List[dict]:
    with open(path, "r", encoding="utf-8") as f:
        entries = json.load(f)
    out = []
    for e in entries:
        directory = e.get("directory", ".")
        src = e.get("file", "")
        if not os.path.isabs(src):
            src = os.path.join(directory, src)
        src = os.path.normpath(src)
        if "arguments" in e:
            args = list(e["arguments"])
        else:
            args = shlex.split(e.get("command", ""))
        out.append({"directory": directory, "file": src, "args": args})
    return out


def is_cxx_source(path: str) -> bool:
    return path.endswith(CXX_EXTS)


def clang_command(entry: dict, clang: str, extra: List[str]) -> List[str]:
    args = entry["args"][1:]
    src = entry["file"]
    keep: List[str] = []
    skip = False
    for a in args:
        if skip:
            skip = False
            continue
        if a in DROP_WITH_ARG:
            skip = True
            continue
        if a in DROP_ALONE:
            continue
        if a.startswith("-o") and len(a) > 2:
            continue
        if a.startswith(("-MF", "-MT", "-MQ")) and len(a) > 3:
            continue
        # the source file itself (relative or absolute)
        if not a.startswith("-"):
            p = a if os.path.isabs(a) else os.path.join(entry["directory"], a)
            if os.path.normpath(p) == src:
                continue
        keep.append(a)
    return [clang] + keep + extra + ["-fsyntax-only", "-w", "-fno-color-diagnostics",
                                     "-Xclang", "-ast-dump=json", src]


# =============================================================================
# location tracking
# =============================================================================
RE_FILE_LINE = re.compile(r'^\s*"file": (".*"),?\s*$')


class LocState:
    def __init__(self):
        self.file: Optional[str] = None

    def scan_lines(self, lines: List[str]) -> Set[str]:
        """Update the current file from raw JSON lines; return files seen."""
        seen = set()
        in_included_from = False
        for ln in lines:
            s = ln.strip()
            if s.startswith('"includedFrom"'):
                in_included_from = True
                continue
            if in_included_from:
                if s.startswith("}"):
                    in_included_from = False
                continue
            m = RE_FILE_LINE.match(ln)
            if m:
                self.file = json.loads(m.group(1))
                seen.add(self.file)
        return seen


@dataclass
class Loc:
    file: Optional[str]
    off: Optional[int]
    tok: int
    macro: bool


def _process_loc(obj, st: LocState) -> Optional[Loc]:
    if not isinstance(obj, dict) or not obj:
        return None
    if "offset" in obj:
        if "file" in obj:
            st.file = obj["file"]
        return Loc(st.file, obj["offset"], obj.get("tokLen", 0), False)
    result = None
    for k, v in obj.items():
        if k in ("spellingLoc", "expansionLoc"):
            l = _process_loc(v, st)
            if k == "expansionLoc":
                result = l
    if result is not None:
        result = Loc(result.file, result.off, result.tok, True)
    return result


def _is_loc(d: dict) -> bool:
    return "offset" in d or "spellingLoc" in d or "expansionLoc" in d


def _walk_generic(v, st: LocState):
    """Advance the file state through any locations nested in v."""
    if isinstance(v, dict):
        if _is_loc(v):
            _process_loc(v, st)
        else:
            for vv in v.values():
                _walk_generic(vv, st)
    elif isinstance(v, list):
        for x in v:
            _walk_generic(x, st)


# =============================================================================
# AST walker
# =============================================================================
RECORD_KINDS = {"CXXRecordDecl", "ClassTemplateSpecializationDecl",
                "ClassTemplatePartialSpecializationDecl"}
METHOD_KINDS = {"CXXMethodDecl": "method", "CXXConstructorDecl": "ctor",
                "CXXDestructorDecl": "dtor", "CXXConversionDecl": "conv"}
FUNC_KINDS = {"FunctionDecl"} | set(METHOD_KINDS)


class Node:
    __slots__ = ("n", "kind", "loc", "rb", "re", "children")

    def __init__(self, n, kind, loc, rb, re_, children):
        self.n, self.kind, self.loc, self.rb, self.re, self.children = n, kind, loc, rb, re_, children


class Walker:
    def __init__(self, tu: str, is_app, result: TUResult):
        self.tu = tu
        self.is_app = is_app
        self.res = result
        self.st = LocState()
        self.scope: List[tuple] = []        # ("ns"|"rec"|"tmpl"|"func", name, obj)
        self.id2usr: Dict[str, str] = {}
        self.pending_calls: List[Tuple[MemberCall, str]] = []

    # ------------------------------------------------------------------ util
    def _app(self, loc: Optional[Loc]) -> bool:
        return bool(loc and loc.file and self.is_app(loc.file))

    def _qual_prefix(self) -> List[str]:
        return [s[1] for s in self.scope if s[0] in ("ns", "rec")]

    # ------------------------------------------------------------------ walk
    def walk(self, n: dict) -> Node:
        kind = n.get("kind")
        loc = rb = re_ = None
        children: List[Node] = []
        pushed = False
        for k, v in n.items():
            if k == "loc":
                loc = _process_loc(v, self.st)
            elif k == "range":
                rb = _process_loc(v.get("begin", {}), self.st)
                re_ = _process_loc(v.get("end", {}), self.st)
            elif k == "inner":
                pushed = self._enter(n, kind, loc, rb, re_)
                for c in v:
                    children.append(self.walk(c))
            else:
                _walk_generic(v, self.st)
        if not pushed and "inner" not in n:
            pushed = self._enter(n, kind, loc, rb, re_)
        node = Node(n, kind, loc, rb, re_, children)
        self._leave(node, pushed)
        return node

    def _enter(self, n, kind, loc, rb, re_) -> bool:
        if kind == "NamespaceDecl":
            self.scope.append(("ns", n.get("name") or ANON_NS, None))
            return True
        if kind in ("ClassTemplateDecl", "FunctionTemplateDecl", "TypeAliasTemplateDecl",
                    "VarTemplateDecl"):
            self.scope.append(("tmpl", "", None))
            return True
        if kind in RECORD_KINDS:
            rec = None
            if n.get("completeDefinition") and not n.get("isImplicit") and n.get("name") \
                    and self._app(loc):
                rec = self._make_record(n, kind, loc, rb, re_)
            self.scope.append(("rec", n.get("name") or "", rec))
            return True
        if kind in FUNC_KINDS:
            self.scope.append(("func", n.get("name") or "", None))
            return True
        return False

    def _leave(self, node: Node, pushed: bool):
        kind = node.kind
        if kind in METHOD_KINDS:
            if pushed:
                self.scope.pop()
            self._method(node)
            return
        if pushed:
            entry = self.scope.pop()
            if entry[0] == "rec" and entry[2] is not None:
                self.res.records.append(entry[2])
            if kind in RECORD_KINDS:
                self._record_member_name(node)
            return
        if kind == "AccessSpecDecl":
            rec = self._current_record()
            if rec is not None:
                rec._access = node.n.get("access", rec._access)
            return
        if kind in ("FieldDecl", "VarDecl", "TypedefDecl", "TypeAliasDecl", "EnumDecl",
                    "IndirectFieldDecl"):
            self._record_member_name(node)
            return
        if kind == "CXXMemberCallExpr":
            self._member_call(node)
            return
        if kind in ("CXXDynamicCastExpr", "CXXTypeidExpr"):
            self._rtti(node)
            return

    # --------------------------------------------------------------- records
    def _current_record(self) -> Optional[Record]:
        if self.scope and self.scope[-1][0] == "rec":
            return self.scope[-1][2]
        return None

    def _record_member_name(self, node: Node):
        # called for nodes whose parent scope is a record
        if len(self.scope) and self.scope[-1][0] == "rec" and self.scope[-1][2] is not None:
            nm = node.n.get("name")
            if nm:
                self.scope[-1][2].member_names.add(nm)

    def _make_record(self, n, kind, loc, rb, re_) -> Record:
        prefix = self._qual_prefix()
        name = n["name"]
        dd = n.get("definitionData", {}) or {}
        bases = []
        for b in n.get("bases", []) or []:
            t = b.get("type", {}) or {}
            bases.append({
                "written": t.get("qualType", ""),
                "canon": t.get("desugaredQualType", t.get("qualType", "")),
                "access": b.get("access", "public"),
                "virtual": bool(b.get("isVirtual", False)),
            })
        in_tmpl = any(s[0] == "tmpl" for s in self.scope) or kind != "CXXRecordDecl"
        is_local = any(s[0] == "func" for s in self.scope)
        rec = Record(
            key=f"{loc.file}:{loc.off}", name=name,
            qualname="::".join(prefix + [name]),
            tag=n.get("tagUsed", "class"), file=loc.file, name_off=loc.off,
            range_begin=rb.off if rb else loc.off,
            rbrace=re_.off if re_ else loc.off,
            bases=bases, polymorphic=bool(dd.get("isPolymorphic")),
            abstract=bool(dd.get("isAbstract")), is_template=in_tmpl,
            is_local=is_local,
            macro=bool((loc and loc.macro) or (rb and rb.macro) or (re_ and re_.macro)),
        )
        rec._access = "public" if rec.tag in ("struct", "union") else "private"
        rec.tus.add(self.tu)
        return rec

    # --------------------------------------------------------------- methods
    def _method(self, node: Node):
        n = node.n
        if n.get("isImplicit"):
            return
        usr = n.get("mangledName", "") or ""
        if n.get("id") and usr:
            self.id2usr[n["id"]] = usr
        loc = node.loc
        if not self._app(loc):
            return
        in_template = any(s[0] == "tmpl" for s in self.scope)
        params: List[Param] = []
        body = None
        override_attr = final_attr = None
        try_block = False
        macro = bool(loc.macro or (node.rb and node.rb.macro) or (node.re and node.re.macro))
        for c in node.children:
            if c.kind == "ParmVarDecl":
                t = c.n.get("type", {}) or {}
                dflt_b = dflt_e = None
                end = c.re.off + c.re.tok if c.re else None
                if c.n.get("init") and c.children:
                    d = c.children[0]
                    if d.rb is not None and d.re is not None:
                        dflt_b, dflt_e = d.rb.off, d.re.off + d.re.tok
                        end = None   # computed from text later
                params.append(Param(
                    name=c.n.get("name"), qual=t.get("qualType", ""),
                    canon=t.get("desugaredQualType", t.get("qualType", "")),
                    begin=c.rb.off if c.rb else -1, end=end if end is not None else -1,
                    default_begin=dflt_b, default_end=dflt_e))
                if c.loc and c.loc.macro:
                    macro = True
            elif c.kind == "CompoundStmt" and c.rb and c.re:
                body = (c.rb.off, c.re.off)
            elif c.kind == "CXXTryStmt":
                try_block = True
            elif c.kind == "OverrideAttr" and c.rb:
                override_attr = (c.rb.off, c.rb.tok)
            elif c.kind == "FinalAttr" and c.rb:
                final_attr = (c.rb.off, c.rb.tok)
        rec = self._current_record()
        if rec is not None:
            m = Method(
                usr=usr, name=n.get("name", ""), kind=METHOD_KINDS[node.kind],
                record=rec.key, file=loc.file, name_off=loc.off, name_len=loc.tok,
                range_begin=node.rb.off if node.rb else loc.off,
                range_end=node.re.off if node.re else loc.off,
                range_end_len=node.re.tok if node.re else 0,
                access=rec._access, explicit_virtual=bool(n.get("virtual")),
                pure=bool(n.get("pure")), static=n.get("storageClass") == "static",
                constexpr=bool(n.get("constexpr")),
                defaulted_or_deleted=bool(n.get("explicitlyDefaulted") or n.get("explicitlyDeleted")),
                qual=(n.get("type", {}) or {}).get("qualType", ""),
                params=params, body=body, override_attr=override_attr,
                final_attr=final_attr, macro=macro, try_block=try_block,
                is_template=in_template)
            rec.methods.append(m)
            rec.member_names.add(m.name)
            if m.kind == "ctor" and m.constexpr:
                rec.has_constexpr_ctor = True
        elif n.get("parentDeclContextId") and body is not None and usr:
            self.res.defs.append(OutOfLineDef(
                usr=usr, name=n.get("name", ""), file=loc.file, name_off=loc.off,
                name_len=loc.tok, body=body, macro=macro, tu=self.tu))

    # ----------------------------------------------------------------- calls
    def _member_call(self, node: Node):
        if not node.children or not self._app(node.rb):
            return
        me = node.children[0]
        if me.kind != "MemberExpr" or me.rb is None or me.re is None:
            return
        target = me.n.get("referencedMemberDecl")
        if not target:
            return
        base = me.children[0] if me.children else None
        implicit_this = False
        b = base
        while b is not None and b.kind in ("ImplicitCastExpr", "ParenExpr") and b.children:
            b = b.children[0]
        if b is not None and b.kind == "CXXThisExpr" and b.n.get("implicit"):
            implicit_this = True
        args = node.children[1:]
        n_default = sum(1 for a in args if a.kind == "CXXDefaultArgExpr")
        call = MemberCall(
            file=node.rb.file, call_begin=node.rb.off,
            call_end=node.re.off if node.re else -1,
            me_begin=me.rb.off, name_off=me.re.off, name=me.n.get("name", ""),
            arrow=bool(me.n.get("isArrow")), target_usr="",
            base_begin=base.rb.off if (base is not None and base.rb and not implicit_this) else None,
            base_end=base.re.off if (base is not None and base.re and not implicit_this) else None,
            base_end_len=base.re.tok if (base is not None and base.re and not implicit_this) else 0,
            implicit_this=implicit_this,
            base_lvalue=(base is not None and base.n.get("valueCategory") == "lvalue"),
            macro=bool(node.rb.macro or me.re.macro or (node.re and node.re.macro)),
            tu=self.tu, n_args=len(args) - n_default, uses_default_args=n_default > 0)
        self.pending_calls.append((call, target))

    def _rtti(self, node: Node):
        if not self._app(node.rb):
            return
        types = []
        t = (node.n.get("type", {}) or {})
        types.append(t.get("desugaredQualType", t.get("qualType", "")))
        for c in node.children:
            ct = c.n.get("type", {}) or {}
            types.append(ct.get("desugaredQualType", ct.get("qualType", "")))
        self.res.rtti_types.extend(x for x in types if x)

    def finish(self):
        for call, target in self.pending_calls:
            usr = self.id2usr.get(target)
            if usr:
                call.target_usr = usr
                self.res.calls.append(call)


# =============================================================================
# streaming a translation unit
# =============================================================================
def _iter_chunks(stream):
    """Yield lists of lines, one per element of TranslationUnitDecl.inner."""
    started = False
    chunk: List[str] = []
    for line in stream:
        if not started:
            if line.rstrip("\n") == '  "inner": [':
                started = True
            continue
        s = line.rstrip("\n")
        if s == "    {":
            chunk = [line]
            continue
        if chunk:
            chunk.append(line)
            if s in ("    }", "    },"):
                yield chunk
                chunk = []


def _norm(path: str, directory: str) -> str:
    if not os.path.isabs(path):
        path = os.path.join(directory, path)
    return os.path.realpath(path)


def parse_tu(entry: dict, clang: str, app_dirs: List[str], extra: List[str]) -> TUResult:
    """Run clang on one TU and collect application facts (runs in a worker)."""
    sys.setrecursionlimit(1_000_000)
    threading.stack_size(512 * 1024 * 1024)
    box = {}
    t = threading.Thread(target=lambda: box.setdefault("r", _parse_tu(entry, clang, app_dirs, extra)))
    t.start()
    t.join()
    return box.get("r") or TUResult(tu=entry["file"], ok=False, error="parser thread failed")


def _parse_tu(entry, clang, app_dirs, extra) -> TUResult:
    tu = os.path.realpath(entry["file"])
    res = TUResult(tu=tu, ok=True)
    directory = entry["directory"]
    cache: Dict[str, bool] = {}

    def is_app(f: str) -> bool:
        if f not in cache:
            p = _norm(f, directory)
            cache[f] = any(p == d or p.startswith(d + os.sep) for d in app_dirs)
        return cache[f]

    cmd = clang_command(entry, clang, extra)
    try:
        proc = subprocess.Popen(cmd, cwd=directory, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, errors="surrogateescape")
    except OSError as e:
        return TUResult(tu=tu, ok=False, error=str(e))

    walker = Walker(tu, is_app, res)
    err_box = {}
    t = threading.Thread(target=lambda: err_box.setdefault("e", proc.stderr.read()))
    t.start()
    try:
        for chunk in _iter_chunks(proc.stdout):
            start_file = walker.st.file
            probe = LocState()
            probe.file = start_file
            seen = probe.scan_lines(chunk)
            if (start_file and is_app(start_file)) or any(is_app(f) for f in seen):
                text = "".join(chunk).rstrip().rstrip(",")
                walker.walk(json.loads(text))
            walker.st.file = probe.file
    except Exception as e:          # malformed output etc.
        proc.kill()
        t.join()
        return TUResult(tu=tu, ok=False, error=f"{type(e).__name__}: {e}")
    rc = proc.wait()
    t.join()
    if rc != 0:
        return TUResult(tu=tu, ok=False, error=(err_box.get("e") or "")[-2000:])
    walker.finish()

    # normalise file names
    for r in res.records:
        r.file = _norm(r.file, directory)
        r.key = f"{r.file}:{r.name_off}"
        for m in r.methods:
            m.file = _norm(m.file, directory)
            m.record = r.key
        if hasattr(r, "_access"):
            del r._access
    for d in res.defs:
        d.file = _norm(d.file, directory)
    for c in res.calls:
        c.file = _norm(c.file, directory)
    return res


# =============================================================================
# whole program
# =============================================================================
@dataclass
class Program:
    records: Dict[str, Record] = field(default_factory=dict)
    methods_by_usr: Dict[str, List[Method]] = field(default_factory=dict)
    defs_by_usr: Dict[str, List[OutOfLineDef]] = field(default_factory=dict)
    calls: Dict[Tuple[str, int], MemberCall] = field(default_factory=dict)
    rtti_types: Set[str] = field(default_factory=set)
    tus: List[str] = field(default_factory=list)
    failed: List[Tuple[str, str]] = field(default_factory=list)


def merge(results: List[TUResult]) -> Program:
    prog = Program()
    seen_defs: Set[Tuple[str, int]] = set()
    for r in results:
        prog.tus.append(r.tu)
        if not r.ok:
            prog.failed.append((r.tu, r.error))
            continue
        for rec in r.records:
            old = prog.records.get(rec.key)
            if old is None:
                prog.records[rec.key] = rec
            else:
                old.tus |= rec.tus
        for d in r.defs:
            k = (d.file, d.name_off)
            if k in seen_defs:
                continue
            seen_defs.add(k)
            prog.defs_by_usr.setdefault(d.usr, []).append(d)
        for c in r.calls:
            prog.calls.setdefault((c.file, c.name_off), c)
        prog.rtti_types.update(r.rtti_types)
    for rec in prog.records.values():
        for m in rec.methods:
            if m.usr:
                prog.methods_by_usr.setdefault(m.usr, []).append(m)
    return prog


def parse_program(entries: List[dict], clang: str, app_dirs: List[str], jobs: int,
                  extra: List[str], verbose: bool = False) -> Program:
    app_dirs = [os.path.realpath(d) for d in app_dirs]
    results: List[TUResult] = []
    if jobs <= 1:
        for i, e in enumerate(entries, 1):
            if verbose:
                print(f"  [{i}/{len(entries)}] {e['file']}", flush=True)
            results.append(parse_tu(e, clang, app_dirs, extra))
    else:
        with ProcessPoolExecutor(max_workers=jobs) as ex:
            futs = [ex.submit(parse_tu, e, clang, app_dirs, extra) for e in entries]
            for i, f in enumerate(futs, 1):
                results.append(f.result())
                if verbose:
                    print(f"  [{i}/{len(entries)}] {entries[i - 1]['file']}", flush=True)
    return merge(results)
