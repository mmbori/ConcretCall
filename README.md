# ConcretCall

*Automated Attack Surface Reduction via Program Context Concretization*

This repository contains the reference implementation of ConcretCall:

- the **analysis phase** (`analyzer/`): `icstat` for C programs and
  `icstat_cxx` for C++ programs, whole-program analyzers that measure and
  recover the target sets of indirect calls (§1–§7 below);
- the **transformation phase** (`transform/`): source rewriting of C
  function-pointer calls (Coccinelle) and of C++ virtual calls (class-ID
  dispatch), documented in [`transform/README.md`](transform/README.md).

For every indirect call site in a merged LLVM bitcode module, `icstat`

1. computes the raw target set given by SVF's Andersen pointer analysis
   (**Stage 1a**),
2. narrows it with two conservative precision filters (**Stage 1b**), and
3. for sites whose target set is still empty, slices backwards to the origin of
   the function pointer. It recovers targets where it can and assigns every
   empty site a diagnostic category (**Stage 2**).

Each stage writes one JSON Lines file, so the contribution of each stage can be
checked site by site. Every site also records where its callee pointer comes
from in source terms (a struct member or a function parameter), so the
analyzer output can feed the transformation.

`icstat_cxx` runs the same stages on C++ programs and additionally resolves
**C++ virtual calls** (§2.5).

---

## 1. Pipeline

```
 program.bc
     │
     ▼
 ┌─ analyze/ ───────────────────────────────────────────────────────────┐
 │  ProgramLoader      load bitcode, build SVFIR (phases 1–3)           │
 │  StoreIndex         index every stored function address (phase 4)    │
 │  SVF Andersen       points-to analysis                  (phase 5)    │
 │  CallSiteCollector  Stage 1a: raw SVF target sets       (phase 6)    │──► <tag>.stage1_raw.jsonl
 └──────────────────────────────────────────────────────────────────────┘
     │
     ▼
 ┌─ reduce/ ────────────────────────────────────────────────────────────┐
 │  SignatureFilter    B-2  signature compatibility                     │
 │  FieldFilter        B-1  field store-set intersection                │
 │  Refine             Stage 1b driver                                  │──► <tag>.stage1b_refined.jsonl
 └──────────────────────────────────────────────────────────────────────┘
     │
     ▼
 ┌─ classify/ ──────────────────────────────────────────────────────────┐
 │  Reachability       call graph + reachable-from-main set             │
 │  BackwardSlice      origin slicing of empty sites                    │
 │  Recovery           Stage 2: recovery + diagnosis, to a fixpoint     │
 │  Report             JSONL + stdout summaries                         │──► <tag>.stage2_recovered.jsonl
 └──────────────────────────────────────────────────────────────────────┘
```

---

## 2. Methodology

### 2.1 Whole-program bitcode and scope

Each translation unit is compiled with `-g -O1 -flto` and the resulting
bitcode is merged into a single module with `llvm-link`. Analyzing the merged
module avoids missing function-pointer assignments that cross translation units,
and `#ifdef`-guarded code is already resolved for the chosen build
configuration.

Only the program's own code is analyzed. A defined function is **in scope**
when its DWARF source path matches `--src-root` (prefix) or `--src-match`
(substring). Functions under `/usr/` or `/opt/` are always out of scope when a
filter is given. Without a filter, every defined function is in scope. If
the filter matches no function at all, `icstat` prints the most frequent source
directories in the bitcode, disables the filter for that run, and continues.

Only in-scope call sites are reported, and only in-scope functions are counted
as targets.

### 2.2 Stage 1a — raw points-to targets

For every in-scope indirect call (inline assembly and intrinsics excluded) that
SVF records as an indirect call site, `icstat` collects the function objects in
the Andersen points-to set (`AndersenWaveDiff`) of the callee pointer. This is
the baseline target set, *T*<sub>SVF</sub>(c).

**C++ virtual calls in `icstat`.** When the module defines a `_ZTV*` global, or
when `--lang cpp` is given, call sites with the shape `obj->vptr[k]` are
detected heuristically: the callee is loaded from a pointer that is itself
loaded, and if that inner load reads a global directly, the global must be a
`_ZTV`/`_ZTC`/`_ZTT` symbol. These sites are excluded by default.
`--keep-vcall` keeps them with `"kind":"vcall"`. For C++ programs, use
`icstat_cxx` (§2.5), which resolves virtual calls properly.

### 2.3 Stage 1b — precision filters

Both filters are designed never to empty a non-empty set. If a filter would
remove every target of a site, it is not applied to that site.

**B-2 Signature compatibility.** A target is kept only if its parameter count
matches the call (for variadic functions, the callee must not need more
parameters than the call passes), and its return and parameter types match in
*category*: void, pointer, integer or floating point. Width differences do not
count as a mismatch.

**B-1 Field store-set intersection.** If the callee pointer is loaded directly
from a struct field or a global slot with a fully constant offset, the target
set is intersected with the set of functions ever stored into that slot.
Stored functions are collected by the **store index**:

| Index | Key → value |
|---|---|
| `STORE_IDX` | (container, byte offset) → functions stored there |
| `CONTAINER_IDX` | container → functions stored anywhere in it |
| `TYPE_IDX` | function type → address-taken functions of that type |

A *container* is a global (`@name`) or a named struct type (`%struct.name`).
The index covers dynamic `store`s of function addresses and the function
addresses inside static global initializers, including nested struct and array
tables.

Because B-1 trusts the index, it is skipped for any slot whose index may be
incomplete. Such slots are marked **unsafe**:

| Cause | Marked |
|---|---|
| destination of `memcpy` / `memmove` / `memset` | whole container |
| target of a whole-struct assignment (`s1 = s2`) | whole container |
| store of a pointer of unknown origin into the slot | that field |
| store whose offset is not constant | whole container |
| *(with `--strict-field-safety`)* address passed to an external function | whole container |

B-1 is also skipped if the intersection would be empty or would not remove
anything.

### 2.4 Stage 2 — empty target-set recovery and diagnosis

Every site whose target set is empty after Stage 1b is sliced backwards from
the callee operand. Each path of the slice ends in a *frontier*:

| Value reached | Action | Frontier |
|---|---|---|
| address of an in-scope function | add as target | `Resolved` |
| function declaration / out-of-scope function | stop | `ExternProducer` |
| PHI, `select` | follow every incoming value | — |
| cast, constant expression | follow the operand | — |
| `inttoptr` of a non-constant | stop | `RuntimeOrigin` |
| `load` | look up the store index: precise slot, then container | `LoadResolved` / `LoadResolvedCoarse` / `UnresolvedLoad` |
| call to a defined function | follow every returned value | `RetUnresolved` if none |
| call to a declaration / indirect call | stop | `ExternProducer` |
| formal parameter | follow the argument at every direct call site | `ArgUnresolved` if none, or if the function is unreachable |
| global variable | look up the store index | as for `load` |
| anything else, or depth > `--slice-depth` | stop | `Unknown` |

With `--type-fallback`, a `load` that misses the store index falls back to all
in-scope address-taken functions of the call-site type.

Recovered targets pass the same B-2 signature filter as Stage 1b. Each empty
site is then assigned the **first** matching category below:

| Category | Recovered | Meaning |
|---|:-:|---|
| `Upstream Cascade (dead)` | no | nothing was recovered and the enclosing function is unreachable from `main` / `_init` |
| `Field Collapse` | yes | targets found through a field-precise store-index slot (or the type fallback) |
| `Field Collapse (field-insensitive)` | yes | targets found only through the container-level index |
| `Copy-or-Cast` | yes | the slice reached function addresses directly through copies, casts, PHIs, returns or parameters |
| `Recovered` | yes | targets gained without any of the frontiers above (fallback label) |
| `Library Producer` | no | the pointer is produced by external or out-of-scope code |
| `Runtime Origin` | no | the pointer is built from a runtime integer (`inttoptr`) |
| `Upstream Cascade` | no | the pointer comes from a parameter or return value that is not yet resolved |
| `Field Collapse (unresolved)` | no | loaded from a slot that no indexed store writes |
| `Undetermined` | no | none of the above (unsupported value form or depth limit) |

**Fixpoint.** Recovered targets add call-graph edges, which can make more
functions reachable and turn dead verdicts into live ones. Stage 2 therefore
repeats: it rebuilds the call graph (direct edges plus current indirect
targets), recomputes the reachable set, and runs one recovery pass. It stops
when a pass recovers nothing or after `--max-iter` passes. `Library Producer`,
`Runtime Origin` and `Undetermined` are final and are not re-examined.

Code comments refer to the paper's pattern identifiers (`A-C1` … `A-C11`,
`D-C5`) and to §3.2.1 / Table 1 for the categories above.

### 2.5 C++ programs — `icstat_cxx`

`icstat_cxx` handles function-pointer calls exactly as `icstat` does
(Stages 1a, 1b and 2 above), and adds C++ virtual calls (paper §III-B):

- **Classification.** A site is a virtual call iff SVF's
  `CallICFGNode::isVirtualCall()` says so. This is the Itanium-ABI dispatch
  sequence recognised by SVF. No extra IR pattern matching is done.
- **Class hierarchy.** The analyzer builds SVF's `CHGraph`. It also
  decomposes every `_ZTV*` vtable into slots and address points, and reads
  the direct bases of every class from its RTTI (`_ZTI*`). From these it
  computes `Sub(T)`.
- **Stage 1a.** Targets come from `Andersen::getVFnsFromPts` on the
  points-to set of the vptr. Inside SVF this computes
  `DynTypes(c) = CHA(c) ∩ PTS(c)` (eq. (1)) and looks up slot `k(c)` in
  each vtable (eq. (2)).
- **Stage 1b.** B-1/B-2 apply to function-pointer sites only. For virtual
  calls the vtable slot plays the role of the field.
- **Stage 2.** An empty virtual-call site is not sliced. Instead it is
  classified as follows:

| Category | Recovered | Meaning |
|---|:-:|---|
| `PTS-Starved VCall` | yes | the vtable is in the bitcode but the receiver's PTS is empty; targets are taken from `CHA(c)` |
| `Library Vtable` | no | CHA knows the site, but every target is library-owned (or the CHA lookup failed although PTS was non-empty) |
| `VCall No CHA Info` | no | CHA has no information about the site |
| `VCall Slot Unresolved` | no | the vtable slot index is unknown |

Entry points for reachability are `main`, `_init` and every function in
`@llvm.global_ctors`.

At the end, `icstat_cxx` writes `<tag>.cxx_classes.json`, the per-class
input of the C++ transformation (§6.2).

---

## 3. Repository layout

```
ConcretCall/
├── README.md
├── analyzer/
│   ├── CMakeLists.txt
│   ├── include/cic/                  # headers, mirroring src/
│   │   ├── common/
│   │   │   ├── Options.h             # command-line options (OPT)
│   │   │   ├── State.h               # SiteRec, module tables, shared flags
│   │   │   ├── Scope.h               # --src-root / --src-match scope filter
│   │   │   └── Util.h                # JSON escaping, debug locations
│   │   ├── analyze/
│   │   │   ├── ProgramLoader.h       # SVF module / SVFIR construction
│   │   │   ├── StoreIndex.h          # store index + unsafe marks
│   │   │   ├── CalleeOrigin.h        # source-level origin of the callee pointer
│   │   │   ├── CallSiteCollector.h   # Stage 1a (icstat)
│   │   │   ├── CxxAbi.h              # vtables, RTTI hierarchy, SVF CHGraph (icstat_cxx)
│   │   │   └── CxxCallSiteCollector.h# Stage 1a for C++ (icstat_cxx)
│   │   ├── reduce/
│   │   │   ├── SignatureFilter.h     # B-2
│   │   │   ├── FieldFilter.h         # B-1
│   │   │   └── Refine.h              # Stage 1b driver
│   │   └── classify/
│   │       ├── Reachability.h        # call graph, reachable-from-main
│   │       ├── BackwardSlice.h       # frontiers, origin slicing
│   │       ├── Recovery.h            # Stage 2 fixpoint, categories
│   │       ├── VCallRecovery.h       # Stage 2 for virtual calls (icstat_cxx)
│   │       └── Report.h              # JSONL / summary / classes output
│   ├── src/
│   │   ├── main.cpp                  # icstat driver (C)
│   │   ├── main_cxx.cpp              # icstat_cxx driver (C++)
│   │   ├── common/                   # Options, OptionsCxx, Scope, State, Util
│   │   ├── analyze/                  # ProgramLoader, StoreIndex, CalleeOrigin,
│   │   │                             # CallSiteCollector, CxxAbi, CxxCallSiteCollector
│   │   ├── reduce/                   # SignatureFilter, FieldFilter, Refine
│   │   └── classify/                 # Reachability, BackwardSlice, Recovery,
│   │                                 # VCallRecovery, Report
│   └── examples/
│       └── fptr_demo.c               # small smoke-test program
└── transform/                        # source-level rewriting, see transform/README.md
    ├── fp_common.py                  # shared FP selection + enum naming
    ├── 1_resolve_fp_typedefs.py … 4_extract_fn_declarations.py
    ├── 3_1_merge_analyzer_targets.py # analyzer JSONL -> SFP/PFP records
    ├── 5_add_func_signatures.py
    ├── 5_1_generate_fp_enums.py      # enum header for the Step 6/7 rules
    ├── 6_*.py, 7_*.py                # Coccinelle rule generators (C)
    ├── cxx_ast.py, cxx_plan.py       # C++: Clang AST reader, planner
    ├── 8_cpp_vtable_signature.py, 9_cpp_vcall_transform.py   # C++ steps
    └── examples/cxx/                 # runnable C++ examples (run_example.sh)
```

All analyzer code is in the `cic` namespace. The two executables share one
static library (`cic_core`). C++-only behaviour is enabled by
`OPT.cxxMode`, so `icstat`'s output does not depend on it.

---

## 4. Build

### 4.1 Requirements

- [SVF](https://github.com/SVF-tools/SVF), built together with its LLVM and Z3.
  The code uses the SVF API that provides `FunObjVar`,
  `SVFIR::getIndirectCallsites()` and `LLVMModuleSet::getFunctionSet()`.
- The LLVM that SVF was built with. The `clang` / `llvm-link` used to produce
  the bitcode must have the **same LLVM version**.
- CMake ≥ 3.18 and a C++17 compiler.

| Component | Version used for the paper |
|---|---|
| SVF | 3.4 |
| LLVM / Clang | 21.1.0 |                
| OS | Ubuntu 22.04 LTS (x86-64) |

### 4.2 Compile

`SVF_DIR`, `LLVM_DIR` and `Z3_DIR` can be given as environment variables (as
exported by SVF's `build.sh`) or as CMake cache variables.

```bash
export SVF_DIR=/path/to/SVF
export LLVM_DIR=/path/to/llvm          # LLVM root used by SVF
export Z3_DIR=/path/to/z3              # only for a source-tree SVF build

cmake -S analyzer -B analyzer/build -DCMAKE_BUILD_TYPE=Release
cmake --build analyzer/build -j
# -> analyzer/build/icstat, analyzer/build/icstat_cxx
```

The build uses SVF's exported CMake package (`SVF::SvfLLVM`, `SVF::SvfCore`)
when it is available. Otherwise it falls back to a source-tree build in
`$SVF_DIR/Release-build` (override with `-DSVF_BUILD_DIR=...`).

---

## 5. Usage

### 5.1 Prepare the whole-program bitcode

```bash
# compile each TU with debug info, -O1 and LTO bitcode
clang -g -O1 -flto -c file1.c -o file1.bc
clang -g -O1 -flto -c file2.c -o file2.bc
# merge into one module
llvm-link file1.bc file2.bc -o program.bc
```

For projects with their own build system, build with
`CC=clang CFLAGS="-g -O1 -flto"` and `llvm-link` the resulting object files
(with `-flto`, they are bitcode), or extract the bitcode with a wrapper such as
[gllvm](https://github.com/SRI-CSL/gllvm) (`get-bc`). Debug info (`-g`) is
required for the scope filter and for source locations.

### 5.2 Run

```bash
analyzer/build/icstat program.bc \
    --src-root /path/to/program/src \
    --out-dir out --tag program \
    > out/program.summary.txt
```

The input bitcode must be the **first** argument. Progress and diagnostics go
to stderr; the per-stage summaries go to stdout.

| Option | Default | Effect |
|---|---|---|
| **Scope** | | |
| `--src-root <dir>` | — | analyze functions whose source path starts with `<dir>` |
| `--src-match <substr>` | — | analyze functions whose source path contains `<substr>` (works with symlinked build trees; takes precedence over `--src-root`) |
| **Output** | | |
| `--out-dir <dir>` | `.` | output directory (must exist) |
| `--tag <name>` | `app` | output file prefix |
| **Language** | | |
| `--lang c\|cpp\|auto` | `auto` | virtual-call detection; `auto` = C++ iff a `_ZTV*` global exists |
| `--keep-vcall` | off | keep sites detected as virtual calls |
| **Stage 1b** | | |
| `--no-sig-filter` | — | disable B-2 (also for recovered targets) |
| `--no-field-filter` | — | disable B-1 |
| `--no-refine` | — | disable both filters |
| `--strict-field-safety` | off | mark containers whose address reaches an external function as unsafe |
| **Stage 2** | | |
| `--slice-depth <n>` | `128` | backward-slice depth limit |
| `--max-iter <n>` | `8` | fixpoint iteration limit |
| `--type-fallback` | off | type-based fallback when the store index has no match |
| **SVF** | | |
| `--svf <opt>` | — | pass `<opt>` to SVF; repeatable, e.g. `--svf -max-field-limit=1024` |
| `--field-limit <n>` | — | shorthand for `--svf -max-field-limit=<n>` |
| `-h`, `--help` | | show usage |

SVF option names vary between SVF versions; check them with `wpa --help`.

**`icstat_cxx`** takes the same scope, output, Stage 1b/2 and SVF options,
except `--lang`/`--keep-vcall`, plus:

| Option | Effect |
|---|---|
| `--only-vcall` / `--only-fptr` | count only virtual calls / only function-pointer calls |
| `--no-cha` | kept for compatibility: targets do not change (see §7) |
| `--no-refine` | disable B-1, B-2 and `--no-cha` together (paper baseline) |
| `--debug-vcall <n>` | print the vptr node and points-to details of the first `n` virtual calls |

```bash
analyzer/build/icstat_cxx program.bc --src-root /path/to/program/src \
    --out-dir out --tag program
```

Build C++ programs with RTTI (the default). Without `_ZTI` structures
there is no class hierarchy.

### 5.3 Example

```bash
cd analyzer/examples
clang -g -O1 -flto -c fptr_demo.c -o fptr_demo.bc
mkdir -p out
../build/icstat fptr_demo.bc --out-dir out --tag demo
```

---

## 6. Output

### 6.1 Summary (stdout)

For each stage `icstat` prints the number of sites, the total number of
targets, the number of sites with |T| = 0, 1 and > 1, the mean |T| over
non-empty sites, and a |T| histogram. At the end it prints the number of sites
per Stage 2 category.

### 6.2 JSON Lines files

| File | Target set | Written |
|---|---|---|
| `<tag>.stage1_raw.jsonl` | Stage 1a (raw SVF) | always |
| `<tag>.stage1b_refined.jsonl` | Stage 1b | when at least one filter is enabled |
| `<tag>.stage2_recovered.jsonl` | Stage 2 | always |

Each line describes one call site:

```json
{"stage":"recovered","site_id":"with_fd#0","func":"with_fd",
 "loc":"/path/fptr_demo.c:41","kind":"fptr",
 "src_func":"with_fd","col":14,
 "origin":{"kind":"field","struct_names":["ops"],"field":"open",
           "container":"%struct.ops","offset":0},
 "n_targets":2,"n_targets_svf":2,"n_targets_filtered":2,
 "removed_by_signature":0,"removed_by_field":0,"field_filter_applied":false,
 "n_targets_raw":2,"recovered":false,"dead":false,"category":"",
 "extern_targets":[],"targets":["file_open","sock_open"]}
```
*(Illustrative values. Run the example to see the actual output.)*

| Field | Meaning |
|---|---|
| `stage` | `raw`, `refined` or `recovered` |
| `site_id` | `<enclosing function>#<n>`, where `n` counts the function's sites in instruction order |
| `func`, `loc` | enclosing function, `file:line` (`:0` if no debug location) |
| `kind` | `fptr` or `vcall` |
| `src_func`, `col` | source function the call is written in (from DWARF; differs from `func` when the call was inlined) and its column |
| `origin` | where the callee pointer is read from, in source terms (see below) |
| `extern_targets` | out-of-scope functions in the SVF points-to set (e.g. `free`); never counted in any `n_targets*`, B-2 applied when enabled |
| `n_targets` | size of this file's target set |
| `n_targets_svf`, `n_targets_filtered` | sizes after Stage 1a and Stage 1b |
| `removed_by_signature`, `removed_by_field` | targets removed by B-2 / B-1 |
| `field_filter_applied` | B-1 narrowed this site |
| `targets` | target function names of this file's stage |
| *Stage 2 file only:* | |
| `n_targets_raw` | same as `n_targets_filtered` |
| `recovered` | Stage 2 added targets |
| `dead` | enclosing function unreachable from `main` / `_init` |
| `category` | Stage 2 category (§2.4); empty for sites that were not empty after Stage 1b |

**`icstat_cxx`, virtual-call sites** carry these additional fields:

| Field | Meaning |
|---|---|
| `vtable_slot` | slot index `k(c)` (−1 if unknown) |
| `static_type` | `T_static(c)` when the receiver is `this` of a member function, else empty |
| `cha_applied` | targets came from the `PTS-Starved VCall` CHA fallback |
| `n_pts_types`, `n_dyn_types`, `dyn_types` | vtable objects in the vptr's points-to set |

On C++ runs the summaries are printed for all sites and again per kind
(`[fptr]`, `[vcall]`).

**`<tag>.cxx_classes.json`** (`icstat_cxx`) has one entry per class known from
a vtable or RTTI:

```json
{"reachability_known": true, "classes": [
 {"key": "N3geo6CircleE", "name": "geo::Circle",
  "decl_file": "/src/shape.h", "decl_line": 26,
  "vtable": "_ZTVN3geo6CircleE", "vtable_defined": true,
  "bases": ["N3geo5ShapeE"], "constructed": true,
  "ctor_functions": ["_ZN3geo6CircleC2Ed"]}]}
```

- `name`, `decl_file` and `decl_line` come from DWARF (the composite type
  whose identifier is `_ZTS<key>`). Classes in an anonymous namespace are
  named `(anonymous namespace)::…`.
- `bases` come from RTTI.
- `constructed` is true if a constructor or destructor of the class is
  reachable from the entry points.

Step 8 of the transformation uses this file to check that its plan is
complete and, optionally, to prune classes that are never constructed.

`origin` takes one of these forms:

| `kind` | Fields | Meaning |
|---|---|---|
| `param` | `func`, `index`, `name`, `index_from` | formal parameter `index` (1-based, source order) of `func`. `index_from` is `debug` when taken from the parameter's DWARF variable, `ir` when derived from the IR position (hidden `sret` discounted) |
| `field` | `struct_names`, `field`, `container`, `offset` | member `field` of the struct/union named in `struct_names` (tag first, then typedefs), found from DWARF by byte offset. Empty names when the IR carries no struct type and no global base |
| `global` | `name` | a global function-pointer variable |
| `other` | — | PHI, `select`, call result, … |

These fields only describe sites; they do not change any target set, so the
summaries and `n_targets*` are the same as without them.

### 6.3 Reproducing the paper's numbers

- The Stage 1a summary is the raw-SVF baseline (paper Table 3).
- `--no-refine` reproduces the configuration without precision filters. Stage 2
  then starts from the raw SVF sets, and recovered targets are not
  signature-filtered either.
- The Stage 2 category breakdown corresponds to the empty-set taxonomy of
  §3.2.1 / Table 1.
