//===- cic/reduce/SignatureFilter.h - B-2 signature filter -----*- C++ -*-===//
//
// (icstat)
//
// B-2: drop targets whose signature cannot match the call site.
// Types are compared by category (void / pointer / integer / floating
// point), so pointer- or integer-width differences do not count as a
// mismatch. Variadic callees and call types are handled leniently.
//
//===----------------------------------------------------------------------===//
#pragma once

#include <set>
#include <string>

namespace llvm {
class CallBase;
class Function;
} // namespace llvm

namespace cic {

/// Could F be called from CB (argument count and type categories)?
bool sigCompatible(const llvm::CallBase* CB, const llvm::Function* F);

/// Apply B-2 to `targets` in place. If every target would be removed, the
/// filter is considered too aggressive for this site and `targets` is left
/// unchanged. Returns true if the filter was applied; `removed` receives
/// the number of targets removed (possibly 0).
bool applySignatureFilter(const llvm::CallBase* CB,
                          std::set<std::string>& targets,
                          unsigned& removed);

} // namespace cic
