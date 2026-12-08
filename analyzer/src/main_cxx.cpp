//===- src/main_cxx.cpp - icstat_cxx driver -------------------------------===//
//
// Analyzer for C++ programs: function-pointer calls as in icstat, plus C++
// virtual calls (paper §III-B, eqs. (1)-(2), Table 1).
//
// Pipeline:
//   analyze/   phases 1-3  load bitcode, build SVFIR            (ProgramLoader)
//              phase 4     SVF CHGraph, vtables, RTTI hierarchy (CxxAbi)
//              phase 5     function-address store index         (StoreIndex)
//              phase 6     Andersen points-to analysis          (SVF)
//              phase 7     Stage 1a                             (CxxCallSiteCollector)
//   reduce/                Stage 1b: B-2/B-1 on fptr sites      (Refine)
//   classify/              Stage 2 : recovery + diagnosis, vcall fallback to CHA
//                          JSONL / summaries / cxx_classes.json (Report)
//
//===----------------------------------------------------------------------===//
#include "cic/analyze/CxxAbi.h"
#include "cic/analyze/CxxCallSiteCollector.h"
#include "cic/analyze/ProgramLoader.h"
#include "cic/analyze/StoreIndex.h"
#include "cic/classify/Recovery.h"
#include "cic/classify/Report.h"
#include "cic/common/Options.h"
#include "cic/common/Scope.h"
#include "cic/reduce/Refine.h"

#include "WPA/Andersen.h"

#include "llvm/Support/raw_ostream.h"

#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <string>

using namespace llvm;
using namespace cic;

static bool preflightChecks() {
    {
        std::ifstream f(OPT.bc, std::ios::binary | std::ios::ate);
        if (!f) { errs() << "[!] cannot open bitcode: " << OPT.bc << "\n"; return false; }
        errs() << "    bc size  : " << (long long)f.tellg() << " bytes\n";
    }
    {
        std::string probe = OPT.outDir + "/.icstat_write_test";
        std::ofstream t(probe);
        if (!t) { errs() << "[!] cannot write to out-dir: " << OPT.outDir << "\n"; return false; }
        t.close();
        std::remove(probe.c_str());
    }
    return true;
}

static std::string outPath(const char* suffix) {
    return OPT.outDir + "/" + OPT.tag + suffix;
}

int main(int argc, char** argv) {
    int rc = 0;
    if (!parseCommandLineCxx(argc, argv, rc)) return rc;

    printConfig();
    if (!preflightChecks()) return 1;

    // ---- analyze: phases 1-3 ----
    SVF::SVFIR* pag = loadProgram(argv[0], 7);
    if (!pag) return 1;
    reportScope();

    // ---- analyze: phase 4 (C++ ABI) ----
    errs() << "[i] phase 4/7 : vtable + CHA\n"; errs().flush();
    buildSvfCHG(pag);
    buildVTableIndex();
    buildCHA();
    if (VTABLES.empty())
        errs() << "[!] no _ZTV globals: is this a C++ program, built without -fno-rtti?\n";

    // ---- analyze: phase 5 ----
    errs() << "[i] phase 5/7 : store/safety index\n"; errs().flush();
    buildStoreIndex();

    // ---- analyze: phase 6 ----
    errs() << "[i] phase 6/7 : Andersen points-to\n"; errs().flush();
    SVF::AndersenBase* ander = SVF::AndersenWaveDiff::createAndersenWaveDiff(pag);

    // ---- analyze: phase 7 = Stage 1a ----
    errs() << "[i] phase 7/7 : collecting targets\n"; errs().flush();
    collectRawTargetsCxx(pag, ander);

    // ---- reduce: Stage 1b ----
    applyPrecisionFilters();

    printSummary("Stage 1a : raw SVF+vtable  <- paper Table 3 baseline", Which::Svf);
    dumpJSONL(outPath(".stage1_raw.jsonl"), Which::Svf, "raw");

    if (OPT.sigFilter || OPT.fieldFilter || OPT.chaIntersect) {
        printSummary("Stage 1b : after precision filters", Which::Raw);
        dumpJSONL(outPath(".stage1b_refined.jsonl"), Which::Raw, "refined");
    }

    // ---- classify: Stage 2 ----
    runRecovery();

    printSummary("Stage 2 : after target recovery", Which::Rec);
    dumpJSONL(outPath(".stage2_recovered.jsonl"), Which::Rec, "recovered");
    printCategoryBreakdown();

    // ---- input for the C++ transformation (Step 8) ----
    dumpClassesJSON(outPath(".cxx_classes.json"));

    outs().flush();
    errs().flush();
    std::fflush(nullptr);
    std::_Exit(0);
}
