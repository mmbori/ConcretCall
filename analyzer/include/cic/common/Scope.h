//===- cic/common/Scope.h - Application scope ------------------*- C++ -*-===//
//
// (icstat)
//
// Decides which defined functions belong to the program itself (as opposed
// to bundled or system library code), based on --src-root / --src-match and
// the DWARF source path of each function.
//
//===----------------------------------------------------------------------===//
#pragma once

namespace llvm {
class Function;
} // namespace llvm

namespace cic {

/// Is F a defined, non-intrinsic function belonging to the program's own
/// code? Functions under /usr/ or /opt/ are always out of scope when a scope
/// filter is active.
bool inScope(const llvm::Function* F);

/// Print scope statistics and the most frequent source directories.
/// If the scope filter matches no function at all, it is disabled for this
/// run (SCOPE_DISABLED) and a hint is printed.
void reportScope();

} // namespace cic
