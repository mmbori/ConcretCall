//===- src/analyze/CallSiteCollector.cpp - Stage 1a -----------------------===//
//
// (icstat)
//
//===----------------------------------------------------------------------===//
#include "cic/analyze/CallSiteCollector.h"
#include "cic/analyze/CalleeOrigin.h"
#include "cic/common/Options.h"
#include "cic/common/Scope.h"
#include "cic/common/State.h"
#include "cic/common/Util.h"

#include "SVF-LLVM/LLVMModule.h"
#include "SVFIR/SVFVariables.h"
#include "Util/SVFUtil.h"

#include "llvm/IR/Function.h"
#include "llvm/IR/GlobalVariable.h"
#include "llvm/IR/InstIterator.h"
#include "llvm/IR/Instructions.h"
#include "llvm/IR/IntrinsicInst.h"
#include "llvm/IR/Operator.h"
#include "llvm/Support/raw_ostream.h"

#include <map>
#include <string>

using namespace llvm;
using namespace SVF;

namespace cic {

bool looksLikeVCall(const CallBase* CB) {
    if (OPT.lang == LangMode::C) return false;
    if (OPT.lang == LangMode::Auto && !MODULE_HAS_CXX) return false;

    const Value* t = CB->getCalledOperand()->stripPointerCasts();
    const auto* LD = dyn_cast<LoadInst>(t);
    if (!LD) return false;
    const Value* p = LD->getPointerOperand()->stripPointerCasts();
    if (const auto* gep = dyn_cast<GEPOperator>(p))
        p = gep->getPointerOperand()->stripPointerCasts();
    if (const auto* LD2 = dyn_cast<LoadInst>(p)) {
        const Value* base = LD2->getPointerOperand()->stripPointerCasts();
        if (const auto* GV = dyn_cast<GlobalVariable>(base)) {
            StringRef n = GV->getName();
            return n.starts_with("_ZTV") || n.starts_with("_ZTC") ||
                   n.starts_with("_ZTT");
        }
        return true;
    }
    return false;
}

void collectRawTargets(SVFIR* pag, AndersenBase* ander) {
    LLVMModuleSet* lms = LLVMModuleSet::getLLVMModuleSet();
    const auto& indMap = pag->getIndirectCallsites();
    std::map<const Function*, unsigned> counter;

    unsigned nIndAll = 0, nIndScoped = 0;
    unsigned nNoIcfg = 0, nNotInPag = 0, nVCallSkipped = 0;

    errs() << "[i] PAG indirect callsites : " << indMap.size() << "\n";
    errs().flush();

    for (const Function* F : FUNCS) {
        if (F->isDeclaration() || F->isIntrinsic()) continue;
        bool scoped = inScope(F);

        for (const Instruction& I : instructions(*F)) {
            const auto* CB = dyn_cast<CallBase>(&I);
            if (!CB) continue;
            if (CB->getCalledFunction()) continue;
            if (CB->isInlineAsm()) continue;
            if (isa<IntrinsicInst>(CB)) continue;

            ++nIndAll;
            if (!scoped) continue;
            ++nIndScoped;

            if (!lms->hasICFGNode(&I)) { ++nNoIcfg; continue; }
            const CallICFGNode* cn = lms->getCallICFGNode(&I);
            if (!cn) { ++nNoIcfg; continue; }

            auto it = indMap.find(cn);
            if (it == indMap.end()) { ++nNotInPag; continue; }

            SiteRec s;
            s.cb = CB;
            s.parent = F;
            s.id = F->getName().str() + "#" + std::to_string(counter[F]++);
            s.loc = instLoc(CB);
            s.kind = looksLikeVCall(CB) ? "vcall" : "fptr";
            if (s.kind == "vcall" && !OPT.keepVCall) { ++nVCallSkipped; continue; }

            // ---- source-level mapping (reporting only) ----
            s.srcFunc = sourceFunctionOf(CB);
            s.col = sourceColumnOf(CB);
            s.origin = computeCalleeOrigin(CB);

            // ---- Stage 1a: pure SVF points-to set of the callee pointer ----
            const PointsTo& pts = ander->getPts(it->second);
            for (NodeID o : pts) {
                SVFVar* node = pag->getGNode(o);
                const auto* fo = SVFUtil::dyn_cast<FunObjVar>(node);
                if (!fo) continue;
                auto f = FUNC_BY_NAME.find(fo->getName());
                if (f == FUNC_BY_NAME.end()) continue;
                if (!inScope(f->second)) {
                    // not a measured target, but kept for the transformation
                    s.externT.insert(f->second->getName().str());
                    continue;
                }
                s.svfT.insert(f->second->getName().str());
            }

            SITE_IDX[CB] = SITES.size();
            SITES.push_back(s);
        }
    }

    errs() << "[i] indirect calls found in LLVM IR : " << nIndAll << "\n"
           << "      after scope filter : " << nIndScoped << "\n"
           << "      dropped: no-ICFGNode=" << nNoIcfg
           << "  not-in-PAG-indmap=" << nNotInPag
           << "  vcall-skipped=" << nVCallSkipped << "\n"
           << "      kept as sites      : " << SITES.size() << "\n";
    errs().flush();
}

} // namespace cic
