//===- src/main.cpp - icstat driver ---------------------------------------===//
//
// (icstat)
//
// Pipeline:
//   analyze/   phases 1-3  load bitcode, build SVFIR         (ProgramLoader)
//              phase 4     function-address store index      (StoreIndex)
//              phase 5     Andersen points-to analysis       (SVF)
//              phase 6     Stage 1a: raw SVF target sets     (CallSiteCollector)
//   reduce/                Stage 1b: precision filters B-2/B-1 (Refine)
//   classify/              Stage 2 : empty-set recovery + diagnosis (Recovery)
//                          JSONL / summary output            (Report)
//
//===----------------------------------------------------------------------===//
#include "cic/analyze/CallSiteCollector.h"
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

/// Fail early on an unreadable input or an unwritable output directory,
/// before the (possibly long) SVF phases.
static bool preflightChecks() {
    {
        std::ifstream f(OPT.bc, std::ios::binary | std::ios::ate);
        if (!f) { errs() << "[!] cannot open bitcode: " << OPT.bc << "\n"; return false; }
        errs() << "    bc size  : " << (long long)f.tellg() << " bytes\n";
        errs().flush();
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
    if (!parseCommandLine(argc, argv, rc)) return rc;

    printConfig();
    if (!preflightChecks()) return 1;

    // ---- analyze: phases 1-3 ----
    SVF::SVFIR* pag = loadProgram(argv[0]);
    if (!pag) return 1;

    detectLanguage();
    reportScope();

    // ---- analyze: phase 4 (needed by Stage 1b and Stage 2) ----
    errs() << "[i] phase 4/6 : building store/safety index\n"; errs().flush();
    buildStoreIndex();

    // ---- analyze: phase 5 ----
    errs() << "[i] phase 5/6 : Andersen points-to\n"; errs().flush();
    SVF::AndersenBase* ander = SVF::AndersenWaveDiff::createAndersenWaveDiff(pag);

    // ---- analyze: phase 6 = Stage 1a ----
    errs() << "[i] phase 6/6 : collecting targets\n"; errs().flush();
    collectRawTargets(pag, ander);

    // ---- reduce: Stage 1b ----
    applyPrecisionFilters();

    printSummary("Stage 1a : raw SVF (Andersen)  <- paper Table 3 baseline", Which::Svf);
    dumpJSONL(outPath(".stage1_raw.jsonl"), Which::Svf, "raw");

    if (OPT.sigFilter || OPT.fieldFilter) {
        printSummary("Stage 1b : after precision filters (B-1/B-2)", Which::Raw);
        dumpJSONL(outPath(".stage1b_refined.jsonl"), Which::Raw, "refined");
    }

    // ---- classify: Stage 2 ----
    runRecovery();

    printSummary("Stage 2 : after target recovery", Which::Rec);
    dumpJSONL(outPath(".stage2_recovered.jsonl"), Which::Rec, "recovered");
    printCategoryBreakdown();

    // Skip SVF's global destructors, which can be slow or crash on teardown;
    // every output stream has already been closed or flushed.
    outs().flush();
    errs().flush();
    std::fflush(nullptr);
    std::_Exit(0);
}
