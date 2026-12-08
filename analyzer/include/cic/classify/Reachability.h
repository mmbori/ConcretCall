//===- cic/classify/Reachability.h - Call graph & reachability -*- C++ -*-===//
//
// (icstat)
//
// A call graph over defined functions, optionally including the indirect
// edges currently known for each site (SiteRec::recT), and the set of
// functions reachable from `main` / `_init`. Rebuilt in every Stage 2
// iteration so that newly recovered edges can make more code reachable.
//
//===----------------------------------------------------------------------===//
#pragma once

#include <map>
#include <set>

namespace llvm {
class Function;
} // namespace llvm

namespace cic {

extern std::map<const llvm::Function*, std::set<const llvm::Function*>> CG;
/// Empty if the module has neither `main` nor `_init`; dead-code detection
/// is then disabled.
extern std::set<const llvm::Function*> REACHABLE;

void buildCallGraph(bool includeIndirect);
void computeReachable();

} // namespace cic
