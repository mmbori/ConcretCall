//===- src/reduce/SignatureFilter.cpp - B-2 signature filter --------------===//
//
// (icstat)
//
//===----------------------------------------------------------------------===//
#include "cic/reduce/SignatureFilter.h"
#include "cic/common/State.h"

#include "llvm/IR/DerivedTypes.h"
#include "llvm/IR/Function.h"
#include "llvm/IR/InstrTypes.h"

#include <algorithm>

using namespace llvm;

namespace cic {

/// Coarse type equality: same type, or both void / pointer / integer /
/// floating point.
static bool typeCatEq(Type* a, Type* b) {
    if (a == b) return true;
    if (a->isVoidTy() || b->isVoidTy()) return a->isVoidTy() && b->isVoidTy();
    if (a->isPointerTy() && b->isPointerTy()) return true;
    if (a->isIntegerTy() && b->isIntegerTy()) return true;
    if (a->isFloatingPointTy() && b->isFloatingPointTy()) return true;
    return false;
}

bool sigCompatible(const CallBase* CB, const Function* F) {
    FunctionType* CT = CB->getFunctionType();
    FunctionType* FT = F->getFunctionType();
    unsigned nArgs = CB->arg_size();

    if (FT->isVarArg() || CT->isVarArg()) {
        if (FT->getNumParams() > nArgs) return false;
    } else if (FT->getNumParams() != nArgs) {
        return false;
    }
    if (!typeCatEq(CT->getReturnType(), FT->getReturnType())) return false;

    unsigned n = std::min(FT->getNumParams(), CT->getNumParams());
    for (unsigned i = 0; i < n; ++i)
        if (!typeCatEq(CT->getParamType(i), FT->getParamType(i))) return false;
    return true;
}

bool applySignatureFilter(const CallBase* CB, std::set<std::string>& targets,
                          unsigned& removed) {
    removed = 0;
    std::set<std::string> keep;
    for (const std::string& n : targets) {
        auto f = FUNC_BY_NAME.find(n);
        if (f != FUNC_BY_NAME.end() && sigCompatible(CB, f->second))
            keep.insert(n);
    }
    // An empty result means the filter was too aggressive for this site
    // (e.g. a deliberate cast between incompatible prototypes): keep the
    // original set.
    if (keep.empty()) return false;

    removed = (unsigned)(targets.size() - keep.size());
    targets.swap(keep);
    return true;
}

} // namespace cic
