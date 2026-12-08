//===- src/analyze/CxxCallSiteCollector.cpp - Stage 1a (C++) --------------===//
//
// icstat_cxx)
//
//===----------------------------------------------------------------------===//
#include "cic/analyze/CxxCallSiteCollector.h"
#include "cic/analyze/CalleeOrigin.h"
#include "cic/analyze/CxxAbi.h"
#include "cic/common/Options.h"
#include "cic/common/Scope.h"
#include "cic/common/State.h"
#include "cic/common/Util.h"

#include "SVF-LLVM/LLVMModule.h"
#include "SVFIR/SVFVariables.h"
#include "Util/SVFUtil.h"

#include "llvm/IR/Function.h"
#include "llvm/IR/InstIterator.h"
#include "llvm/IR/Instructions.h"
#include "llvm/IR/IntrinsicInst.h"
#include "llvm/IR/Module.h"
#include "llvm/Support/raw_ostream.h"

#include <map>
#include <string>

using namespace llvm;
using namespace SVF;

namespace cic {

/// Function names in a points-to set (in-scope ones as targets, the others
/// as extern targets).
static void ptsFunctions(SVFIR* pag, AndersenBase* ander, NodeID ptr,
                         std::set<std::string>& out, std::set<std::string>& ext) {
    const PointsTo& pts = ander->getPts(ptr);
    for (NodeID o : pts) {
        SVFVar* node = pag->getGNode(o);
        const auto* fo = SVFUtil::dyn_cast<FunObjVar>(node);
        if (!fo) continue;
        auto f = FUNC_BY_NAME.find(fo->getName());
        if (f == FUNC_BY_NAME.end()) continue;
        if (!inScope(f->second)) { ext.insert(f->second->getName().str()); continue; }
        out.insert(f->second->getName().str());
    }
}

/// Vtable objects (GlobalObjVar) in the points-to set of a vptr: PTS(c).
static void ptsVTableObjs(SVFIR* pag, AndersenBase* ander, NodeID ptr,
                          VTableSet& vtbls, std::set<std::string>& names, bool dbg) {
    const PointsTo& pts = ander->getPts(ptr);
    if (dbg) errs() << "      [dbg] pts size = " << pts.count() << "\n";

    unsigned shown = 0;
    unsigned dropNotObj = 0, dropNoBase = 0, dropNotGlobal = 0, kept = 0;

    for (NodeID o : pts) {
        bool show = dbg && (shown < 8);

        SVFVar* node = pag->getGNode(o);
        if (!node) { ++dropNotObj; continue; }

        if (show)
            errs() << "      [dbg]   node=" << o
                   << " kind=" << (int)node->getNodeKind()
                   << " isObjVar=" << (SVFUtil::isa<ObjVar>(node) ? 1 : 0)
                   << " isGepObj=" << (SVFUtil::isa<GepObjVar>(node) ? 1 : 0)
                   << " isBaseObj=" << (SVFUtil::isa<BaseObjVar>(node) ? 1 : 0)
                   << " isGlobalObj=" << (SVFUtil::isa<GlobalObjVar>(node) ? 1 : 0)
                   << " isFunObj=" << (SVFUtil::isa<FunObjVar>(node) ? 1 : 0)
                   << " name='" << node->getName() << "'\n";

        if (!SVFUtil::isa<ObjVar>(node)) {
            ++dropNotObj;
            if (show) { errs() << "      [dbg]     -> drop: not ObjVar\n"; ++shown; }
            continue;
        }

        const BaseObjVar* base = pag->getBaseObjVar(o);
        if (!base) {
            ++dropNoBase;
            if (show) { errs() << "      [dbg]     -> drop: no base\n"; ++shown; }
            continue;
        }

        if (show)
            errs() << "      [dbg]     base=" << base->getId()
                   << " baseKind=" << (int)base->getNodeKind()
                   << " baseName='" << base->getName()
                   << "' isGlobalObj=" << (SVFUtil::isa<GlobalObjVar>(base) ? 1 : 0) << "\n";

        const GlobalObjVar* gv = SVFUtil::dyn_cast<GlobalObjVar>(base);
        if (!gv) {
            ++dropNotGlobal;
            // keep the name for diagnostics
            if (!base->getName().empty()) names.insert(base->getName());
            if (show) { errs() << "      [dbg]     -> drop: base is not GlobalObjVar\n"; ++shown; }
            continue;
        }

        vtbls.insert(gv);
        names.insert(gv->getName());
        ++kept;
        if (show) { errs() << "      [dbg]     -> KEPT\n"; ++shown; }
    }

    if (dbg)
        errs() << "      [dbg] (diagnostic scan) kept=" << kept
               << " dropNotObj=" << dropNotObj
               << " dropNoBase=" << dropNoBase
               << " dropNotGlobalObj=" << dropNotGlobal << "\n";
}

/// VFunSet (FunObjVar) -> in-scope function names.
static void vfunsToNames(const VFunSet& vfns, std::set<std::string>& out) {
    for (const FunObjVar* f : vfns) {
        if (!f) continue;
        auto it = FUNC_BY_NAME.find(f->getName());
        if (it == FUNC_BY_NAME.end()) continue;
        if (!inScope(it->second)) continue;
        out.insert(it->second->getName().str());
    }
}

void collectRawTargetsCxx(SVFIR* pag, AndersenBase* ander) {
    LLVMModuleSet* lms = LLVMModuleSet::getLLVMModuleSet();
    const auto& indMap = pag->getIndirectCallsites();
    const DataLayout& DL = MOD->getDataLayout();
    std::map<const Function*, unsigned> counter;

    unsigned nIndAll = 0, nIndScoped = 0;
    unsigned nNoIcfg = 0, nNotInPag = 0, nKindSkipped = 0;
    unsigned nVCall = 0, nFptr = 0, nNoVptrNode = 0, nNoSlot = 0;
    unsigned nVCallWithPts = 0, nVFnsResolved = 0, nNoCHGraph = 0;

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
            s.icfgNode = cn;
            s.parent = F;
            s.id = F->getName().str() + "#" + std::to_string(counter[F]++);
            s.loc = instLoc(CB);

            // virtual-call classification: SVF's own result (same path as SVF's DDAClient), no IR pattern matching here
            bool isV = cn->isVirtualCall();

            // the vptr load is used only to recover T_static; the slot
            // index comes from SVF
            const LoadInst* vptrLoad = nullptr;
            long dummySlot = -1;
            if (isV) getVCallSlot(CB, DL, &vptrLoad, &dummySlot);

            s.kind = isV ? "vcall" : "fptr";
            if ((isV && !OPT.doVcall) || (!isV && !OPT.doFptr)) {
                ++nKindSkipped;
                continue;
            }

            // source-level mapping (reporting only)
            s.srcFunc = sourceFunctionOf(CB);
            s.col = sourceColumnOf(CB);
            if (!isV) s.origin = computeCalleeOrigin(CB);

            if (isV) {
                // ---- virtual call: eqs. (1), (2) ----
                ++nVCall;
                bool dbg = (nVCall <= OPT.debugVCall);

                s.vtableSlot = (long)cn->getFunIdxInVtable();
                if (s.vtableSlot < 0) ++nNoSlot;

                const SVFVar* vtblPtr = cn->getVtablePtr();
                VTableSet vtbls;
                if (vtblPtr) {
                    if (dbg)
                        errs() << "   [dbg] vcall #" << nVCall << " slot=" << s.vtableSlot
                               << " vtblPtrId=" << vtblPtr->getId() << "  " << s.loc << "\n";
                    ptsVTableObjs(pag, ander, vtblPtr->getId(), vtbls, s.ptsTypes, dbg);
                } else {
                    ++nNoVptrNode;
                    if (dbg)
                        errs() << "   [dbg] vcall #" << nVCall
                               << " getVtablePtr() == null  " << s.loc << "\n";
                }

                if (!s.ptsTypes.empty()) ++nVCallWithPts;
                if (vtblPtr && ander->getCHGraph()) {
                    VFunSet vfns;
                    ander->getVFnsFromPts(cn, ander->getPts(vtblPtr->getId()), vfns);
                    vfunsToNames(vfns, s.svfT);
                    if (!vfns.empty()) ++nVFnsResolved;
                    if (dbg)
                        errs() << "      [dbg]   getVFnsFromPts -> vfns=" << vfns.size()
                               << "  in-scope targets=" << s.svfT.size()
                               << "  (our vtbl scan kept " << vtbls.size() << ")\n";
                } else if (!ander->getCHGraph()) {
                    ++nNoCHGraph;
                }

                s.dynTypes = s.ptsTypes;
                s.staticType = vptrLoad ? recoverStaticType(CB, vptrLoad) : std::string();
            } else {
                // ---- C-style function pointer: as in icstat ----
                ++nFptr;
                ptsFunctions(pag, ander, it->second, s.svfT, s.externT);
            }

            SITE_IDX[CB] = SITES.size();
            SITES.push_back(s);
        }
    }

    errs() << "[i] indirect calls found in LLVM IR : " << nIndAll << "\n"
           << "      after scope filter : " << nIndScoped << "\n"
           << "      dropped: no-ICFGNode=" << nNoIcfg
           << "  not-in-PAG-indmap=" << nNotInPag
           << "  kind-skipped=" << nKindSkipped << "\n"
           << "      kept as sites      : " << SITES.size()
           << "  (vcall=" << nVCall << ", fptr=" << nFptr << ")\n"
           << "[i] vcall: vtblPtr null on " << nNoVptrNode << " sites"
           << ", slot unresolved on " << nNoSlot << " sites\n"
           << "      (CHA(c) ∩ PTS(c), eq. (1), is performed inside SVF getVFnsFromPts)\n"
           << "[i] vcall: non-empty PTS(c) = " << nVCallWithPts << " / " << nVCall
           << ",  getVFnsFromPts resolved = " << nVFnsResolved
           << ",  CHGraph unavailable on " << nNoCHGraph << " sites\n";
    errs().flush();
}

} // namespace cic
