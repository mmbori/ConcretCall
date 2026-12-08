//===- src/classify/Reachability.cpp - Call graph & reachability ----------===//
//
// (icstat)
//
//===----------------------------------------------------------------------===//
#include "cic/classify/Reachability.h"
#include "cic/common/Options.h"
#include "cic/common/State.h"

#include "llvm/IR/Constants.h"
#include "llvm/IR/Function.h"
#include "llvm/IR/GlobalVariable.h"
#include "llvm/IR/Module.h"
#include "llvm/IR/InstIterator.h"
#include "llvm/IR/InstrTypes.h"

#include <deque>
#include <string>

using namespace llvm;

namespace cic {

std::map<const Function*, std::set<const Function*>> CG;
std::set<const Function*> REACHABLE;

void buildCallGraph(bool includeIndirect) {
    CG.clear();
    for (const Function* F : FUNCS) {
        if (F->isDeclaration()) continue;
        for (const Instruction& I : instructions(*F)) {
            const auto* CB = dyn_cast<CallBase>(&I);
            if (!CB) continue;
            if (const Function* callee = CB->getCalledFunction()) {
                if (!callee->isDeclaration()) CG[F].insert(callee);
            } else if (includeIndirect) {
                auto it = SITE_IDX.find(CB);
                if (it == SITE_IDX.end()) continue;
                for (const std::string& n : SITES[it->second].recT) {
                    auto f = FUNC_BY_NAME.find(n);
                    if (f != FUNC_BY_NAME.end() && !f->second->isDeclaration())
                        CG[F].insert(f->second);
                }
            }
        }
    }
}

void computeReachable() {
    REACHABLE.clear();
    std::deque<const Function*> wl;
    auto push = [&](const char* nm) {
        auto it = FUNC_BY_NAME.find(nm);
        if (it != FUNC_BY_NAME.end()) wl.push_back(it->second);
    };
    push("main");
    push("_init");
    // C++: functions registered in @llvm.global_ctors are entry points too
    if (OPT.cxxMode) {
        if (const GlobalVariable* GC = MOD->getGlobalVariable("llvm.global_ctors")) {
            if (GC->hasInitializer())
                if (const auto* CA = dyn_cast<ConstantArray>(GC->getInitializer()))
                    for (unsigned i = 0; i < CA->getNumOperands(); ++i)
                        if (const auto* E = dyn_cast<ConstantStruct>(CA->getOperand(i)))
                            if (E->getNumOperands() > 1)
                                if (const auto* F = dyn_cast<Function>(
                                        E->getOperand(1)->stripPointerCasts()))
                                    wl.push_back(F);
        }
    }

    while (!wl.empty()) {
        const Function* f = wl.front();
        wl.pop_front();
        if (!REACHABLE.insert(f).second) continue;
        auto it = CG.find(f);
        if (it == CG.end()) continue;
        for (const Function* c : it->second)
            if (!REACHABLE.count(c)) wl.push_back(c);
    }
}

} // namespace cic
