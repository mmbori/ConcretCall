//===- cic/classify/BackwardSlice.h - Target-origin slicing ----*- C++ -*-===//
//
// (icstat)
//
// Backward slicing from the callee operand of an empty site towards the
// places its value can come from. Every path ends in a *frontier*; reached
// function addresses are collected as recovered targets.
//
//   value form                    action                     frontier
//   ---------------------------   ------------------------   -----------------
//   function address (in scope)   add as target              Resolved
//   function decl / out of scope  stop                       ExternProducer
//   PHI / select                  follow every operand       -
//   cast / constant expr          follow operand             -
//   inttoptr of non-constant      stop                       RuntimeOrigin
//   load                          look up StoreIndex         LoadResolved /
//                                                            LoadResolvedCoarse /
//                                                            UnresolvedLoad
//   call to defined function      follow every return value  RetUnresolved if none
//   call to decl / indirect       stop                       ExternProducer
//   formal argument               follow direct callers      ArgUnresolved if none
//   global variable               look up StoreIndex         as for load
//   anything else / depth limit   stop                       Unknown
//
//===----------------------------------------------------------------------===//
#pragma once

#include <set>

namespace llvm {
class DataLayout;
class Function;
class FunctionType;
class Value;
} // namespace llvm

namespace cic {

enum class Frontier {
    Resolved,            // reached an in-scope function address
    LoadResolved,        // load matched a precise (container, offset) slot
    LoadResolvedCoarse,  // load matched only a container (field-insensitive)
    UnresolvedLoad,      // load with no matching store
    ArgUnresolved,       // parameter without direct callers / in dead code
    RetUnresolved,       // callee without a returned value
    ExternProducer,      // value produced by library / external code
    RuntimeOrigin,       // value built from a runtime integer
    Unknown              // unsupported form or depth limit reached
};

struct SliceResult {
    std::set<const llvm::Function*> targets;
    std::set<Frontier> frontiers;
};

/// Slice backwards from V. `siteFTy` is the call-site function type, used
/// only by --type-fallback. `visited` must be fresh per site.
void backwardSlice(const llvm::Value* V, const llvm::DataLayout& DL,
                   llvm::FunctionType* siteFTy,
                   std::set<const llvm::Value*>& visited, unsigned depth,
                   SliceResult& R);

} // namespace cic
