# ConcretCall — Transformation Phase

Two families of scripts:

- **C function pointers** — Steps 1–7 (§1–§4), Coccinelle-based.
- **C++ virtual calls** — Steps 8–9 (§5), Clang-AST-based class-ID dispatch.

## C function pointers

These scripts rewrite C function-pointer calls into direct dispatch:

- Each function-pointer **struct member** (SFP) or **parameter** (PFP) is
  retyped to an `int <fp>_signature`.
- Each assignment of a function becomes an assignment of an enum value.
- Each call through the pointer becomes a `switch` over that value, with one
  direct call per possible target and a `default` arm that calls
  `invalidFunctionWasCalled()`. An FP with a single target becomes a plain
  direct call.

The rewriting is done with Coccinelle semantic patches generated from JSON.
The target sets come from a source-level extractor (Step 3), optionally
merged with the analyzer's per-call-site results (Step 3-1).

Requirements: Python ≥ 3.9, [Coccinelle](https://coccinelle.gitlabpages.inria.fr/website/) (`spatch`), Clang.

---

## 1. Pipeline

```
 source tree
   │ 1  1_resolve_fp_typedefs.py        inline function-pointer typedefs
   │ 2  2_compiler_preprocessing.py     compile_commands.json -> .i files
   │ 3  3_fp_map_extracter.py           .i -> pfp_resolved.json, sfp_resolved.json
   │ 3-1 3_1_merge_analyzer_targets.py  + icstat JSONL -> *_merged.json, skip_fp_list.txt
   │ 4  4_extract_fn_declarations.py    target functions -> definitions/*.txt
   │ 5  5_add_func_signatures.py        group targets by signature
   │ 5-1 5_1_generate_fp_enums.py       enum header (fp_enums.h)
   │ 6  6_1 → 6_2 → 6_3                 SFP: member, assignments, call sites
   │ 7  7_1 → 7_2 → 7_3                 PFP: parameter, arguments, uses
   ▼
 hardened source  (recompile after every sub-step)
```

Step 3-1 is optional. Without it, feed `pfp_resolved.json` /
`sfp_resolved.json` and `all_assigned_functions.txt` from Step 3 directly
to Steps 4 and 5.

---

## 2. Step 3-1: using the analyzer's results

The analyzer (`analyzer/`, `icstat`) reports one JSON line per IR call
site. The extractor reports one record per FP declaration. Step 3-1 joins the
two and writes records in the extractor's schema, so Steps 4–7 do not need
to know where the targets came from.

```bash
python3 transform/3_1_merge_analyzer_targets.py \
    --sites out/app.stage2_recovered.jsonl \
    --pfp pfp_resolved.json --sfp sfp_resolved.json \
    --out-dir merged/ [--policy union] [--path-map /build/src=/home/me/src]
```

Use the analyzer's `stage2_recovered.jsonl`. It holds the Stage 1b sets
of non-empty sites, the recovered sets of empty sites, and every category.
Only JSONL input is accepted.

**Mapping a site to a record.** The analyzer's `origin` field is used
first:
- A `param` origin maps to PFP `(src_func, index)`.
- A `field` origin maps to SFP `(struct, field)`.

If `origin` cannot decide, Step 3-1 reads the call at `loc`/`col` in the
source (`p->fp(`, `p.fp(`, `fp(`, `(*fp)(`). This happens when a call was
inlined into another function, or when the IR has no struct types. Use
`--path-map` if the sources moved since the bitcode was built.

Further rules:
- IR sites that come from the same source call are unioned.
- Function names are normalised: `foo.12` and `foo.llvm.3` become `foo`.
- If the analyzer identifies a member of a struct the extractor missed
  (for example a field name shared by two structs), a new SFP record is
  created (`"synthesized": true`). `--no-synthesize` turns this off.
- A site that matches several records is added to all of them and listed
  under `ambiguous_sites`, so every switch stays a superset.

**Policies** for records that have mapped sites:

| `--policy` | `assigned_fn` | |
|---|---|---|
| `union` (default) | extractor ∪ analyzer ∪ extern | safest: adds targets the textual extractor misses (copies, ternaries, wrappers) |
| `analyzer` | analyzer ∪ extern (+ extractor's NULL/0) | drops targets the extractor attributed to the wrong struct |
| `intersect` | extractor ∩ (analyzer ∪ extern) (+ NULL/0) | experimental |

Records without mapped sites keep the extractor's set. Under every policy, a
target missing from a call-site switch stops the program at run time (the
`default` arm), whereas a missing assignment rewrite shows up as a compile
error. Choose the policy accordingly.

**Outputs** (in `--out-dir`):

| File | Use |
|---|---|
| `pfp_merged.json`, `sfp_merged.json` | input of Step 5 (extra fields: `extractor_targets`, `analyzer_targets`, `analyzer_sites`, `transformable`, `synthesized`) |
| `all_assigned_functions.txt` | input of Step 4 |
| `extern_functions.txt` | library functions the analyzer added (e.g. `free`); give their declarations to Step 5 |
| `skip_fp_list.txt` | `--skip-fp-list` for Steps 5-1, 6, 7: FPs with a live call site whose targets are unknown (analyzer categories *Library Producer*, *Runtime Origin*, *Upstream Cascade*, *Undetermined*, *Field Collapse (unresolved)*) |
| `merge_report.json` | summary, unmapped and ambiguous sites, per-record differences |

---

## 3. Steps 4–7

### Shared options

Steps 5-1, 6_x and 7_x select FPs and name enum values through
`fp_common.py`. **Give all of them the same options**. Otherwise a member
can be retyped without its call sites being rewritten, or a rule can use an
enum value the header does not define.

| Option | Effect |
|---|---|
| `--skip-fp-list <file>` | leave these FPs untouched: lines `sfp:<struct>::<fp>` / `pfp:<fn>::<fp>` |
| `--remove-list <file>` | exclude these functions from every target set (default `remove_fn_list.txt` if present) |
| `--no-skip-multi-sig` | also transform FPs whose targets have several signatures |
| `--skip-unknown` | skip FPs that have targets without a known signature |
| `--enum-scheme scoped\|legacy\|global` | enum names (5-1, 6_2, 6_3, 7_2, 7_3): `scoped` = `<struct or fn>_<fp>_<func>` (default); `legacy` = `<fp>_<func>`; `global` = `FID_<func>` |
| `--typed auto\|always\|never` | (6_2, 6_3) match `E` in `E->fp` / `E.fp` by struct type; `auto` = only for field names that several structs share |

The `unknown` group of Step 5 (targets without a declaration) is not counted
as a signature. An FP with one real signature plus some unknown targets is
therefore not "multi-signature".

### Commands

```bash
# 4  declarations of every target (needs spatch)
python3 transform/4_extract_fn_declarations.py --txt merged/all_assigned_functions.txt -o decl.cocci
spatch --sp-file decl.cocci --dir <SRC> --in-place          # -> definitions/*.txt

# 5  signatures; --declarations is repeatable, earlier sources win
python3 transform/5_add_func_signatures.py --json merged/sfp_merged.json \
    --declarations definitions --declarations extern_declarations.txt -o sfp_sig.json
python3 transform/5_add_func_signatures.py --json merged/pfp_merged.json \
    --declarations definitions --declarations extern_declarations.txt -o pfp_sig.json

# 5-1 enum header (same selection options as below)
OPTS="--skip-fp-list merged/skip_fp_list.txt --enum-scheme scoped"
python3 transform/5_1_generate_fp_enums.py --sfp sfp_sig.json --pfp pfp_sig.json $OPTS -o fp_enums.h
#     make it visible to every TU, e.g.  CFLAGS += -include /abs/path/fp_enums.h

# 6  SFP
python3 transform/6_1_replace_sfp_decl2sig_cocci.py   --json sfp_sig.json $OPTS -o sfp_decl.cocci
python3 transform/6_2_replace_sfp_assignment_cocci.py --json sfp_sig.json $OPTS -o sfp_assign.cocci
python3 transform/6_3_replace_sfp_callsite_cocci.py   --json sfp_sig.json $OPTS -o sfp_callsite.cocci
for c in sfp_decl sfp_assign sfp_callsite; do
    spatch --sp-file $c.cocci --dir <SRC> --in-place --include-headers   # then recompile
done

# 7  PFP
python3 transform/7_1_replace_pfp_arg2sig_cocci.py    --json pfp_sig.json $OPTS -o pfp_arg2sig.cocci
python3 transform/7_2_replace_pfp_assignment_cocci.py --json pfp_sig.json $OPTS -o pfp_assign.cocci
python3 transform/7_3_replace_pfp_callsite_cocci.py   --json pfp_sig.json $OPTS -o pfp_callsite.cocci
```

`extern_declarations.txt` holds one prototype per line for the functions in
`merged/extern_functions.txt`, for example `void free(void *ptr);`.

### What the rules produce

| Step | Before | After |
|---|---|---|
| 6_1 | `void (*close)(int);` in `struct ops` | `int close_signature;` |
| 6_2 | `o->close = file_close;` | `o->close_signature = ops_close_file_close;` |
| 6_3 | `o->close(fd);` | `switch (o->close_signature) { case ops_close_file_close: file_close(fd); break; … default: invalidFunctionWasCalled(); break; }` |
| 7_1 | `void with_fd(…, void (*cb)(int))` | `void with_fd(…, int cb_signature)` |
| 7_2 | `with_fd(o, p, log_fd)` | `with_fd(o, p, with_fd_cb_log_fd)` |
| 7_3 | `cb(fd);` | `switch (cb_signature) { case with_fd_cb_log_fd: log_fd(fd); break; … }` |

In `fp_enums.h`, the values for `NULL` and `0` are `0`, the same as the
never-assigned sentinel `CC_FP_INVALID`. Every other value is unique and
non-zero.

---

## 4. Limitations

- **Not covered by the rules:** designated initializers (`.fp = func,`),
  calls inside `if`/`while` conditions, ternaries, calls used as arguments,
  and PFP values stored into struct members (`E->f = fp`). These need manual
  handling. The compile step after each sub-step exposes the ones that
  were missed.
- **Typed matching** (`--typed`) only works where Coccinelle can infer the
  type of `E`. Run `spatch` with `--include-headers` (or `--all-includes`).
- **Values passed between FPs.** With `scoped` or `legacy` enums, each FP
  has its own values. A value passed from one FP parameter to another
  (7_3), or from a parameter into a member, is then not one of the
  receiver's case labels. Use `--enum-scheme global` when values flow
  between FPs.
- **Static functions with the same name** in different files map to the
  same source name after normalisation. Check `renamed_functions` in
  `merge_report.json`.
- Step 4 removes `static` from every target function, so that switch arms
  in other files can call them.

---

## 5. C++ virtual calls (Steps 8–9)

This follows paper §III-E2: class-ID dispatch in the manner of NoVT, done in
the source code. No compiler is modified.

### 5.1 What the transformation produces

For the hierarchy `Shape ← Circle, Square ← Cube` (category I, see below):

```cpp
class Shape : public ::cc_cid_holder, public ::cc_cid_tag<Shape, CID_geo__Shape, 0> {
public:
  virtual ~Shape();                                         // destructors stay virtual
  double area() const { return ::geo::Shape::cc_dispatch_area_0(this); }   // shim
  std::string name_impl() const { return "shape"; }         // original body
  std::string name() const { return ::geo::Shape::cc_dispatch_name_1(this); }
  ...
public:  /* ConcretCall: dispatch entry points */
  static auto cc_dispatch_area_0(const geo::Shape* cc_self) -> double;
  static auto cc_case_area_0_0(const geo::Shape* cc_self) -> double;
  ...
};
class Circle : public Shape, public ::cc_cid_tag<Circle, CID_geo__Circle, CID_geo__Shape> {
  double area_impl() const;                                 // was: double area() const override;
  double area() const { return ::geo::Shape::cc_dispatch_area_0(this); }
  friend class ::geo::Shape;
};

// end of Shape's home translation unit
auto geo::Shape::cc_dispatch_area_0(const geo::Shape* cc_self) -> double {
  switch (cc_self->__cid__) {
  case CID_geo__Circle:  return ::geo::Shape::cc_case_area_0_0(cc_self);
  case CID_geo__Square:  return ::geo::Shape::cc_case_area_0_1(cc_self);
  ...
  default: invalidFunctionWasCalled();
  }
}
// end of Circle's home translation unit
auto geo::Shape::cc_case_area_0_0(const geo::Shape* cc_self) -> double {
  return static_cast<const ::geo::Circle*>(cc_self)->::geo::Circle::area_impl();
}
```

**Class IDs.** The root of each hierarchy inherits `cc_cid_holder`, which
holds `int __cid__`. Every class `C` inherits `cc_cid_tag<C, CID_C, CID_parent>`
as its *last* base:

- Bases are built in declaration order, so the tag of the most-derived class
  runs last and leaves `__cid__ = CID_C`.
- The tag also runs in implicitly-defined copy constructors.
- Assignment leaves the ID unchanged.
- When the object is destroyed, the tag restores the parent's ID.

`__cid__` therefore follows the dynamic type exactly as the vptr does. This
includes virtual calls made inside constructors and destructors, which
reach the class whose constructor or destructor is running. No constructor
needs editing.

**Methods.** For each virtual method `m` introduced by class `D`:

- Every declaration of `m` in `D` and its subclasses is renamed to `m_impl`
  (non-virtual, same access, same body).
- A shim `m` with the original signature and default arguments forwards to
  `D::cc_dispatch_m(this, …)`.
- The dispatcher switches on `__cid__`. Each case calls a static
  `D::cc_case_m_j`, defined at the end of class `j`'s home translation unit
  (where `j` is complete), which calls `j::m_impl` with a qualified, static
  call.
- The case for a class that inherits `m` calls the inherited
  implementation. The case for a class whose `m` is pure is absent, so it
  reaches `invalidFunctionWasCalled()`, as a pure virtual call aborts.
- With a single implementation, the dispatcher calls it directly.
- Covariant returns are cast back in the shim.
- Qualified calls such as `Base::m(...)` become `Base::m_impl(...)`, which
  keeps their static binding.

**Categories.**

| | Hierarchy | Virtual functions after Step 9 |
|---|---|---|
| I | every polymorphic base is an application class | `virtual`/`override` removed from transformed methods. Application calls are direct calls. Only destructors keep `virtual`. |
| II | derives from a library class | shims stay `virtual`/`override` so that the library can call in. Application calls whose static receiver type is an application class are routed straight to the dispatcher. |
| – | unsupported (below) | left unchanged and reported |

Destructors are never devirtualized, since `delete` through a base pointer
needs them. A class with a virtual destructor therefore keeps a vtable that
holds only destructor slots.

### 5.2 Commands

```bash
# optional: analyzer facts (completeness check, pruning)
analyzer/build/icstat_cxx program.bc --src-root /path/to/src --out-dir out --tag program

# Step 8: parse all C++ TUs, plan, class-ID bases
python3 transform/8_cpp_vtable_signature.py -p build/compile_commands.json \
    --app-dir /path/to/src --work-dir cxx_work \
    [--classes out/program.cxx_classes.json] [--prune-unconstructed]
cd /path/to && patch -p1 < cxx_work/cpp_cid.patch          # or pass --apply
#   rebuild: behaviour is unchanged after Step 8

# Step 9: dispatchers, shims, devirtualization
python3 transform/9_cpp_vcall_transform.py --work-dir cxx_work
patch -p1 < cxx_work/cpp_vcall.patch                        # or pass --apply
#   rebuild and run the test suite
```

The generated header `cxx_work/concretcall_cxx.h` is included at the top of
every changed file by absolute path (use `--include-as` to change the text).
It defines `invalidFunctionWasCalled()` as an inline function that traps.
Define `CONCRETCALL_EXTERNAL_INVALID_FUNCTION` to supply your own instead
(declared `extern "C" [[noreturn]]`). C++11 or later is required.

| Step 8 option | Effect |
|---|---|
| `-p <compile_commands.json>` | every C++ TU is parsed with `clang++ -Xclang -ast-dump=json` (output is streamed; system headers are skipped) |
| `--app-dir <dir>` | application sources (repeatable); everything else is library |
| `--classes <tag>.cxx_classes.json` | analyzer facts. Step 8 **fails** if the analyzer knows a class that derives from a transformed class but is missing from the plan, because such a class would get the wrong ID |
| `--prune-unconstructed` | drop dispatcher cases of classes whose constructors and destructors the analyzer found unreachable (program-context specialization). Off by default: it is only as sound as the analyzer's reachability |
| `--nonpolymorphic-base <regex>` | library bases known to be non-polymorphic (`std::enable_shared_from_this`, `boost::noncopyable` are built in). Unknown library bases are assumed polymorphic, which selects category II |
| `--no-route-calls` | category II: leave application calls on the virtual shim |
| `--allow-parse-errors` | continue when a TU fails to parse (classes defined there would be missed) |
| `--clang`, `--clang-arg`, `-j`, `--tu-filter` | how Clang is run |

`cxx_work/plan.json` records every edit (as original byte offsets), the
hierarchy report (classes, methods, cases, unsupported reasons) and the
checksums of the original files. Step 9 refuses to run if a file changed
since Step 8.

### 5.3 What is left unchanged

The planner skips whole hierarchies, or single methods, that it cannot
rewrite safely, and lists them with the reason:

- class templates, their specializations, and classes deriving from them;
  local classes; classes declared through macros;
- multiple polymorphic bases, or virtual inheritance anywhere in the
  hierarchy (a class with two polymorphic bases blocks both hierarchies);
- hierarchies with `constexpr` constructors, and category-I hierarchies
  used with `dynamic_cast`/`typeid` whose root has no virtual destructor
  (they would stop being polymorphic);
- operators, ref-qualified, `volatile` or variadic methods, trailing return
  types, and declarations or definitions inside macro expansions.

### 5.4 Known limits

- **Completeness.** Every class deriving from a transformed class must be
  parsed, so `compile_commands.json` must contain every TU. Pass `--classes`
  to have the analyzer cross-check this.
- **Slicing copies.** Copy-constructing a base object from a derived one
  through an *implicitly declared* copy constructor (`Base b = derived;`)
  copies the derived class's ID.
- `cc_cid_tag` writes the ID through a CRTP cast, also from its destructor.
  This is the usual CRTP pattern; it works with GCC and Clang.
- **Home TUs.** Generated definitions are appended to one translation unit
  per class: the one with the class's out-of-line member definitions, else
  the first TU that includes it. If a project links that TU into only some
  of its binaries, move the generated block (marked `ConcretCall: generated
  definitions`) to a TU that every binary links.
- Application calls are routed (category II) only when it is clearly safe:
  no default arguments are used, the return types match, and the receiver
  is a simple lvalue or pointer expression.

### 5.5 Example and validation

`examples/cxx/run_example.sh` runs the whole flow on a small program in a
scratch copy: original build → Step 8 → build → Step 9 → build. After each
step it compares the program's output with the original and counts the
indirect calls left in the IR.

```bash
transform/examples/cxx/run_example.sh shapes   # two hierarchies, one library-derived
transform/examples/cxx/run_example.sh edge     # corner cases + hierarchies left unchanged
```

Two test projects with several TUs were transformed, rebuilt with Clang 18
and run. They cover:

- pure virtuals, including one with a body;
- covariant `clone()`;
- overrides with different default arguments;
- private (NVI) and protected virtuals;
- qualified base calls;
- inherited constructors;
- virtual calls inside constructors and destructors;
- a base with a user copy constructor and a derived class with an implicit one;
- polymorphic assignment;
- overloaded virtuals with name hiding;
- `final`, `noexcept`, array, function-pointer and unnamed parameters;
- a header-only hierarchy used from two TUs;
- a class in an anonymous namespace;
- a library-derived hierarchy.

After Step 8, and again after Step 9, the output was identical to the
original program. In the first project, the indirect calls in the IR went
from 21 to 7. The 7 left are destructor calls and the library's own vtable
calls.
