//===- src/analyze/CxxAbi.cpp - Itanium C++ ABI: vtables + CHA ------------===//
//
// (icstat_cxx)
//
//===----------------------------------------------------------------------===//
#include "cic/analyze/CxxAbi.h"
#include "cic/common/State.h"
#include "cic/common/Util.h"

#include "Graphs/CHG.h"
#include "SVF-LLVM/CHGBuilder.h"
#include "SVFIR/SVFIR.h"

#include "llvm/ADT/APInt.h"
#include "llvm/BinaryFormat/Dwarf.h"
#include "llvm/IR/Constants.h"
#include "llvm/IR/DataLayout.h"
#include "llvm/IR/DebugInfo.h"
#include "llvm/IR/DebugInfoMetadata.h"
#include "llvm/IR/DerivedTypes.h"
#include "llvm/IR/Function.h"
#include "llvm/IR/GlobalVariable.h"
#include "llvm/IR/Instructions.h"
#include "llvm/IR/Module.h"
#include "llvm/IR/Operator.h"
#include "llvm/Support/raw_ostream.h"

#include <cctype>
#include <deque>

using namespace llvm;
using namespace SVF;

namespace cic {

SVF::CHGraph* CHG = nullptr;
std::map<std::string, VTableInfo> VTABLES;
std::map<std::string, std::set<std::string>> DIRECT_BASES;
std::map<std::string, std::set<std::string>> SUBCLASSES;
std::set<std::string> ALL_CLASSES;
std::map<std::string, std::string> VTNAME_TO_KEY;

std::string prettyClass(const std::string& key) {
    const std::string& s = key;
    std::string out;
    size_t i = 0;
    bool nested = false;
    if (i < s.size() && s[i] == 'N') { nested = true; ++i; }
    bool first = true;
    while (i < s.size()) {
        if (nested && s[i] == 'E') break;
        if (!isdigit((unsigned char)s[i])) return key;
        size_t len = 0;
        while (i < s.size() && isdigit((unsigned char)s[i]))
            len = len * 10 + (s[i++] - '0');
        if (len == 0 || i + len > s.size()) return key;
        if (!first) out += "::";
        out += s.substr(i, len);
        i += len;
        first = false;
    }
    return out.empty() ? key : out;
}

void buildSvfCHG(SVFIR* pag) {
    CHG = new CHGraph();
    {
        CHGBuilder chgb(CHG);
        chgb.buildCHG();
    }
    pag->setCHG(CHG);
    errs() << "[i] SVF CHGraph built\n";
    errs().flush();
}

static const GlobalVariable* asGlobal(const Constant* C) {
    if (!C) return nullptr;
    return dyn_cast<GlobalVariable>(C->stripPointerCasts());
}

/// Flatten a vtable initializer into its pointer slots.
static void flattenVTable(const Constant* C, std::vector<const Constant*>& slots) {
    if (!C) return;
    if (isa<ConstantArray>(C) || isa<ConstantStruct>(C)) {
        for (unsigned i = 0; i < C->getNumOperands(); ++i)
            flattenVTable(cast<Constant>(C->getOperand(i)), slots);
        return;
    }
    if (const auto* CAZ = dyn_cast<ConstantAggregateZero>(C)) {
        // zeroinitializer: one null per slot
        if (auto* AT = dyn_cast<ArrayType>(CAZ->getType()))
            for (uint64_t i = 0; i < AT->getNumElements(); ++i) slots.push_back(nullptr);
        else slots.push_back(nullptr);
        return;
    }
    slots.push_back(C);
}

void buildVTableIndex() {
    for (const GlobalVariable& G : MOD->globals()) {
        StringRef n = G.getName();
        if (!n.starts_with("_ZTV")) continue;

        std::string key = n.substr(4).str();
        VTableInfo vi;
        vi.gv = &G;
        vi.hasBody = G.hasInitializer();
        if (vi.hasBody) {
            flattenVTable(G.getInitializer(), vi.slots);
            for (unsigned i = 0; i < vi.slots.size(); ++i) {
                const GlobalVariable* g = asGlobal(vi.slots[i]);
                if (g && g->getName().starts_with("_ZTI"))
                    vi.addressPoints.push_back(i + 1);
            }
            // no RTTI entry found: take the first function entry as address point
            if (vi.addressPoints.empty())
                for (unsigned i = 0; i < vi.slots.size(); ++i)
                    if (vi.slots[i] && isa<Function>(vi.slots[i]->stripPointerCasts())) {
                        vi.addressPoints.push_back(i);
                        break;
                    }
        }
        VTABLES[key] = std::move(vi);
        VTNAME_TO_KEY[n.str()] = key;
        ALL_CLASSES.insert(key);
    }
}

/// Direct bases from RTTI:
///   __class_type_info     : { vptr, name }                  -> no base
///   __si_class_type_info  : { vptr, name, base_ZTI }
///   __vmi_class_type_info : { vptr, name, flags, count, (base_ZTI, offset_flags) x count }
void buildCHA() {
    for (const GlobalVariable& G : MOD->globals()) {
        StringRef n = G.getName();
        if (!n.starts_with("_ZTI")) continue;
        std::string key = n.substr(4).str();
        ALL_CLASSES.insert(key);
        if (!G.hasInitializer()) continue;

        const auto* CS = dyn_cast<ConstantStruct>(G.getInitializer());
        if (!CS) continue;

        // every _ZTI global from operand 2 on is a base (covers si and vmi)
        for (unsigned i = 2; i < CS->getNumOperands(); ++i) {
            const auto* Op = dyn_cast<Constant>(CS->getOperand(i));
            if (!Op) continue;
            if (const GlobalVariable* bg = asGlobal(Op)) {
                if (bg->getName().starts_with("_ZTI")) {
                    std::string bkey = bg->getName().substr(4).str();
                    if (bkey != key) {
                        DIRECT_BASES[key].insert(bkey);
                        ALL_CLASSES.insert(bkey);
                    }
                }
            } else if (const auto* IA = dyn_cast<ConstantArray>(Op)) {
                for (unsigned j = 0; j < IA->getNumOperands(); ++j)
                    if (const GlobalVariable* bg = asGlobal(cast<Constant>(IA->getOperand(j))))
                        if (bg->getName().starts_with("_ZTI")) {
                            std::string bkey = bg->getName().substr(4).str();
                            if (bkey != key) {
                                DIRECT_BASES[key].insert(bkey);
                                ALL_CLASSES.insert(bkey);
                            }
                        }
            }
        }
    }

    // Sub(T): reflexive-transitive closure of base -> derived
    std::map<std::string, std::set<std::string>> directDerived;
    for (auto& kv : DIRECT_BASES)
        for (const std::string& b : kv.second)
            directDerived[b].insert(kv.first);

    for (const std::string& c : ALL_CLASSES) {
        std::set<std::string>& out = SUBCLASSES[c];
        std::deque<std::string> wl{c};
        while (!wl.empty()) {
            std::string x = wl.front(); wl.pop_front();
            if (!out.insert(x).second) continue;
            auto it = directDerived.find(x);
            if (it == directDerived.end()) continue;
            for (const std::string& d : it->second)
                if (!out.count(d)) wl.push_back(d);
        }
    }

    size_t withBody = 0;
    for (auto& kv : VTABLES) if (kv.second.hasBody) ++withBody;
    errs() << "[i] C++ ABI: vtables=" << VTABLES.size()
           << " (with body " << withBody << ")"
           << "  classes=" << ALL_CLASSES.size()
           << "  hierarchy edges=" << DIRECT_BASES.size() << "\n";
    errs().flush();
}

void vtableSlotTargets(const std::string& classKey, long k,
                       std::set<const Function*>& out) {
    auto it = VTABLES.find(classKey);
    if (it == VTABLES.end() || !it->second.hasBody) return;
    const VTableInfo& vi = it->second;
    for (unsigned ap : vi.addressPoints) {
        long idx = (long)ap + k;
        if (idx < 0 || (size_t)idx >= vi.slots.size()) continue;
        const Constant* C = vi.slots[idx];
        if (!C) continue;
        if (const auto* F = dyn_cast<Function>(C->stripPointerCasts()))
            out.insert(F);
    }
}

///   %vt   = load ptr, ptr %obj          ; vptr
///   %addr = getelementptr ptr, ptr %vt, i64 K
///   %fn   = load ptr, ptr %addr
///   call %fn(%obj, ...)
/// No GEP means k = 0; returns false if the shape does not match.
bool getVCallSlot(const CallBase* CB, const DataLayout& DL,
                  const LoadInst** vptrLoad, long* slot) {
    *vptrLoad = nullptr;
    *slot = -1;

    const Value* t = CB->getCalledOperand()->stripPointerCasts();
    const auto* fnLoad = dyn_cast<LoadInst>(t);
    if (!fnLoad) return false;

    const Value* p = fnLoad->getPointerOperand()->stripPointerCasts();
    long k = 0;
    if (const auto* gep = dyn_cast<GEPOperator>(p)) {
        APInt off(DL.getIndexTypeSizeInBits(gep->getType()), 0);
        if (!gep->accumulateConstantOffset(DL, off)) return false;  // variable index
        uint64_t psz = DL.getPointerSize();
        if (psz == 0 || off.getZExtValue() % psz != 0) return false;
        k = (long)(off.getZExtValue() / psz);
        p = gep->getPointerOperand()->stripPointerCasts();
    }
    if (const auto* vl = dyn_cast<LoadInst>(p)) *vptrLoad = vl;
    *slot = k;
    return true;
}

std::string recoverStaticType(const CallBase* CB, const LoadInst* vptrLoad) {
    const Value* obj = vptrLoad->getPointerOperand()->stripPointerCasts();
    if (const auto* gep = dyn_cast<GEPOperator>(obj))
        obj = gep->getPointerOperand()->stripPointerCasts();

    const Function* F = CB->getFunction();
    if (!F) return "";
    if (F->arg_size() == 0) return "";
    if (obj != F->getArg(0)) return "";       // receiver is not `this`

    std::string mn = F->getName().str();
    if (!startsWith(mn, "_ZN")) return "";

    // longest class key contained in the mangled name
    std::string best;
    for (const std::string& c : ALL_CLASSES)
        if (mn.find(c) != std::string::npos && c.size() > best.size())
            best = c;
    return best;
}

static std::string nestedName(const std::string& key) {
    // "N3geo5ShapeE" -> "3geo5Shape"; "5Shape" -> "5Shape"
    if (key.size() >= 2 && key.front() == 'N' && key.back() == 'E')
        return key.substr(1, key.size() - 2);
    return key;
}

std::string ctorPrefix(const std::string& key) { return "_ZN" + nestedName(key) + "C"; }
std::string dtorPrefix(const std::string& key) { return "_ZN" + nestedName(key) + "D"; }

// ---------------------------------------------------------------------------
// DWARF: _ZTS<key> identifier -> DICompositeType
// ---------------------------------------------------------------------------
static std::map<std::string, const DICompositeType*> TYPE_BY_ID;
static bool TYPE_BY_ID_BUILT = false;

static void buildTypeById() {
    if (TYPE_BY_ID_BUILT) return;
    TYPE_BY_ID_BUILT = true;
    DebugInfoFinder finder;
    finder.processModule(*MOD);
    for (DIType* T : finder.types()) {
        const auto* CT = dyn_cast<DICompositeType>(T);
        if (!CT || CT->isForwardDecl()) continue;
        StringRef id = CT->getIdentifier();
        if (!id.empty()) TYPE_BY_ID.emplace(id.str(), CT);
    }
}

static std::string scopedName(const DIScope* S) {
    std::string out;
    for (unsigned d = 0; S && d < 64; ++d) {
        std::string part;
        if (const auto* NS = dyn_cast<DINamespace>(S)) {
            part = NS->getName().empty() ? "(anonymous namespace)" : NS->getName().str();
            S = NS->getScope();
        } else if (const auto* CT = dyn_cast<DICompositeType>(S)) {
            part = CT->getName().str();
            S = CT->getScope();
        } else {
            break;
        }
        out = out.empty() ? part : part + "::" + out;
    }
    return out;
}

ClassDebugInfo classDebugInfo(const std::string& key) {
    buildTypeById();
    ClassDebugInfo info;
    auto it = TYPE_BY_ID.find("_ZTS" + key);
    if (it != TYPE_BY_ID.end()) {
        const DICompositeType* CT = it->second;
        info.name = scopedName(CT);
        if (const DIFile* F = CT->getFile()) {
            std::string f = F->getFilename().str();
            std::string d = F->getDirectory().str();
            info.file = (!f.empty() && f[0] == '/') ? f : (d.empty() ? f : d + "/" + f);
        }
        info.line = CT->getLine();
    }
    if (info.name.empty()) {
        info.name = prettyClass(key);
        // classes in an anonymous namespace have no ODR identifier
        const std::string anon = "_GLOBAL__N_1";
        size_t p;
        while ((p = info.name.find(anon)) != std::string::npos)
            info.name.replace(p, anon.size(), "(anonymous namespace)");
    }
    return info;
}

} // namespace cic
