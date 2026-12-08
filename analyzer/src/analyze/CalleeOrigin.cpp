//===- src/analyze/CalleeOrigin.cpp - Source-level callee origin ----------===//
//
// (icstat)
//
//===----------------------------------------------------------------------===//
#include "cic/analyze/CalleeOrigin.h"
#include "cic/analyze/StoreIndex.h"
#include "cic/common/State.h"

#include "llvm/ADT/SmallVector.h"
#include "llvm/BinaryFormat/Dwarf.h"
#include "llvm/Config/llvm-config.h"
#include "llvm/IR/DataLayout.h"
#include "llvm/IR/DebugInfo.h"
#include "llvm/IR/DebugInfoMetadata.h"
#include "llvm/IR/Function.h"
#include "llvm/IR/GlobalVariable.h"
#include "llvm/IR/InstIterator.h"
#include "llvm/IR/Instructions.h"
#include "llvm/IR/IntrinsicInst.h"
#include "llvm/IR/Module.h"
#if LLVM_VERSION_MAJOR >= 19
#include "llvm/IR/DebugProgramInstruction.h"
#endif

#include <algorithm>
#include <cctype>
#include <map>
#include <vector>

using namespace llvm;

namespace cic {

// ===========================================================================
// DWARF type index: struct/union name (tag or typedef) -> definition
// ===========================================================================
namespace {

struct DITypeIndex {
    bool built = false;
    /// tag or typedef name -> a defining (non-forward) composite type
    std::map<std::string, const DICompositeType*> byName;
    /// composite type (every per-CU copy) -> [tag name, typedef names...]
    std::map<const DICompositeType*, std::vector<std::string>> names;
};

DITypeIndex DTI;

bool isRecordTag(unsigned tag) {
    return tag == dwarf::DW_TAG_structure_type || tag == dwarf::DW_TAG_union_type;
}

/// Strip typedef / const / volatile / restrict / _Atomic.
const DIType* stripQualifiers(const DIType* T) {
    for (unsigned d = 0; d < 32 && T; ++d) {
        const auto* D = dyn_cast<DIDerivedType>(T);
        if (!D) return T;
        switch (D->getTag()) {
        case dwarf::DW_TAG_typedef:
        case dwarf::DW_TAG_const_type:
        case dwarf::DW_TAG_volatile_type:
        case dwarf::DW_TAG_restrict_type:
        case dwarf::DW_TAG_atomic_type:
            T = D->getBaseType();
            continue;
        default:
            return T;
        }
    }
    return T;
}

bool isFunctionPointer(const DIType* T) {
    T = stripQualifiers(T);
    const auto* P = dyn_cast_or_null<DIDerivedType>(T);
    if (!P || P->getTag() != dwarf::DW_TAG_pointer_type) return false;
    return isa_and_nonnull<DISubroutineType>(stripQualifiers(P->getBaseType()));
}

void addName(const DICompositeType* CT, const std::string& n) {
    auto& v = DTI.names[CT];
    if (std::find(v.begin(), v.end(), n) == v.end()) v.push_back(n);
}

/// Resolve a forward declaration to a definition with the same name.
const DICompositeType* definitionOf(const DICompositeType* CT) {
    if (!CT || !CT->isForwardDecl()) return CT;
    auto it = DTI.byName.find(CT->getName().str());
    return it == DTI.byName.end() ? nullptr : it->second;
}

void buildTypeIndex() {
    if (DTI.built) return;
    DTI.built = true;

    DebugInfoFinder finder;
    finder.processModule(*MOD);

    std::vector<const DIDerivedType*> typedefs;
    for (DIType* T : finder.types()) {
        if (const auto* CT = dyn_cast<DICompositeType>(T)) {
            if (!isRecordTag(CT->getTag()) || CT->isForwardDecl()) continue;
            std::string n = CT->getName().str();
            if (n.empty()) continue;
            DTI.byName.emplace(n, CT);
            addName(CT, n);
        } else if (const auto* D = dyn_cast<DIDerivedType>(T)) {
            if (D->getTag() == dwarf::DW_TAG_typedef) typedefs.push_back(D);
        }
    }
    // typedef names, including `typedef struct { ... } foo_t;`
    for (const DIDerivedType* D : typedefs) {
        std::string n = D->getName().str();
        if (n.empty()) continue;
        const auto* CT =
            dyn_cast_or_null<DICompositeType>(stripQualifiers(D->getBaseType()));
        if (!CT || !isRecordTag(CT->getTag())) continue;
        if (CT->isForwardDecl()) CT = definitionOf(CT);
        if (!CT) continue;
        DTI.byName.emplace(n, CT);
        addName(CT, n);
    }
}

std::vector<std::string> namesOf(const DICompositeType* CT) {
    auto it = DTI.names.find(CT);
    if (it != DTI.names.end() && !it->second.empty()) return it->second;
    // another per-CU copy of a named type
    std::string n = CT->getName().str();
    if (!n.empty()) {
        auto bn = DTI.byName.find(n);
        if (bn != DTI.byName.end()) {
            auto it2 = DTI.names.find(bn->second);
            if (it2 != DTI.names.end()) return it2->second;
        }
        return {n};
    }
    return {};
}

/// Find the innermost struct/union member at byte offset `off` of type T.
/// Prefers a function-pointer member; descends into nested records and
/// arrays of records.
bool findMember(const DIType* T, uint64_t off, unsigned depth,
                const DICompositeType*& outCT, std::string& outField) {
    if (depth > 8) return false;
    const auto* CT = dyn_cast_or_null<DICompositeType>(stripQualifiers(T));
    CT = definitionOf(CT);
    if (!CT) return false;

    if (CT->getTag() == dwarf::DW_TAG_array_type) {
        const DIType* E = stripQualifiers(CT->getBaseType());
        uint64_t esz = E ? E->getSizeInBits() / 8 : 0;
        if (esz == 0) return false;
        return findMember(E, off % esz, depth + 1, outCT, outField);
    }
    if (!isRecordTag(CT->getTag())) return false;

    uint64_t size = CT->getSizeInBits() / 8;
    if (size && off >= size) off %= size;   // p[k].field with constant k

    const DIDerivedType* exactFn = nullptr;
    const DIDerivedType* exactAny = nullptr;
    const DIDerivedType* containing = nullptr;
    uint64_t containingOff = 0;

    for (DINode* N : CT->getElements()) {
        const auto* M = dyn_cast_or_null<DIDerivedType>(N);
        if (!M || M->getTag() != dwarf::DW_TAG_member || M->isStaticMember())
            continue;
        uint64_t mo = M->getOffsetInBits() / 8;
        const DIType* MT = stripQualifiers(M->getBaseType());
        uint64_t msz = M->getSizeInBits() ? M->getSizeInBits() / 8
                                          : (MT ? MT->getSizeInBits() / 8 : 0);
        if (mo == off && isFunctionPointer(MT)) { exactFn = M; break; }
        if (mo == off && !exactAny) exactAny = M;
        if (!containing && isa_and_nonnull<DICompositeType>(MT) &&
            off >= mo && off < mo + msz) {
            containing = M;
            containingOff = mo;
        }
    }
    if (exactFn) {
        outCT = CT;
        outField = exactFn->getName().str();
        return true;
    }
    if (containing &&
        findMember(containing->getBaseType(), off - containingOff, depth + 1,
                   outCT, outField))
        return true;
    if (exactAny) {
        outCT = CT;
        outField = exactAny->getName().str();
        return true;
    }
    return false;
}

/// "%struct.foo.12" -> "foo"
std::string irRecordName(const std::string& key) {
    std::string n = key;
    if (!n.empty() && n[0] == '%') n.erase(0, 1);
    for (const char* p : {"struct.", "union."})
        if (n.rfind(p, 0) == 0) { n.erase(0, std::char_traits<char>::length(p)); break; }
    // strip ".<digits>" suffixes added when types are merged by llvm-link
    for (;;) {
        size_t dot = n.find_last_of('.');
        if (dot == std::string::npos || dot + 1 == n.size()) break;
        bool digits = std::all_of(n.begin() + dot + 1, n.end(),
                                  [](char c) { return std::isdigit((unsigned char)c); });
        if (!digits) break;
        n.erase(dot);
    }
    return n;
}

std::string dwarfNameOf(const Function* F) {
    if (const DISubprogram* SP = F->getSubprogram()) {
        StringRef n = SP->getName();
        if (!n.empty()) return n.str();
    }
    return F->getName().str();
}

template <typename Range>
bool usesValue(Range&& ops, const Value* V) {
    for (Value* Op : ops)
        if (Op == V) return true;
    return false;
}

/// The parameter variable described by a debug intrinsic / record whose
/// location is V (an Argument, or the alloca it is spilled to at -O0).
const DILocalVariable* findParamVariable(const Value* V, const Function* F) {
    for (const Instruction& I : instructions(*F)) {
        if (const auto* DVI = dyn_cast<DbgVariableIntrinsic>(&I)) {
            const DILocalVariable* Var = DVI->getVariable();
            if (Var && Var->getArg() && usesValue(DVI->location_ops(), V))
                return Var;
        }
#if LLVM_VERSION_MAJOR >= 19
        for (const DbgVariableRecord& DVR : filterDbgVars(I.getDbgRecordRange())) {
            const DILocalVariable* Var = DVR.getVariable();
            if (Var && Var->getArg() && usesValue(DVR.location_ops(), V))
                return Var;
        }
#endif
    }
    return nullptr;
}

void fillParam(const Argument* A, CalleeOrigin& o) {
    const Function* F = A->getParent();
    o.kind = "param";
    o.func = dwarfNameOf(F);

    if (const DILocalVariable* Var = findParamVariable(A, F)) {
        o.index = Var->getArg();
        o.name = Var->getName().str();
        o.indexFrom = "debug";
        return;
    }
    // Positional fallback: discount a hidden sret parameter.
    unsigned idx = A->getArgNo() + 1;
    if (A->getArgNo() > 0 && F->arg_size() > 0 && F->getArg(0)->hasStructRetAttr())
        idx -= 1;
    o.index = idx;
    o.indexFrom = "ir";
    if (const DISubprogram* SP = F->getSubprogram())
        for (DINode* N : SP->getRetainedNodes())
            if (const auto* LV = dyn_cast_or_null<DILocalVariable>(N))
                if (LV->getArg() == idx) { o.name = LV->getName().str(); break; }
}

bool fillFromGlobal(const GlobalVariable* GV, uint64_t off, CalleeOrigin& o) {
    SmallVector<DIGlobalVariableExpression*, 1> gves;
    GV->getDebugInfo(gves);
    for (const DIGlobalVariableExpression* GVE : gves) {
        const DIGlobalVariable* DGV = GVE->getVariable();
        if (!DGV) continue;
        const DIType* T = DGV->getType();
        if (off == 0 && isFunctionPointer(T)) {
            o.kind = "global";
            o.name = DGV->getName().str();
            return true;
        }
        const DICompositeType* CT = nullptr;
        std::string field;
        if (findMember(T, off, 0, CT, field)) {
            o.structNames = namesOf(CT);
            o.field = field;
            return true;
        }
    }
    return false;
}

void fillLoad(const LoadInst* LD, CalleeOrigin& o) {
    const Value* P = LD->getPointerOperand();

    // -O0 style: parameter spilled to its alloca
    if (const auto* AI = dyn_cast<AllocaInst>(P->stripPointerCasts())) {
        if (const DILocalVariable* Var = findParamVariable(AI, AI->getFunction())) {
            o.kind = "param";
            o.func = dwarfNameOf(AI->getFunction());
            o.index = Var->getArg();
            o.name = Var->getName().str();
            o.indexFrom = "debug";
            return;
        }
    }

    o.kind = "field";
    std::vector<FieldKey> keys;
    std::vector<std::string> cts;
    bool imp = false;
    if (!fieldKeyOf(P, MOD->getDataLayout(), keys, cts, imp)) return;

    // 1) IR struct type of the outermost GEP
    for (const FieldKey& k : keys) {
        if (k.first.empty() || k.first[0] != '%') continue;
        o.container = k.first;
        o.offset = k.second;
        o.offsetKnown = true;
        auto it = DTI.byName.find(irRecordName(k.first));
        if (it == DTI.byName.end()) {
            o.structNames = {irRecordName(k.first)};
            continue;
        }
        const DICompositeType* CT = nullptr;
        std::string field;
        if (findMember(it->second, k.second, 0, CT, field)) {
            o.structNames = namesOf(CT);
            o.field = field;
            return;
        }
    }
    // 2) global variable base (works without struct types in the IR)
    for (const FieldKey& k : keys) {
        if (k.first.empty() || k.first[0] != '@') continue;
        if (o.container.empty()) {
            o.container = k.first;
            o.offset = k.second;
            o.offsetKnown = true;
        }
        if (const GlobalVariable* GV = MOD->getGlobalVariable(k.first.substr(1), true))
            if (fillFromGlobal(GV, k.second, o)) return;
    }
    // 3) offset unknown (variable index): keep the struct name only
    if (o.structNames.empty())
        for (const std::string& c : cts)
            if (!c.empty() && c[0] == '%') {
                o.container = c;
                o.structNames = {irRecordName(c)};
                auto it = DTI.byName.find(irRecordName(c));
                if (it != DTI.byName.end()) o.structNames = namesOf(it->second);
                break;
            }
}

} // namespace

// ===========================================================================
// public API
// ===========================================================================
std::string sourceFunctionOf(const Instruction* I) {
    if (const DILocation* L = I->getDebugLoc().get())
        if (DILocalScope* S = L->getScope())
            if (DISubprogram* SP = S->getSubprogram())
                if (!SP->getName().empty()) return SP->getName().str();
    return dwarfNameOf(I->getFunction());
}

unsigned sourceColumnOf(const Instruction* I) {
    if (const DILocation* L = I->getDebugLoc().get()) return L->getColumn();
    return 0;
}

CalleeOrigin computeCalleeOrigin(const CallBase* CB) {
    buildTypeIndex();
    CalleeOrigin o;
    const Value* V = CB->getCalledOperand()->stripPointerCasts();
    if (const auto* A = dyn_cast<Argument>(V))
        fillParam(A, o);
    else if (const auto* LD = dyn_cast<LoadInst>(V))
        fillLoad(LD, o);
    return o;
}

} // namespace cic
