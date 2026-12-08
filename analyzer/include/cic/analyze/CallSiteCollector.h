//===- cic/analyze/CallSiteCollector.h - Stage 1a --------------*- C++ -*-===//
//
// (icstat)
//
// Stage 1a: enumerate the in-scope indirect call sites of the module and
// record, for each, the raw target set given by SVF's Andersen analysis
// (SiteRec::svfT).
//
//===----------------------------------------------------------------------===//
#pragma once

#include "SVFIR/SVFIR.h"
#include "WPA/Andersen.h"

namespace llvm {
class CallBase;
} // namespace llvm

namespace cic {

/// Heuristic C++ virtual-call detector: the callee is loaded from
/// (a GEP on) a pointer that is itself loaded, i.e. `obj->vptr[k]`.
/// If the inner load reads a global directly, the global must be a
/// `_ZTV`/`_ZTC`/`_ZTT` symbol. Always false in C mode, and in auto mode
/// when the module has no `_ZTV` globals.
bool looksLikeVCall(const llvm::CallBase* CB);

/// Populate SITES / SITE_IDX with Stage 1a (raw SVF) targets.
/// Sites detected as virtual calls are skipped unless --keep-vcall.
void collectRawTargets(SVF::SVFIR* pag, SVF::AndersenBase* ander);

} // namespace cic
