//===- src/classify/Recovery.cpp - Stage 2 --------------------------------===//
//
// (icstat)
//
//===----------------------------------------------------------------------===//
#include "cic/classify/Recovery.h"
#include "cic/classify/Reachability.h"
#include "cic/classify/VCallRecovery.h"
#include "cic/common/Options.h"
#include "cic/common/State.h"
#include "cic/reduce/SignatureFilter.h"

#include "llvm/IR/DataLayout.h"
#include "llvm/IR/Function.h"
#include "llvm/IR/InstrTypes.h"
#include "llvm/IR/Module.h"
#include "llvm/Support/raw_ostream.h"

#include <set>

using namespace llvm;

namespace cic {

std::string categorize(const SliceResult& R, bool dead, bool gained) {
    if (dead && !gained) return "Upstream Cascade (dead)";
    if (gained) {
        if (R.frontiers.count(Frontier::LoadResolved)) return "Field Collapse";
        if (R.frontiers.count(Frontier::LoadResolvedCoarse))
            return "Field Collapse (field-insensitive)";
        if (R.frontiers.count(Frontier::Resolved))     return "Copy-or-Cast";
        return "Recovered";
    }
    if (R.frontiers.count(Frontier::ExternProducer)) return "Library Producer";
    if (R.frontiers.count(Frontier::RuntimeOrigin))  return "Runtime Origin";
    if (R.frontiers.count(Frontier::ArgUnresolved))  return "Upstream Cascade";
    if (R.frontiers.count(Frontier::RetUnresolved))  return "Upstream Cascade";
    if (R.frontiers.count(Frontier::UnresolvedLoad)) return "Field Collapse (unresolved)";
    return "Undetermined";
}

unsigned recoverPass() {
    const DataLayout& DL = MOD->getDataLayout();
    unsigned changed = 0;

    for (SiteRec& s : SITES) {
        if (!s.recT.empty()) continue;
        // Final verdicts: further iterations cannot change them.
        if (s.category == "Library Producer" || s.category == "Runtime Origin" ||
            s.category == "Undetermined" ||
            // virtual calls (icstat_cxx)
            s.category == "Library Vtable" || s.category == "VCall Slot Unresolved" ||
            s.category == "PTS-Starved VCall (no T_static)")
            continue;

        s.dead = (!REACHABLE.empty() && !REACHABLE.count(s.parent));

        if (OPT.cxxMode && s.kind == "vcall") {
            if (recoverVCall(s)) { s.recovered = true; ++changed; }
            continue;
        }

        SliceResult R;
        std::set<const Value*> visited;
        backwardSlice(s.cb->getCalledOperand(), DL, s.cb->getFunctionType(),
                      visited, 0, R);

        bool gained = false;
        for (const Function* F : R.targets) {
            // Recovered targets pass the same signature filter as Stage 1b.
            if (OPT.sigFilter && !sigCompatible(s.cb, F)) continue;
            if (s.recT.insert(F->getName().str()).second) gained = true;
        }

        s.category = categorize(R, s.dead, gained);
        s.recovered = gained;
        if (gained) ++changed;
    }
    return changed;
}

void runRecovery() {
    for (unsigned it = 0; it < OPT.maxIter; ++it) {
        buildCallGraph(/*includeIndirect=*/true);
        computeReachable();
        unsigned ch = recoverPass();
        errs() << "[i] recovery iter " << it << " : +" << ch << " sites\n";
        if (ch == 0) break;
    }
    for (SiteRec& s : SITES)
        if (s.recT.empty() && s.category.empty()) s.category = "Undetermined";
}

} // namespace cic
