//===- cic/reduce/FieldFilter.h - B-1 field store-set filter ---*- C++ -*-===//
//
// (icstat)
//
// B-1: intersect a site's target set with the set of functions ever stored
// into the struct field (or global slot) the callee pointer is loaded from.
//
// The filter is applied only if ALL of the following hold; otherwise the
// target set is left unchanged:
//   - the callee is loaded directly from a field,
//   - the field offset is fully determined (no variable index),
//   - neither the slot nor its container is marked UNSAFE
//     (see analyze/StoreIndex),
//   - the intersection is non-empty and strictly smaller than the input.
//
//===----------------------------------------------------------------------===//
#pragma once

#include "cic/analyze/StoreIndex.h"

#include <set>
#include <string>
#include <vector>

namespace llvm {
class CallBase;
class DataLayout;
} // namespace llvm

namespace cic {

/// Field keys of the slot the callee pointer of CB is loaded from.
/// Returns false if any applicability condition (except the last one above)
/// is violated.
bool callTargetFieldKeys(const llvm::CallBase* CB, const llvm::DataLayout& DL,
                         std::vector<FieldKey>& keys);

/// Apply B-1 to `targets` in place. Returns true if the target set was
/// narrowed; `removed` receives the number of targets removed.
bool applyFieldFilter(const llvm::CallBase* CB, const llvm::DataLayout& DL,
                      std::set<std::string>& targets, unsigned& removed);

} // namespace cic
