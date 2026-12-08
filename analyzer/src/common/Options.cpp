//===- src/common/Options.cpp - Command-line options ----------------------===//
//
// (icstat)
//
//===----------------------------------------------------------------------===//
#include "cic/common/Options.h"

#include "llvm/Support/raw_ostream.h"

#include <cerrno>
#include <cstdlib>

using namespace llvm;

namespace cic {

Opts OPT;

void printUsage(const char* p) {
    errs()
      << "usage: " << p << " <app.bc> [scope] [options]\n"
      << "  (the bitcode file must be the first argument)\n"
      << "\n[scope]\n"
      << "  --src-root <dir>       restrict to functions whose source path starts with <dir>\n"
      << "  --src-match <substr>   restrict to functions whose source path contains <substr>\n"
      << "                         (robust to symlinked build trees; overrides --src-root)\n"
      << "\n[output]\n"
      << "  --out-dir <dir>        output directory (default .)\n"
      << "  --tag <name>           output file prefix (default app)\n"
      << "\n[language]\n"
      << "  --lang c|cpp|auto      virtual-call detection mode\n"
      << "                         (default auto: C++ iff a _ZTV global exists)\n"
      << "  --keep-vcall           also keep sites detected as virtual calls\n"
      << "\n[precision filters, Stage 1b]\n"
      << "  --no-sig-filter        disable B-2 signature-compatibility filter\n"
      << "  --no-field-filter      disable B-1 field store-set intersection\n"
      << "  --strict-field-safety  mark a container unsafe when its address is\n"
      << "                         passed to an external function\n"
      << "  --no-refine            disable both filters (paper baseline)\n"
      << "\n[recovery, Stage 2]\n"
      << "  --slice-depth <n>      backward-slice depth limit (default 128)\n"
      << "  --max-iter <n>         fixpoint iteration limit (default 8)\n"
      << "  --type-fallback        type-based fallback when Field Collapse fails\n"
      << "\n[SVF pass-through]\n"
      << "  --svf <opt>            pass <opt> to SVF (repeatable)\n"
      << "                         e.g. --svf -max-field-limit=1024 --svf -model-arrays\n"
      << "  --field-limit <n>      shorthand for --svf -max-field-limit=<n>\n"
      << "                         (check exact option names with 'wpa --help')\n"
      << "\n  -h, --help             show this message\n";
}

static bool parseUnsigned(const std::string& opt, const std::string& v,
                          unsigned& out) {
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

bool parseCommandLine(int argc, char** argv, int& exitCode) {
    exitCode = 1;
    if (argc < 2) { printUsage(argv[0]); return false; }

    std::string first = argv[1];
    if (first == "-h" || first == "--help") {
        printUsage(argv[0]);
        exitCode = 0;
        return false;
    }
    if (first.size() > 1 && first[0] == '-') {
        errs() << "[!] the first argument must be the input bitcode file\n";
        printUsage(argv[0]);
        return false;
    }
    OPT.bc = first;

    for (int i = 2; i < argc; ++i) {
        std::string a = argv[i];

        // Fetch the value of an option that takes one.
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

        if (a == "-h" || a == "--help") {
            printUsage(argv[0]);
            exitCode = 0;
            return false;
        }
        else if (a == "--src-root")  { OPT.srcRoot  = next(); if (!needValue(OPT.srcRoot))  return false; }
        else if (a == "--src-match") { OPT.srcMatch = next(); if (!needValue(OPT.srcMatch)) return false; }
        else if (a == "--out-dir")   { OPT.outDir   = next(); if (!needValue(OPT.outDir))   return false; }
        else if (a == "--tag")       { OPT.tag      = next(); if (!needValue(OPT.tag))      return false; }
        else if (a == "--slice-depth") {
            if (!parseUnsigned(a, next(), OPT.sliceDepth)) return false;
        }
        else if (a == "--max-iter") {
            if (!parseUnsigned(a, next(), OPT.maxIter)) return false;
        }
        else if (a == "--type-fallback")       OPT.typeFallback = true;
        else if (a == "--keep-vcall")          OPT.keepVCall = true;
        else if (a == "--no-sig-filter")       OPT.sigFilter = false;
        else if (a == "--no-field-filter")     OPT.fieldFilter = false;
        else if (a == "--strict-field-safety") OPT.strictFieldSafety = true;
        else if (a == "--no-refine") {
            OPT.sigFilter = false;
            OPT.fieldFilter = false;
        }
        else if (a == "--svf") {
            std::string v = next();
            if (!needValue(v)) return false;
            OPT.svfArgs.push_back(v);
        }
        else if (a == "--field-limit") {
            unsigned n = 0;
            if (!parseUnsigned(a, next(), n)) return false;
            OPT.svfArgs.push_back("-max-field-limit=" + std::to_string(n));
        }
        else if (a == "--lang") {
            std::string v = next();
            if      (v == "c")    OPT.lang = LangMode::C;
            else if (v == "cpp")  OPT.lang = LangMode::Cpp;
            else if (v == "auto") OPT.lang = LangMode::Auto;
            else { errs() << "[!] --lang must be one of c|cpp|auto\n"; return false; }
        }
        else {
            errs() << "[!] unknown option: " << a << "\n";
            printUsage(argv[0]);
            return false;
        }
    }
    if (!OPT.srcRoot.empty() && OPT.srcRoot.back() != '/') OPT.srcRoot += '/';

    exitCode = 0;
    return true;
}

void printConfig() {
    errs() << (OPT.cxxMode ? "[i] icstat_cxx start\n" : "[i] icstat start\n")
           << "    bitcode  : " << OPT.bc << "\n"
           << "    src-root : " << OPT.srcRoot << "\n"
           << "    src-match: " << OPT.srcMatch << "\n"
           << "    out-dir  : " << OPT.outDir << "\n"
           << "    filters  : sig=" << (OPT.sigFilter ? "on" : "off")
           << " field=" << (OPT.fieldFilter ? "on" : "off")
           << " strict-field-safety=" << (OPT.strictFieldSafety ? "on" : "off");
    if (OPT.cxxMode)
        errs() << " cha=" << (OPT.chaIntersect ? "on" : "off")
               << "  sites=" << (OPT.doFptr ? "fptr " : "") << (OPT.doVcall ? "vcall" : "");
    errs() << "\n";
    for (auto& sa : OPT.svfArgs) errs() << "    svf arg  : " << sa << "\n";
    errs().flush();
}

} // namespace cic
