//===- cic/analyze/ProgramLoader.h - Load bitcode via SVF ------===//
//
// (icstat)
//
// Loads the whole-program bitcode through SVF, builds the SVFIR (PAG), and
// fills the module-level tables in common/State.h.
//
//===----------------------------------------------------------------------===//
#pragma once

#include "SVFIR/SVFIR.h"

namespace cic {

/// Phases 1-3: parse SVF options (including --svf pass-through options),
/// build the SVF module, and build the SVFIR. On success, MOD, FUNCS and
/// FUNC_BY_NAME are populated. Returns nullptr on failure.
SVF::SVFIR* loadProgram(const char* argv0, unsigned totalPhases = 6);

/// Set MODULE_HAS_CXX if the module defines any `_ZTV*` global, and report
/// the effective language mode.
void detectLanguage();

} // namespace cic
