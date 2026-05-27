# ConcretCall
Automated Attack Surface Reduction via Program Context Concretization

# ConcreteCall

**ConcreteCall** is a methodology and tool for automated transformation of indirect call sites in C programs.

## Overview

ConcreteCall transforms function pointer (FP) calls into signature-based dispatches by:
- Resolving typedef function pointers
- Parsing structure member FPs (SFP) and parameter FPs (PFP)
- Extracting and classifying assigned functions by signature
- Transforming FP declarations, assignments, and call sites

## Workflow

### 1. Typedef Resolution
Resolve all typedef function pointers to simplify parsing.
```bash
# Recompile after this step
```

### 2. Extract Compilation Database
Generate `compile_commands.json`:
- **Make**: `bear -- make`
- **CMake**: add `-DCMAKE_EXPORT_COMPILE_COMMANDS=ON`

### 3. Parse Function Pointers
Extract SFPs (structure member FPs) and PFPs (parameter FPs) from preprocessed sources.

### 4. Extract Function Definitions
Extract definitions for all assigned functions. FPs with unknown definitions are excluded from transformation.

### 5. Signature Classification
Classify assigned functions by signature. If multiple signatures exist, user selects which to use.

### 6. SFP Transformation
Transform structure member function pointers (recompile after each sub-step):
1. Replace FP members with `int FP_signature`
2. Transform FP assignments to signature assignments
3. Replace FP calls with signature-based dispatch

### 7. PFP Transformation
Transform parameter function pointers (recompile after all sub-steps):
1. Replace FP parameters with `int fp_signature`
2. Update call sites to pass signatures
3. Replace FP calls with signature-based dispatch

## Important Notes

- **Incremental approach recommended**: Verify program correctness at each step using your build options (e.g., `-E` flag)
- **User interaction required**: Complex cases (macros, ternary operators, loop conditions) require manual decision
- **Error prevention**: Step-by-step execution prevents cascading errors in program transformation

---

## Transformation Variants (Choose One)

ConcreteCall provides two transformation engines depending on your priority:

### 1) Python-only Engine (Fast Path)
- **Directory:** `pipelines/py_fast/`
- **Best for:** large codebases, rapid iterations, quick experimentation
- **Key idea:** performs parsing + rewriting purely in Python, minimizing external tool overhead
- **Trade-off:** may require more manual handling for macro-heavy or syntactically complex constructs

### 2) Python + Coccinelle Engine (Robust Path)
- **Directory:** `pipelines/py_coccinelle_robust/`
- **Best for:** stable, semantics-preserving transformations in production-grade projects
- **Key idea:** uses Python for analysis/planning and Coccinelle for syntax-aware patching
- **Trade-off:** slower than the Python-only path due to patch generation and multi-pass rewriting

