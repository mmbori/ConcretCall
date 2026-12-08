//===- cic/common/State.h - Shared analysis state --------------*- C++ -*-===//
//
// (icstat)
//
// Program-wide state shared by the three stages:
//   - the loaded LLVM module and its function table (filled by
//     analyze/ProgramLoader),
//   - the per-indirect-call-site records (filled by analyze/, refined by
//     reduce/, diagnosed by classify/).
//
//===----------------------------------------------------------------------===//
#pragma once

#include <cstddef>
#include <cstdint>
#include <map>
#include <set>
#include <string>
#include <vector>

namespace llvm {
class CallBase;
class Function;
class Module;
} // namespace llvm

namespace SVF {
class CallICFGNode;
} // namespace SVF

namespace cic {

/// Where the callee pointer of an indirect call is read from, expressed in
/// source-level terms (see analyze/CalleeOrigin). Used to join call sites
/// with the source-level function-pointer records of the transformation
/// phase.
struct CalleeOrigin {
    /// "param"  : a formal parameter of `func` (1-based source `index`)
    /// "field"  : a struct/union member `field` of a struct named in
    ///            `structNames` (tag name first, then typedef names)
    /// "global" : a global function-pointer variable `name`
    /// "other"  : anything else (PHI, select, call result, ...)
    std::string kind = "other";

    // param
    std::string func;
    unsigned index = 0;
    std::string name;                    // param or global name
    std::string indexFrom;               // "debug" | "ir"

    // field
    std::vector<std::string> structNames;
    std::string field;
    std::string container;               // store-index key, e.g. "%struct.ops"
    uint64_t offset = 0;
    bool offsetKnown = false;
};

/// One indirect call site and its target sets at each stage.
struct SiteRec {
    std::string id;                      // "<parent>#<n>"
    const llvm::CallBase* cb = nullptr;
    const llvm::Function* parent = nullptr;
    std::string loc;                     // "file:line"
    std::string kind = "fptr";           // "fptr" | "vcall"

    // Source-level mapping (does not affect any target set)
    std::string srcFunc;                 // function the call is written in
                                         // (differs from parent if inlined)
    unsigned col = 0;                    // source column of the call
    CalleeOrigin origin;

    std::set<std::string> svfT;          // Stage 1a : raw SVF (Andersen)
    std::set<std::string> rawT;          // Stage 1b : after precision filters
    std::set<std::string> recT;          // Stage 2  : after recovery

    /// Out-of-scope targets in the SVF points-to set (library functions
    /// such as `free`). Never part of svfT/rawT/recT; B-2 is applied when
    /// enabled. Reported so that the transformation does not lose them.
    std::set<std::string> externT;

    // ---- C++ virtual calls (icstat_cxx only) ----
    const SVF::CallICFGNode* icfgNode = nullptr;   // for the CHA fallback
    long vtableSlot = -1;                          // k(c)
    std::set<std::string> ptsTypes;                // PTS(c): vtable objects
    std::set<std::string> dynTypes;                // DynTypes(c)
    std::string staticType;                        // T_static(c), best effort
    bool chaApplied = false;                       // CHA(c) fallback used

    unsigned removedSig = 0;             // targets removed by B-2
    unsigned removedField = 0;           // targets removed by B-1
    bool fieldApplied = false;           // B-1 actually applied to this site

    std::string category;                // empty-set diagnosis (Stage 2)
    bool dead = false;                   // parent unreachable from main
    bool recovered = false;              // Stage 2 added targets
};

// ---- per-site records ----------------------------------------------------
extern std::vector<SiteRec> SITES;
extern std::map<const llvm::CallBase*, size_t> SITE_IDX;

// ---- module ---------------------------------------------------------------
extern const llvm::Module* MOD;
extern std::vector<const llvm::Function*> FUNCS;
extern std::map<std::string, const llvm::Function*> FUNC_BY_NAME;

// ---- derived flags ------------------------------------------------------
/// Set when --src-root/--src-match filtered out every function; the scope
/// filter is then disabled for the rest of the run (see common/Scope).
extern bool SCOPE_DISABLED;
/// Set when the module defines any `_ZTV*` global (see ProgramLoader).
extern bool MODULE_HAS_CXX;

} // namespace cic
