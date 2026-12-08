//===- src/classify/BackwardSlice.cpp - Target-origin slicing -------------===//
//
// (icstat)
//
// Paper pattern tags used below:
//   A-C9   function pointer returned from a function
//   A-C10  casts (including int <-> ptr round trips)
//   A-C11  PHI / select merges
//   D-C5   function pointer passed as a parameter
//
//===----------------------------------------------------------------------===//
#include "cic/classify/BackwardSlice.h"
#include "cic/analyze/StoreIndex.h"
#include "cic/classify/Reachability.h"
#include "cic/common/Options.h"
#include "cic/common/Scope.h"

#include "llvm/IR/Constants.h"
#include "llvm/IR/Function.h"
#include "llvm/IR/GlobalVariable.h"
#include "llvm/IR/InstIterator.h"
#include "llvm/IR/Instructions.h"

#include <string>
#include <vector>

using namespace llvm;

namespace cic {

/// Formal parameter (D-C5): continue from the matching actual argument of
/// every direct caller.
static void expandArgument(const Argument* A, const DataLayout& DL,
                           FunctionType* siteFTy,
                           std::set<const Value*>& visited, unsigned depth,
                           SliceResult& R) {
    const Function* F = A->getParent();
    unsigned no = A->getArgNo();
    bool any = false;

    for (const User* U : F->users()) {
        const auto* CB = dyn_cast<CallBase>(U);
        if (!CB) continue;
        if (CB->getCalledFunction() != F) continue;
        if (no >= CB->arg_size()) continue;
        any = true;
        backwardSlice(CB->getArgOperand(no), DL, siteFTy, visited, depth + 1, R);
    }
    if (!any) R.frontiers.insert(Frontier::ArgUnresolved);
    if (!REACHABLE.empty() && !REACHABLE.count(F))
        R.frontiers.insert(Frontier::ArgUnresolved);
}

void backwardSlice(const Value* V, const DataLayout& DL,
                   FunctionType* siteFTy,
                   std::set<const Value*>& visited, unsigned depth,
                   SliceResult& R) {
    if (!V || depth > OPT.sliceDepth) {
        R.frontiers.insert(Frontier::Unknown);
        return;
    }
    V = V->stripPointerCasts();
    if (!visited.insert(V).second) return;

    // 1) A function address is reached.
    if (const auto* F = dyn_cast<Function>(V)) {
        if (F->isDeclaration()) { R.frontiers.insert(Frontier::ExternProducer); return; }
        if (inScope(F)) { R.targets.insert(F); R.frontiers.insert(Frontier::Resolved); }
        else            { R.frontiers.insert(Frontier::ExternProducer); }
        return;
    }

    // 2) PHI / select (A-C11)
    if (const auto* PN = dyn_cast<PHINode>(V)) {
        for (unsigned i = 0; i < PN->getNumIncomingValues(); ++i)
            backwardSlice(PN->getIncomingValue(i), DL, siteFTy, visited, depth + 1, R);
        return;
    }
    if (const auto* SEL = dyn_cast<SelectInst>(V)) {
        backwardSlice(SEL->getTrueValue(),  DL, siteFTy, visited, depth + 1, R);
        backwardSlice(SEL->getFalseValue(), DL, siteFTy, visited, depth + 1, R);
        return;
    }

    // 3) Casts (A-C10)
    if (const auto* CI = dyn_cast<CastInst>(V)) {
        if (isa<IntToPtrInst>(CI) && !isa<Constant>(CI->getOperand(0))) {
            R.frontiers.insert(Frontier::RuntimeOrigin);
            return;
        }
        backwardSlice(CI->getOperand(0), DL, siteFTy, visited, depth + 1, R);
        return;
    }
    if (const auto* CE = dyn_cast<ConstantExpr>(V)) {
        backwardSlice(CE->getOperand(0), DL, siteFTy, visited, depth + 1, R);
        return;
    }

    // 4) Load -> store index (Field Collapse)
    if (const auto* LD = dyn_cast<LoadInst>(V)) {
        std::vector<FieldKey> keys;
        std::vector<std::string> cts;
        bool imp = false, hit = false;
        if (fieldKeyOf(LD->getPointerOperand(), DL, keys, cts, imp)) {
            // field-precise lookup
            for (auto& k : keys) {
                auto it = STORE_IDX.find(k);
                if (it == STORE_IDX.end()) continue;
                for (const Function* F : it->second)
                    if (inScope(F)) { R.targets.insert(F); hit = true; }
            }
            if (hit) { R.frontiers.insert(Frontier::LoadResolved); return; }

            // field-insensitive fallback
            for (auto& c : cts) {
                auto it = CONTAINER_IDX.find(c);
                if (it == CONTAINER_IDX.end()) continue;
                for (const Function* F : it->second)
                    if (inScope(F)) { R.targets.insert(F); hit = true; }
            }
            if (hit) { R.frontiers.insert(Frontier::LoadResolvedCoarse); return; }
        }

        if (OPT.typeFallback && siteFTy) {
            auto it = TYPE_IDX.find(siteFTy);
            if (it != TYPE_IDX.end()) {
                for (const Function* F : it->second)
                    if (inScope(F)) R.targets.insert(F);
                R.frontiers.insert(Frontier::LoadResolved);
                return;
            }
        }
        R.frontiers.insert(Frontier::UnresolvedLoad);
        return;
    }

    // 5) Return value of a call (A-C9)
    if (const auto* CB = dyn_cast<CallBase>(V)) {
        const Function* callee = CB->getCalledFunction();
        if (!callee || callee->isDeclaration()) {
            R.frontiers.insert(Frontier::ExternProducer);
            return;
        }
        bool any = false;
        for (const Instruction& I : instructions(*callee))
            if (const auto* RI = dyn_cast<ReturnInst>(&I))
                if (RI->getReturnValue()) {
                    any = true;
                    backwardSlice(RI->getReturnValue(), DL, siteFTy,
                                  visited, depth + 1, R);
                }
        if (!any) R.frontiers.insert(Frontier::RetUnresolved);
        return;
    }

    // 6) Formal parameter (D-C5)
    if (const auto* A = dyn_cast<Argument>(V)) {
        expandArgument(A, DL, siteFTy, visited, depth, R);
        return;
    }

    // 7) A global variable itself
    if (const auto* GV = dyn_cast<GlobalVariable>(V)) {
        std::string ck = "@" + GV->getName().str();
        auto it = STORE_IDX.find({ck, 0});
        if (it != STORE_IDX.end()) {
            for (const Function* F : it->second)
                if (inScope(F)) R.targets.insert(F);
            R.frontiers.insert(Frontier::LoadResolved);
            return;
        }
        auto ct = CONTAINER_IDX.find(ck);
        if (ct != CONTAINER_IDX.end()) {
            for (const Function* F : ct->second)
                if (inScope(F)) R.targets.insert(F);
            R.frontiers.insert(Frontier::LoadResolvedCoarse);
            return;
        }
        R.frontiers.insert(Frontier::UnresolvedLoad);
        return;
    }

    R.frontiers.insert(Frontier::Unknown);
}

} // namespace cic
