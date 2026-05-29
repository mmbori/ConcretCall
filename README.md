# ConcretCall — Program-Analysis and Source-Transformation Pipeline

*Automated Attack Surface Reduction via Program Context Concretization*

This document describes the analysis-and-transformation pipeline that
realizes the program-context concretization of ConcretCall. The pipeline
takes the source code of a target program, a fixed set of compile-time
options, and a fixed runtime configuration, and rewrites every indirect
control transfer so that only the targets that remain reachable under the
given deployment context are retained — either as a single direct call or as
a selector-based direct-dispatch structure. C-style function-pointer indirect
calls and C++ virtual calls are treated uniformly, because both compile, at
the LLVM IR level, to an indirect invocation through an address loaded from
memory.

The pipeline is organized in two phases. The **analysis phase** computes, for
each indirect call site, a sound upper bound on its possible targets and a
per-site diagnosis; it is implemented by the `analyzer/` tool
(`classify_indirect_calls`). The **transformation phase** consumes the
analysis output and rewrites the source using Coccinelle semantic patches; it
is implemented by the staged scripts under `transform/`. The two phases are
connected through JSON artifacts, so the build system and downstream toolchain
of the target program remain unmodified.

> **Scope of this README.** This document covers the analysis stage and the
> Coccinelle-based transformation stages (Steps 5–7 of the legacy pipeline).
> The earlier preparation stages (typedef resolution, preprocessing,
> function-pointer map extraction, and declaration extraction; legacy Steps
> 1–4) are prerequisites that produce the JSON consumed by Step 5 and are not
> repeated here.

---

## 1. Methodology

### 1.1 Points-to analysis and call-site classification

Concretizing an indirect call requires a statically determined upper bound on
its possible call targets. Each translation unit is compiled with `-g -O1
-flto` and the resulting bitcode is merged into a whole-program module with
`llvm-link`; performing the analysis on the merged module avoids missing
cross-module function-pointer assignments and ensures that `#ifdef`-guarded
code has already been resolved. Over the merged module, the analyzer runs the
Andersen-style inclusion-based pointer analysis of SVF atop an interprocedural
memory-SSA form to compute, for each indirect call site *c*, the points-to set
*pts(v_target(c))* of the SSA value that supplies the call target. This set is
a sound over-approximation: every runtime callee of *c* is contained in it.

Each call site is classified by pattern-matching on the ABI-defined dispatch
sequence rather than by heuristics. Backward-tracing *v_target(c)* along
def-use edges, the site *c* is classified as a **virtual call** iff the trace
encounters (i) a load whose address is produced by a `getelementptr` on a
value loaded from the first word of an object, and (ii) a definition chain in
which the outer load's address ultimately derives from a global symbol
prefixed by `_ZTV`, `_ZTC`, or `_ZTT`, as mandated by the Itanium C++ ABI.
Otherwise, *c* is classified as an **ordinary indirect call**. The match is
realized through SVF's `cppUtil::isVirtualCallSite()`. For ordinary indirect
calls, the provisional target set is *Targets(c) = pts(v_target(c))*; for
virtual calls, the set consists of vtable symbols, resolved to methods as
described below.

### 1.2 Virtual-call target resolution

For a site classified as a virtual call, the points-to set consists of vtable
symbols rather than of target functions. Each vtable global symbol is
decomposed into a per-slot table `(vtable_symbol, slot_index) → target_function`
according to the Itanium ABI layout. For each polymorphic class, the analyzer
records its source declaration location (via the DWARF `DW_AT_decl_file`
attribute), its direct and indirect bases, and its associated vtable symbols.
On the reconstructed hierarchy, class hierarchy analysis (CHA) yields the
type-system bound *CHA(c) = Sub(T_static(c))*, where *T_static(c)* is the
static receiver type. Projecting the points-to set onto types gives *PTS(c) =
{class(V) | V ∈ pts(v_target(c))}*, and the dynamic-type set is defined as the
intersection

> *DynTypes(c) = CHA(c) ∩ PTS(c).*

The intersection is justified by the orthogonality of the two bounds — CHA
bounds the target set from the type-system perspective, points-to analysis
from the data-flow perspective — so soundness is preserved while precision
strictly improves. Looking up the invoked slot *k(c)* in the vtable of each *T
∈ DynTypes(c)* yields the resolved method set *Targets(c)*.

### 1.3 Sound target-set reduction

For every site, the provisional points-to target set is refined by the
composition

> *Targets_final(c) = Targets_PTA(c) ∩ TypeMatch(c) ∩ MLTA(c) ∩ CHA(c) ∩ R,*

where `TypeMatch` is first-layer type analysis (FLTA), `MLTA` is the optional
externally supplied multi-layer type-analysis result, `CHA` is applied only to
virtual sites, and *R* is the reachable-from-`main` set. Each stage can be
disabled from the command line, and the per-stage cardinalities are recorded
in the JSON output so that the contribution of each refinement is auditable.

### 1.4 Empty-site classification

Sites whose pre-reduction target set is empty are passed to a decision
procedure that assigns one of the following diagnoses. Category A is in-scope
(recoverable); Category B is out-of-scope; `UNDETERMINED` denotes a site for
which no verdict could be reached.

| Code      | Category | Meaning |
|-----------|----------|---------|
| `A1` | dead-or-cascade | target derives from a parameter of an unreachable function, or one reached only via still-unresolved indirect calls (marked *provisional* until a classifier fixpoint is reached) |
| `A2` | field-collapse | target loaded from a struct member that is written elsewhere in the bitcode; recovered field-precisely via TBAA path / byte-offset GEP / object key |
| `A3` | copy-or-cast | target flows through an unrecognized copy loop or an int↔ptr round-trip whose source is a function address taken in the bitcode |
| `A4` | virtual-vtable-present | C++ virtual call whose vtable is defined in the merged module; recoverable via CHA |
| `B1` | external-producer | the function pointer is produced inside external library code |
| `B2` | library-vtable | C++ virtual call on a library-owned class whose vtable is not in the bitcode |
| `B3` | dynamic | target originates from runtime input (I/O, environment, `dlsym`, JIT) |
| `Undefined` | undefined | the procedure could not reach a verdict, manual review is required |


The application/library boundary that separates `A-build` from `B2` is
determined by the `--app-dir` path prefixes supplied on the command line.

### 1.5 Source-level transformation

Given the specialized target sets, each indirect call is rewritten into a
`switch` statement on a scalar identifier whose case arms issue direct calls.
The rewrite is realized at the source level with Coccinelle semantic patches
parameterized by the analysis output, so the build system remains unchanged.
Both the C and C++ rewrites converge on the same dispatcher shape; the
post-transformation forward-edge attack surface is therefore uniform across C
and C++ targets.

For **C function-pointer calls**, three syntactic categories are rewritten:
the function-pointer-typed members and parameters, the assignments that
initialize them, and the call sites that dispatch through them. Each
function-pointer storage location is retyped to an integer signature field, an
enumeration in bijection with the target set is synthesized (reserving `0` as
an invalid identifier), each assignment of a function symbol is rewritten as
an enumerator assignment, and each call site becomes a `switch` whose `default`
arm invokes `invalidFunctionWasCalled()` and terminates with
`__builtin_unreachable()`. When `|Targets_spec(c)| = 1`, the dispatcher
degenerates to a single direct call. After compilation succeeds, the now-unused
function-pointer typedefs are removed with `clang-tidy`.

For **C++ virtual calls**, a single remaining target method is replaced with a
direct call; multiple remaining methods are replaced with an explicit selector
that dispatches over the surviving receiver types, again with a guarded
`default` arm. The scheme injects a scalar class identifier at the source
level, in the manner of NoVT, without compiler modification.

---

## 2. Repository layout

The project has just two top-level parts: the C++ **analyzer** and the Python
**transform** scripts.

```
ConcretCall/
├── README.md
├── analyzer/          # C++ analysis tool (Sections 1.1–1.4)
│   ├── include/cic/   # headers, mirroring src/
│   └── src/
│       ├── analyze/   # find & describe call sites, raw target sets
│       ├── reduce/    # FLTA / MLTA / CHA / R target-set reduction
│       └── classify/  # empty-site diagnosis + JSON output
└── transform/         # source-level rewrite scripts (Section 1.5)
    │
    ├── 5_add_func_signatures.py          # attach (return, params) signatures to the FP JSON
    │
    │   # --- C: structure-member function pointers (SFP) ---
    ├── 6_1_replace_sfp_decl2sig_cocci.py     # struct member       → int signature field
    ├── 6_2_replace_sfp_assignment_cocci.py   # member assignment   → enum value
    ├── 6_3_replace_sfp_callsite_cocci.py     # call site           → switch / direct call
    │
    │   # --- C: parameter function pointers (PFP) ---
    ├── 7_1_replace_pfp_arg2sig_cocci.py      # FP parameter        → int signature parameter
    ├── 7_2_replace_pfp_assignment_cocci.py   # FP argument at call → enum value
    ├── 7_3_replace_pfp_callsite_cocci.py     # in-body FP use       → switch / direct call
    │
    │   # --- C++: virtual calls ---
    ├── 8_cpp_vtable_signature.py             # categorize classes, inject __cid__, build CID enum
    └── 9_cpp_vcall_transform.py              # rewrite ctors, emit dispatchers, control vtable emission
```

The analyzer was originally a single 3,654-line file
(`classify_indirect_calls.cpp`). It is now grouped into three stage folders
that follow the pipeline itself — `analyze/`, `reduce/`, `classify/`. The
`transform/` scripts are numbered in execution order: Step 5 attaches
signatures, Steps 6–7 rewrite C function pointers, and Steps 8–9 rewrite C++
virtual calls.

---

## 3. Analysis phase

### 3.1 Build

The analyzer (`analyze/`, `reduce/`, `classify/`) compiles against an SVF
installation, which supplies the matching LLVM. Configure the build with the
`SVF_DIR` and `LLVM_DIR` cache variables pointing at that installation, then
compile the three stage folders plus the driver into a single
`classify_indirect_calls` executable. (This README documents the pipeline and
its interfaces; the build files are kept with the analyzer sources.)

### 3.2 Prepare the whole-program bitcode

```bash
# compile each TU with debug info, -O1, and LTO bitcode
clang -g -O1 -flto -c file1.c -o file1.bc
clang -g -O1 -flto -c file2.c -o file2.bc
# merge into a whole-program module
llvm-link file1.bc file2.bc -o program.bc
```

### 3.3 Run the classifier

```bash
./build/classify_indirect_calls program.bc \
    -o indirect_calls_classified.json \
    --module-name program \
    --app-dir /path/to/program/src \
    [--mlta-targets mlta.json] \
    [--disable-flta] [--disable-mlta] \
    [--disable-cha-intersect] [--disable-reach-filter]
```

| Flag | Effect |
|------|--------|
| `-o <file>` | output JSON path (default `indirect_calls_classified.json`) |
| `--module-name <name>` | canonical top-level JSON key |
| `--app-dir <prefix>` | path prefix marking application-owned code; repeatable |
| `--mlta-targets <file>` | optional externally computed MLTA target sets |
| `--disable-flta` / `--disable-mlta` / `--disable-cha-intersect` / `--disable-reach-filter` | turn off the corresponding reduction stage |

### 3.4 Analyzer output

The JSON document records, per module, a `pipeline_config`, a `summary` (with
per-stage total target-edge counts), and an `indirect_callsites` array. Each
call-site object reports its source location (with an inline-stack-aware
confidence field), the resolved `targets`, a `reduction` record holding the
per-stage cardinalities, and — for empty sites — a `diagnosis` object carrying
the category, scope, recoverability, evidence, recommended recovery action,
and any recovered targets. This JSON is the bridge to the transformation
phase.

> **Provisional `A1` verdicts.** `A1` (dead-or-cascade) verdicts depend on a
> single-pass reachability set and are flagged `provisional`. Downstream
> tooling must iterate the classifier to a fixpoint before eliminating
> `A1`-classified sites.

---

## 4. Transformation phase

The transformation phase consumes the function-pointer / virtual-call JSON
produced by the analyzer and rewrites the source in place. It covers two
target families:

- **C function pointers (Steps 5–7).** Structure-member function pointers
  (**SFP**) and parameter function pointers (**PFP**) are rewritten with
  Coccinelle semantic patches. Each family is rewritten in three sub-steps —
  declaration, assignment, and call site.
- **C++ virtual calls (Steps 8–9).** Polymorphic classes are rewritten with a
  source-level class-identifier injection scheme, in the manner of NoVT,
  redesigned to require no compiler modification.

After every sub-step the program is recompiled, so that any incomplete
concretization surfaces as a compilation error rather than as a silent miss.
Both families converge on the same dispatcher shape — a `switch` on a scalar
identifier whose case arms issue direct calls and whose `default` arm invokes
`invalidFunctionWasCalled()` followed by `__builtin_unreachable()` — so the
post-transformation forward-edge attack surface is uniform across C and C++.

### 4.1 Step 5 — Signature attachment (C)

Attach a `func_signature` = `(return_type, [param_types])` to every assigned
function in the FP JSON. Functions are grouped by signature; sites with
multiple signatures are surfaced for a manual selection.

```bash
python3 transform/5_add_func_signatures.py \
    --json        sfp_filled.json \
    --declarations ./definitions \
    -o            sfp_with_signature.json
```

The `--declarations` argument accepts either a directory of per-declaration
`.txt` files or a single file with one declaration per line.

### 4.2 Step 6 — Structure-member function pointers (SFP)

Apply the three sub-steps in order, recompiling after each:

```bash
# 6-1  retype FP members:  void (*code)(...)  →  int code_signature;
python3 transform/6_1_replace_sfp_decl2sig_cocci.py \
    --json sfp_with_signature.json -o sfp_decl.cocci
spatch --sp-file sfp_decl.cocci --dir <SRC> --in-place
#       recompile

# 6-2  retype FP assignments:  E->fp = func;  →  E->fp = fp_func_enum;
python3 transform/6_2_replace_sfp_assignment_cocci.py \
    --json sfp_with_signature.json -o sfp_assign.cocci
spatch --sp-file sfp_assign.cocci --dir <SRC> --in-place
#       recompile

# 6-3  rewrite call sites:  E->fp(args)  →  switch(E->fp_signature){ ... }
python3 transform/6_3_replace_sfp_callsite_cocci.py \
    --json sfp_with_signature.json -o sfp_callsite.cocci
spatch --sp-file sfp_callsite.cocci --dir <SRC> --in-place
#       recompile
```

The Step 6-3 SmPL rule matches both the pointer-dereference (`E->fp(...)`) and
direct-field (`(*E).fp(...)`) syntactic variants of the call site
simultaneously. The generated `switch` covers `return`, assignment, and
standalone call forms; its `default` arm calls `invalidFunctionWasCalled()`.

### 4.3 Step 7 — Parameter function pointers (PFP)

```bash
# 7-1  retype FP parameters:  void(*cb)(...)  →  int cb_signature
python3 transform/7_1_replace_pfp_arg2sig_cocci.py \
    --json pfp_with_signature.json -o pfp_arg2sig.cocci
spatch --sp-file pfp_arg2sig.cocci --dir <SRC> --in-place

# 7-2  rewrite FP arguments at call sites:  f(..., func)  →  f(..., cb_func_enum)
python3 transform/7_2_replace_pfp_assignment_cocci.py \
    --json pfp_with_signature.json -o pfp_assign.cocci
spatch --sp-file pfp_assign.cocci --dir <SRC> --in-place

# 7-3  rewrite in-body FP uses:  cb(args)  →  switch(cb_signature){ ... }
python3 transform/7_3_replace_pfp_callsite_cocci.py \
    --json pfp_with_signature.json -o pfp_callsite.cocci
spatch --sp-file pfp_callsite.cocci --dir <SRC> --in-place
#       recompile after all three sub-steps
```

Common options across the Step 6/7 generators:

| Flag | Effect |
|------|--------|
| `--json <file>` | resolved FP JSON (required) |
| `-o, --output <file>` | output `.cocci` path (required) |
| `--remove-list <file>` | functions to exclude from transformation |
| `--skip-unknown` | skip FPs whose `assigned_fn` contains `unknown` |
| `--no-skip-multi-sig` | also emit rules for multi-signature FPs |
| `-v, --verbose` | verbose diagnostics |

### 4.4 Step 8 — C++ vtable signature (class categorization and `__cid__` injection)

This step prepares each polymorphic class hierarchy for direct dispatch. It
consumes the virtual-call section of the analyzer JSON (the reconstructed class
hierarchy, the per-class source declaration path, and the specialized target
methods) and rewrites class and constructor definitions.

```bash
python3 transform/8_cpp_vtable_signature.py \
    --json   virtual_calls_resolved.json \
    --app-dir /path/to/program/src \
    -o       cpp_cid.patch
# apply the patch, then recompile
```

The step performs four actions:

1. **Class categorization.** Using the declaration path recovered by the
   analyzer against the `--app-dir` prefixes, every polymorphic class is
   partitioned into **Category I** (every direct and indirect base is
   application-owned), **Category II** (a boundary class that inherits from one
   or more external-library bases), or **Category III** (defined in an external
   library; immutable).
2. **Class-identifier enumeration.** A program-wide enumeration of class
   identifiers is synthesized, reserving `0` (`CID_INVALID`) as the
   never-assigned sentinel.
3. **Member injection.** A scalar member `int __cid__ = 0;` is injected via a
   default member initializer. For a Category I hierarchy it is injected into
   the root class; for a Category II hierarchy, into the lowest application-side
   class that inherits from the external base (the external base itself is left
   untouched). The default initializer guarantees the sentinel value `0` for any
   object not explicitly assigned an identifier.
4. **Constructor initializer rewriting.** The member-initializer list of each
   user-defined constructor is rewritten so that `__cid__` receives its class's
   identifier. Three sub-cases are handled mechanically: a constructor with no
   initializer list, one with an existing list, and a delegating constructor
   (which requires no change, since the target constructor sets the identifier).
   Copy and move constructors are left unchanged, as default copy semantics
   propagate the base's `__cid__`.

### 4.5 Step 9 — C++ virtual-call transform (dispatcher emission and vtable control)

This step replaces dynamic dispatch with direct dispatch keyed on `__cid__`,
specialized to the surviving target methods.

```bash
python3 transform/9_cpp_vcall_transform.py \
    --json virtual_calls_resolved.json \
    -o     cpp_vcall.patch
# apply the patch, then recompile
```

The step performs three actions:

1. **Dispatcher generation.** For each virtual call site *c* with specialized
   target set *Targets_spec(c)*, a dispatcher function is emitted that switches
   on `__cid__` and issues, in each case arm, a **qualified-name call** of the
   form `s->Circle::area()`. The C++ standard binds a qualified-name call to a
   virtual function statically, so the compiler emits a direct call rather than
   a vtable lookup. When *|Targets_spec(c)| = 1*, the dispatcher degenerates to
   a single direct call. The `default` arm aborts via `invalidFunctionWasCalled()`
   and `__builtin_unreachable()`.
2. **Call-site routing by delegation.** Rather than rewrite every call site,
   the body of each original virtual method is redefined to delegate to the
   dispatcher (e.g. `double Circle::area() const { return dispatch_Shape_area(this); }`).
   Existing call sites then route through the dispatcher without modification,
   which confines the rewriting surface to class and constructor definitions.
3. **Vtable-emission control.** For **Category I** hierarchies, the `virtual`
   qualifier is removed from the original declarations, so the compiler emits no
   vtable (no `_ZTV…` globals) and the vtable-hijacking vector is eliminated at
   its source. For **Category II** hierarchies, the `virtual` qualifier is
   retained to satisfy the external base's interface contract; each method is
   split into a non-virtual `_impl` helper while the virtual function becomes a
   thin shim that delegates to the dispatcher. The vtable is still emitted but is
   consulted only along external-library control-flow paths, which lie outside
   ConcretCall's scope.

### 4.6 Operational notes

- **Incremental application.** Apply one sub-step, recompile, and verify
  correctness (e.g., via the build's `-E` preprocessing) before proceeding.
  Step-by-step execution prevents cascading errors.
- **Manual decisions.** Complex syntactic constructs that Coccinelle's pattern
  matching does not cover — macros, ternary operators, loop conditions,
  function-argument call sites — require manual handling; the `py_fast` engine
  variant covers some of these cases without Coccinelle.
- **Semantic preservation.** The C rewrites are semantics-preserving by
  construction: because the target function-pointer typedefs are removed
  entirely, any missed function-pointer definition produces a compilation
  error rather than a silent behavioral change. The C++ rewrites are likewise
  conservative: the dispatcher is derived from a sound target set (vtable
  recovery ∩ points-to ∩ CHA, then configuration specialization), and the
  qualified-name calls it issues are statically bound by the C++ standard, so
  the transformed dispatch is valid as long as the surviving receiver types and
  target methods are correctly identified.

---

## 5. End-to-end summary

```
source (-g -O1 -flto)
        │  clang + llvm-link
        ▼
   program.bc ──► analyzer (analyze → reduce → classify) ──► resolved JSON
                                                                 │
                                                                 ▼
                                          transform/5_add_func_signatures.py
                                                                 │
        ┌────────────────────────────────────────────────────────┴───────────────────────────┐
        ▼ C function pointers (Steps 6–7)                          C++ virtual calls (Steps 8–9) ▼
   ┌────────────────┴────────────────┐                          8_cpp_vtable_signature
   ▼ SFP (Step 6)            PFP (Step 7) ▼                       (categorize, inject __cid__,
 6_1 → 6_2 → 6_3        7_1 → 7_2 → 7_3                            build CID enum)
 (recompile each)       (recompile)                                       │
   └────────────────┬────────────────┘                          9_cpp_vcall_transform
                    │                                            (dispatchers, delegate bodies,
                    │                                             vtable-emission control)
                    └─────────────────────────┬────────────────────────────┘
                                               ▼
                              clang-tidy (remove dead FP typedefs)
                                               ▼
                                        hardened program
```
