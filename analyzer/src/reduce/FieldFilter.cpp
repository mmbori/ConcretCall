//===- src/reduce/FieldFilter.cpp - B-1 field store-set filter ------------===//
//
// (icstat)
//
//===----------------------------------------------------------------------===//
#include "cic/reduce/FieldFilter.h"

#include "llvm/IR/Function.h"
#include "llvm/IR/InstrTypes.h"
#include "llvm/IR/Instructions.h"

using namespace llvm;

namespace cic {

bool callTargetFieldKeys(const CallBase* CB, const DataLayout& DL,
                         std::vector<FieldKey>& keys) {
    const Value* t = CB->getCalledOperand()->stripPointerCasts();
    const auto* LD = dyn_cast<LoadInst>(t);
    if (!LD) return false;

    std::vector<std::string> cts;
    bool imp = false;
    if (!fieldKeyOf(LD->getPointerOperand(), DL, keys, cts, imp)) return false;
    if (imp || keys.empty()) return false;

    for (auto& c : cts)
        if (UNSAFE_CONTAINER.count(c)) return false;
    for (auto& k : keys)
        if (UNSAFE_FIELD.count(k) || UNSAFE_CONTAINER.count(k.first)) return false;
    return true;
}

bool applyFieldFilter(const CallBase* CB, const DataLayout& DL,
                      std::set<std::string>& targets, unsigned& removed) {
    removed = 0;
    std::vector<FieldKey> keys;
    if (!callTargetFieldKeys(CB, DL, keys)) return false;

    // Union of the functions stored into any of the slot's keys.
    std::set<const Function*> allowed;
    for (auto& k : keys) {
        auto si = STORE_IDX.find(k);
        if (si == STORE_IDX.end()) continue;
        allowed.insert(si->second.begin(), si->second.end());
    }
    if (allowed.empty()) return false;

    std::set<std::string> keep;
    for (const Function* A : allowed)
        if (targets.count(A->getName().str()))
            keep.insert(A->getName().str());
    if (keep.empty() || keep.size() >= targets.size()) return false;

    removed = (unsigned)(targets.size() - keep.size());
    targets.swap(keep);
    return true;
}

} // namespace cic
