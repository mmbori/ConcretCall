//===- src/analyze/StoreIndex.cpp - Function-address store index ----------===//
//
// (icstat)
//
// Paper pattern tags used below:
//   A-C1/A-C8/A-C10  dynamic stores of function addresses
//   A-C2..A-C5       static initializers (globals, struct/array tables)
//   A-C6             memcpy / memmove / memset
//   A-C7             whole-struct assignment (s1 = s2)
//
//===----------------------------------------------------------------------===//
#include "cic/analyze/StoreIndex.h"
#include "cic/common/Options.h"
#include "cic/common/State.h"

#include "llvm/ADT/APInt.h"
#include "llvm/IR/Constants.h"
#include "llvm/IR/DataLayout.h"
#include "llvm/IR/DerivedTypes.h"
#include "llvm/IR/Function.h"
#include "llvm/IR/GlobalVariable.h"
#include "llvm/IR/InstIterator.h"
#include "llvm/IR/Instructions.h"
#include "llvm/IR/IntrinsicInst.h"
#include "llvm/IR/Module.h"
#include "llvm/IR/Operator.h"
#include "llvm/Support/raw_ostream.h"

using namespace llvm;

namespace cic {

std::map<FieldKey, std::set<const Function*>> STORE_IDX;
std::map<std::string, std::set<const Function*>> CONTAINER_IDX;
std::map<FunctionType*, std::set<const Function*>> TYPE_IDX;

std::set<FieldKey>    UNSAFE_FIELD;
std::set<std::string> UNSAFE_CONTAINER;

static void indexStore(const FieldKey& k, const Function* F) {
    STORE_IDX[k].insert(F);
    CONTAINER_IDX[k.first].insert(F);
}

bool fieldKeyOf(const Value* ptr, const DataLayout& DL,
                std::vector<FieldKey>& out,
                std::vector<std::string>& containers,
                bool& imprecise) {
    uint64_t acc = 0;
    const Value* cur = ptr;
    bool sawGEP = false;
    imprecise = false;
    std::string lastStructName;

    for (unsigned d = 0; d < 32; ++d) {
        if (const auto* gep = dyn_cast<GEPOperator>(cur)) {
            APInt off(DL.getIndexTypeSizeInBits(gep->getType()), 0);
            if (gep->accumulateConstantOffset(DL, off)) acc += off.getZExtValue();
            else imprecise = true;
            sawGEP = true;
            if (auto* S = dyn_cast<StructType>(gep->getSourceElementType()))
                if (S->hasName()) lastStructName = S->getName().str();
            cur = gep->getPointerOperand();
            continue;
        }
        if (const auto* bc = dyn_cast<BitCastOperator>(cur)) {
            cur = bc->getOperand(0);
            continue;
        }
        break;
    }

    if (const auto* GV = dyn_cast<GlobalVariable>(cur)) {
        std::string k = "@" + GV->getName().str();
        containers.push_back(k);
        if (!imprecise) out.push_back({k, acc});
    }
    if (sawGEP && !lastStructName.empty()) {
        std::string k = "%" + lastStructName;
        containers.push_back(k);
        if (!imprecise) out.push_back({k, acc});
    }
    return !out.empty() || !containers.empty();
}

/// Static initializers (A-C2 .. A-C5): record every function address found
/// inside a global's initializer under (@global, offset), and, for struct
/// constants with a named type, also under (%struct, field offset).
static void walkInitializer(const Constant* C, const std::string& gvKey,
                            uint64_t off, const DataLayout& DL) {
    if (!C) return;

    if (const auto* F = dyn_cast<Function>(C->stripPointerCasts())) {
        indexStore({gvKey, off}, F);
        TYPE_IDX[F->getFunctionType()].insert(F);
        return;
    }
    if (const auto* CS = dyn_cast<ConstantStruct>(C)) {
        StructType* ST = CS->getType();
        const StructLayout* SL = DL.getStructLayout(ST);
        std::string sKey = ST->hasName() ? ("%" + ST->getName().str()) : "";
        for (unsigned i = 0; i < CS->getNumOperands(); ++i) {
            uint64_t fo = SL->getElementOffset(i);
            walkInitializer(CS->getOperand(i), gvKey, off + fo, DL);
            if (!sKey.empty())
                if (const auto* Fn =
                        dyn_cast<Function>(CS->getOperand(i)->stripPointerCasts()))
                    indexStore({sKey, fo}, Fn);
        }
        return;
    }
    if (const auto* CA = dyn_cast<ConstantArray>(C)) {
        uint64_t esz =
            DL.getTypeAllocSize(CA->getType()->getElementType()).getFixedValue();
        for (unsigned i = 0; i < CA->getNumOperands(); ++i)
            walkInitializer(CA->getOperand(i), gvKey, off + i * esz, DL);
        return;
    }
    if (const auto* CE = dyn_cast<ConstantExpr>(C)) {
        walkInitializer(CE->getOperand(0), gvKey, off, DL);
        return;
    }
}

/// Mark the slot (or, if 'wholeContainer' or the offset is imprecise, every
/// container) that `ptr` points into as possibly incompletely indexed.
static void markUnsafe(const Value* ptr, const DataLayout& DL, bool wholeContainer) {
    std::vector<FieldKey> keys;
    std::vector<std::string> cts;
    bool imp = false;
    if (!fieldKeyOf(ptr, DL, keys, cts, imp)) return;
    if (wholeContainer || imp) {
        for (auto& c : cts) UNSAFE_CONTAINER.insert(c);
    } else {
        for (auto& k : keys) UNSAFE_FIELD.insert(k);
    }
}

void buildStoreIndex() {
    const DataLayout& DL = MOD->getDataLayout();

    for (const Function* F : FUNCS)
        if (!F->isDeclaration() && F->hasAddressTaken())
            TYPE_IDX[F->getFunctionType()].insert(F);

    // ---- dynamic stores (A-C1 / A-C8 / A-C10) + safety marks ----
    for (const Function* F : FUNCS) {
        if (F->isDeclaration()) continue;
        for (const Instruction& I : instructions(*F)) {

            // memcpy / memmove / memset: the whole destination container
            // becomes untrustworthy (A-C6).
            if (const auto* MI = dyn_cast<AnyMemIntrinsic>(&I)) {
                markUnsafe(MI->getRawDest(), DL, /*wholeContainer=*/true);
                continue;
            }

            const auto* SI = dyn_cast<StoreInst>(&I);
            if (!SI) continue;
            const Value* V = SI->getValueOperand();

            // Whole-struct assignment s1 = s2 (A-C7): whole container unsafe.
            if (V->getType()->isAggregateType()) {
                markUnsafe(SI->getPointerOperand(), DL, /*wholeContainer=*/true);
                continue;
            }

            if (const auto* Fn = dyn_cast<Function>(V->stripPointerCasts())) {
                // A function address is stored directly: index it.
                TYPE_IDX[Fn->getFunctionType()].insert(Fn);
                std::vector<FieldKey> keys;
                std::vector<std::string> cts;
                bool imp = false;
                if (fieldKeyOf(SI->getPointerOperand(), DL, keys, cts, imp)) {
                    for (auto& k : keys) indexStore(k, Fn);
                    if (keys.empty())
                        for (auto& c : cts) CONTAINER_IDX[c].insert(Fn);
                    if (imp)
                        for (auto& c : cts) UNSAFE_CONTAINER.insert(c);
                }
            } else if (V->getType()->isPointerTy() &&
                       !isa<ConstantPointerNull>(V->stripPointerCasts())) {
                // A pointer of unknown origin is stored: the index for this
                // slot may be incomplete.
                markUnsafe(SI->getPointerOperand(), DL, /*wholeContainer=*/false);
            }
        }
    }

    // ---- static initializers (A-C2 .. A-C5) ----
    for (const GlobalVariable& G : MOD->globals()) {
        if (!G.hasInitializer()) continue;
        // C++: vtables and RTTI have their own path (analyze/CxxAbi)
        if (OPT.cxxMode) {
            StringRef n = G.getName();
            if (n.starts_with("_ZTV") || n.starts_with("_ZTI") ||
                n.starts_with("_ZTC") || n.starts_with("_ZTT"))
                continue;
        }
        walkInitializer(G.getInitializer(), "@" + G.getName().str(), 0, DL);
    }

    // ---- optional: container address escaping to an external function ----
    if (OPT.strictFieldSafety) {
        for (const Function* F : FUNCS) {
            if (F->isDeclaration()) continue;
            for (const Instruction& I : instructions(*F)) {
                const auto* CB = dyn_cast<CallBase>(&I);
                if (!CB) continue;
                const Function* callee = CB->getCalledFunction();
                if (callee && !callee->isDeclaration()) continue;   // internal call: OK
                for (const Use& A : CB->args())
                    if (A->getType()->isPointerTy())
                        markUnsafe(A.get(), DL, /*wholeContainer=*/true);
            }
        }
    }

    errs() << "[i] store index : precise=" << STORE_IDX.size()
           << "  container=" << CONTAINER_IDX.size()
           << "  unsafe(field=" << UNSAFE_FIELD.size()
           << ", container=" << UNSAFE_CONTAINER.size() << ")\n";
    errs().flush();
}

} // namespace cic
