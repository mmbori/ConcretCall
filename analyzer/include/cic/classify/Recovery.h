//===- cic/classify/Recovery.h - Stage 2 -----------------------*- C++ -*-===//
//
// (icstat)
//
// Stage 2: Empty target-set recovery and diagnosis (paper §3.2.1, Table 1).
//
// Every site whose target set is still empty is backward-sliced
// (classify/BackwardSlice). Recovered targets pass the same B-2 signature
// filter as Stage 1b. The site is then assigned a category from the slice
// frontiers. Because recovered targets add call-graph edges, which can make
// further code reachable, the procedure iterates to a fixpoint (bounded by
// --max-iter).
//
//===----------------------------------------------------------------------===//
#pragma once

#include "cic/classify/BackwardSlice.h"

#include <string>

namespace cic {

/// Map slice frontiers to a category name.
std::string categorize(const SliceResult& R, bool dead, bool gained);

/// One recovery pass over all empty sites. Returns the number of sites that
/// gained at least one target.
unsigned recoverPass();

/// Run recoverPass() to a fixpoint, rebuilding the call graph and the
/// reachable set before each pass. Sites that remain empty without a
/// category are labelled "Undetermined".
void runRecovery();

} // namespace cic
