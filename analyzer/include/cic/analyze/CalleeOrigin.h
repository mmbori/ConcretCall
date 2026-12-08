//===- cic/analyze/CalleeOrigin.h - Source-level callee origin -*- C++ -*-===//
//
// (icstat)
//
// Maps an indirect call site back to source-level terms, so that the
// transformation phase (which works on source code, per function-pointer
// declaration) can use the analyzer's per-site target sets:
//
//   - the source function the call is written in (DWARF scope of the call,
//     which differs from the IR parent when the call was inlined),
//   - the source column of the call,
//   - the origin of the callee pointer: a formal parameter (with its
//     1-based source position), a struct/union member (struct and member
//     name recovered from DWARF by byte offset), or a global variable.
//
// This information is reported only; it never changes a target set.
//
//===----------------------------------------------------------------------===//
#pragma once

#include "cic/common/State.h"

#include <string>

namespace llvm {
class CallBase;
class Instruction;
} // namespace llvm

namespace cic {

/// Name of the source function containing I (innermost DWARF scope);
/// falls back to the IR function's DWARF name, then its IR name.
std::string sourceFunctionOf(const llvm::Instruction* I);

/// Source column of I, or 0 without a debug location.
unsigned sourceColumnOf(const llvm::Instruction* I);

/// Origin of the callee pointer of CB. Requires MOD to be set.
CalleeOrigin computeCalleeOrigin(const llvm::CallBase* CB);

} // namespace cic
