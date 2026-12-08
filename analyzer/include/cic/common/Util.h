//===- cic/common/Util.h - Small helpers -----------------------*- C++ -*-===//
//
// (icstat)
//
//===----------------------------------------------------------------------===//
#pragma once

#include <string>

namespace llvm {
class Function;
class Instruction;
} // namespace llvm

namespace cic {

/// Escape a string for inclusion in a JSON string literal.
std::string jsonEsc(const std::string& s);

bool startsWith(const std::string& s, const std::string& p);

/// Absolute source path of F from its DISubprogram ("" if no debug info).
std::string funcFile(const llvm::Function* F);

/// "file:line" of I from its DebugLoc ("<funcFile>:0" if none).
std::string instLoc(const llvm::Instruction* I);

} // namespace cic
