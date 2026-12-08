//===- cic/classify/VCallRecovery.h - Stage 2 for vcalls --------===//
//
// (icstat_cxx)
//
// Empty virtual-call sites (paper Table 1):
//   PTS-Starved VCall       vtable present, empty receiver PTS(c):
//                           fall back to CHA(c) (SVF CHGraph)   -> recovered
//   Library Vtable          CHA knows the site but no in-scope target
//   VCall No CHA Info       CHA has no information for the site
//   VCall Slot Unresolved   the vtable slot index k(c) is unknown
//
//===----------------------------------------------------------------------===//
#pragma once

#include "cic/common/State.h"

namespace cic {

/// Try to recover targets of an empty virtual-call site; sets s.category.
/// Returns true if targets were added to s.recT.
bool recoverVCall(SiteRec& s);

} // namespace cic
