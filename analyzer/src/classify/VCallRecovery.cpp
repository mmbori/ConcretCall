//===- src/classify/VCallRecovery.cpp - Stage 2 for vcalls ----------------===//
//
// (icstat_cxx)
//
//===----------------------------------------------------------------------===//
#include "cic/classify/VCallRecovery.h"
#include "cic/analyze/CxxAbi.h"
#include "cic/common/Scope.h"

#include "Graphs/CHG.h"
#include "Graphs/ICFGNode.h"
#include "SVFIR/SVFVariables.h"

#include "llvm/IR/Function.h"

#include <string>

using namespace llvm;
using namespace SVF;

namespace cic {

bool recoverVCall(SiteRec& s) {
    const CallICFGNode* cn = s.icfgNode;
    if (!cn) return false;
    if (s.vtableSlot < 0) {
        s.category = "VCall Slot Unresolved";
        return false;
    }

    // CHA(c) fallback: SVF's precomputed CHA-based virtual-function set
    if (CHG && CHG->csHasVFnsBasedonCHA(cn)) {
        const VFunSet& vfns = CHG->getCSVFsBasedonCHA(cn);
        bool gained = false;
        for (const FunObjVar* f : vfns) {
            if (!f) continue;
            auto it = FUNC_BY_NAME.find(f->getName());
            if (it == FUNC_BY_NAME.end() || !inScope(it->second)) continue;
            if (s.recT.insert(it->second->getName().str()).second) gained = true;
        }
        if (gained) {
            s.chaApplied = true;
            s.category = "PTS-Starved VCall";
            return true;
        }
        // CHA knows the site, but every target is library-owned
        s.category = "Library Vtable";
        return false;
    }

    // CHA has no information on this site: distinguish a failed lookup
    // (PTS was not empty) from no information at all
    s.category = s.ptsTypes.empty() ? "VCall No CHA Info" : "Library Vtable";
    return false;
}

} // namespace cic
