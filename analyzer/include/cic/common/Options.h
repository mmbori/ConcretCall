//===- cic/common/Options.h - Command-line options -------------*- C++ -*-===//
//
// (icstat)
//
// Command-line options of the analyzer. All options are parsed once in
// main() and then read through the global `OPT` object.
//
//===----------------------------------------------------------------------===//
#pragma once

#include <string>
#include <vector>

namespace cic {

/// How C++ virtual calls are detected (see analyze/CallSiteCollector).
enum class LangMode { Auto, C, Cpp };

struct Opts {
    std::string bc;                   // input whole-program bitcode
    std::string srcRoot;              // scope: source-path prefix
    std::string srcMatch;             // scope: source-path substring
    std::string outDir = ".";
    std::string tag = "app";          // output file prefix
    unsigned sliceDepth = 128;        // Stage 2 backward-slice depth limit
    unsigned maxIter = 8;             // Stage 2 fixpoint iteration limit
    bool typeFallback = false;        // Stage 2 type-based fallback
    bool keepVCall = false;           // also count sites detected as vcalls
    LangMode lang = LangMode::Auto;

    // Stage 1b precision filters
    bool sigFilter = true;            // B-2 signature compatibility
    bool fieldFilter = true;          // B-1 field store-set intersection
    bool strictFieldSafety = false;   // container address escaping to an
                                      // external function => unsafe

    // Options passed through to SVF (e.g. --svf -max-field-limit=1024)
    std::vector<std::string> svfArgs;

    // ---- C++ analyzer (icstat_cxx) ----
    bool cxxMode = false;             // set by the icstat_cxx driver
    bool doFptr = true;               // count function-pointer call sites
    bool doVcall = true;              // count virtual call sites
    bool chaIntersect = true;         // eq. (1) CHA(c) ∩ PTS(c) (done inside SVF)
    unsigned debugVCall = 0;          // dump PTS details of the first N vcalls
};

extern Opts OPT;

/// Print the usage message to stderr.
void printUsage(const char* prog);

/// Parse argv into OPT.
/// Returns true if the analysis should proceed. On false, `exitCode`
/// holds the process exit status (0 for --help, 1 for an error).
bool parseCommandLine(int argc, char** argv, int& exitCode);

/// icstat_cxx variants of the above (sets OPT.cxxMode).
void printUsageCxx(const char* prog);
bool parseCommandLineCxx(int argc, char** argv, int& exitCode);

/// Print the effective configuration to stderr.
void printConfig();

} // namespace cic
