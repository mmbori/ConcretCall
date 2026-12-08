//===- src/common/OptionsCxx.cpp - icstat_cxx command line ----------------===//

#include "cic/common/Options.h"

#include "llvm/Support/raw_ostream.h"

#include <cerrno>
#include <cstdlib>

using namespace llvm;

namespace cic {

void printUsageCxx(const char* p) {
    errs()
      << "usage: " << p << " <app.bc> [scope] [options]\n"
      << "  (the bitcode file must be the first argument)\n"
      << "\n[scope]\n"
      << "  --src-root <dir>       restrict to functions whose source path starts with <dir>\n"
      << "  --src-match <substr>   restrict to functions whose source path contains <substr>\n"
      << "\n[output]\n"
      << "  --out-dir <dir>        output directory (default .)\n"
      << "  --tag <name>           output file prefix (default app)\n"
      << "\n[call-site kind]\n"
      << "  --only-vcall           count C++ virtual calls only\n"
      << "  --only-fptr            count function-pointer calls only\n"
      << "\n[precision filters, Stage 1b]\n"
      << "  --no-sig-filter        disable B-2 signature filter (fptr sites)\n"
      << "  --no-field-filter      disable B-1 field store-set filter (fptr sites)\n"
      << "  --no-cha               no effect on targets (CHA ∩ PTS is done inside SVF)\n"
      << "  --strict-field-safety  mark containers whose address reaches an external function\n"
      << "  --no-refine            disable all of the above (paper baseline)\n"
      << "\n[recovery, Stage 2]\n"
      << "  --slice-depth <n>      backward-slice depth limit (default 128)\n"
      << "  --max-iter <n>         fixpoint iteration limit (default 8)\n"
      << "  --type-fallback        type-based fallback when Field Collapse fails\n"
      << "\n[diagnostics]\n"
      << "  --debug-vcall <n>      print vptr NodeIDs and points-to details of the first n vcalls\n"
      << "\n[SVF pass-through]\n"
      << "  --svf <opt>            pass <opt> to SVF (repeatable)\n"
      << "  --field-limit <n>      shorthand for --svf -max-field-limit=<n>\n"
      << "\n  -h, --help             show this message\n";
}

static bool parseUnsignedCxx(const std::string& opt, const std::string& v, unsigned& out) {
    if (v.empty()) {
        errs() << "[!] " << opt << " requires a numeric argument\n";
        return false;
    }
    char* end = nullptr;
    errno = 0;
    unsigned long n = std::strtoul(v.c_str(), &end, 10);
    if (errno != 0 || !end || *end != '\0' || v[0] == '-') {
        errs() << "[!] " << opt << ": invalid number '" << v << "'\n";
        return false;
    }
    out = (unsigned)n;
    return true;
}

bool parseCommandLineCxx(int argc, char** argv, int& exitCode) {
    OPT.cxxMode = true;
    exitCode = 1;
    if (argc < 2) { printUsageCxx(argv[0]); return false; }

    std::string first = argv[1];
    if (first == "-h" || first == "--help") {
        printUsageCxx(argv[0]);
        exitCode = 0;
        return false;
    }
    if (first.size() > 1 && first[0] == '-') {
        errs() << "[!] the first argument must be the input bitcode file\n";
        printUsageCxx(argv[0]);
        return false;
    }
    OPT.bc = first;

    for (int i = 2; i < argc; ++i) {
        std::string a = argv[i];
        bool missing = false;
        auto next = [&]() -> std::string {
            if (i + 1 < argc) return argv[++i];
            missing = true;
            return "";
        };
        auto needValue = [&](const std::string& v) {
            if (missing || v.empty()) {
                errs() << "[!] " << a << " requires an argument\n";
                return false;
            }
            return true;
        };

        if (a == "-h" || a == "--help") { printUsageCxx(argv[0]); exitCode = 0; return false; }
        else if (a == "--src-root")  { OPT.srcRoot  = next(); if (!needValue(OPT.srcRoot))  return false; }
        else if (a == "--src-match") { OPT.srcMatch = next(); if (!needValue(OPT.srcMatch)) return false; }
        else if (a == "--out-dir")   { OPT.outDir   = next(); if (!needValue(OPT.outDir))   return false; }
        else if (a == "--tag")       { OPT.tag      = next(); if (!needValue(OPT.tag))      return false; }
        else if (a == "--slice-depth") { if (!parseUnsignedCxx(a, next(), OPT.sliceDepth)) return false; }
        else if (a == "--max-iter")    { if (!parseUnsignedCxx(a, next(), OPT.maxIter))    return false; }
        else if (a == "--debug-vcall") { if (!parseUnsignedCxx(a, next(), OPT.debugVCall)) return false; }
        else if (a == "--type-fallback")       OPT.typeFallback = true;
        else if (a == "--only-vcall")          OPT.doFptr = false;
        else if (a == "--only-fptr")           OPT.doVcall = false;
        else if (a == "--no-sig-filter")       OPT.sigFilter = false;
        else if (a == "--no-field-filter")     OPT.fieldFilter = false;
        else if (a == "--no-cha")              OPT.chaIntersect = false;
        else if (a == "--strict-field-safety") OPT.strictFieldSafety = true;
        else if (a == "--no-refine") {
            OPT.sigFilter = false;
            OPT.fieldFilter = false;
            OPT.chaIntersect = false;
        }
        else if (a == "--svf") {
            std::string v = next();
            if (!needValue(v)) return false;
            OPT.svfArgs.push_back(v);
        }
        else if (a == "--field-limit") {
            unsigned n = 0;
            if (!parseUnsignedCxx(a, next(), n)) return false;
            OPT.svfArgs.push_back("-max-field-limit=" + std::to_string(n));
        }
        else {
            errs() << "[!] unknown option: " << a << "\n";
            printUsageCxx(argv[0]);
            return false;
        }
    }
    if (!OPT.srcRoot.empty() && OPT.srcRoot.back() != '/') OPT.srcRoot += '/';
    exitCode = 0;
    return true;
}

} // namespace cic
