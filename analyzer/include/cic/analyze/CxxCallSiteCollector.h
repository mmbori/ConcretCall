//===- cic/analyze/CxxCallSiteCollector.h - Stage 1a (C++) ------===//
//
// (icstat_cxx)
//
// Stage 1a for C++ programs. Each indirect call site is classified with
// SVF's own virtual-call detection (CallICFGNode::isVirtualCall):
//   - virtual calls: targets from Andersen::getVFnsFromPts on the vptr's
//     points-to set, which performs CHA(c) ∩ PTS(c) (eq. (1)) and the
//     slot lookup (eq. (2)) inside SVF;
//   - function-pointer calls: the same raw points-to targets as icstat.
//
//===----------------------------------------------------------------------===//
#pragma once

#include "SVFIR/SVFIR.h"
#include "WPA/Andersen.h"

namespace cic {

void collectRawTargetsCxx(SVF::SVFIR* pag, SVF::AndersenBase* ander);

} // namespace cic
