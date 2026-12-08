//===- cic/reduce/Refine.h - Stage 1b driver -------------------*- C++ -*-===//
//
// icstat)
//
// Stage 1b: apply the enabled precision filters to every site, in order
//   B-2 signature compatibility  (if the set is non-empty)
//   B-1 field store-set intersection  (if more than one target remains)
// and initialise SiteRec::rawT and SiteRec::recT with the result.
// With --no-refine, rawT == svfT.
//
//===----------------------------------------------------------------------===//
#pragma once

namespace cic {

void applyPrecisionFilters();

} // namespace cic
