//===- cic/classify/Report.h - Output --------------------------*- C++ -*-===//
//
// (icstat)
//
// Per-stage JSONL dumps (one JSON object per site) and stdout summaries.
//
//===----------------------------------------------------------------------===//
#pragma once

#include <string>

namespace cic {

/// Which target set of a SiteRec to report.
enum class Which { Svf, Raw, Rec };

/// Write one JSON object per site to `path`. Recovery-specific fields
/// (recovered / dead / category) are emitted only for Which::Rec.
void dumpJSONL(const std::string& path, Which w, const char* stageName);

/// Print |T| statistics and the |T| histogram for one stage to stdout.
void printSummary(const char* label, Which w);

/// Print the number of sites per Stage 2 category to stdout.
void printCategoryBreakdown();

/// icstat_cxx: per-class facts for the C++ transformation (Step 8):
/// name and declaration (DWARF), vtable, direct bases (RTTI), and whether a
/// constructor/destructor of the class is reachable from main.
void dumpClassesJSON(const std::string& path);

} // namespace cic
