//===- src/reduce/Refine.cpp - Stage 1b driver ----------------------------===//
//
// (icstat)
//
//===----------------------------------------------------------------------===//
#include "cic/reduce/Refine.h"
#include "cic/common/Options.h"
#include "cic/common/State.h"
#include "cic/reduce/FieldFilter.h"
#include "cic/reduce/SignatureFilter.h"

#include "llvm/IR/DataLayout.h"
#include "llvm/IR/Module.h"
#include "llvm/Support/raw_ostream.h"

using namespace llvm;

namespace cic {

void applyPrecisionFilters() {
    const DataLayout& DL = MOD->getDataLayout();
    unsigned long totRemovedSig = 0, totRemovedField = 0;
    unsigned nFieldApplied = 0;

    for (SiteRec& s : SITES) {
        std::set<std::string> cur = s.svfT;
        // icstat_cxx: B-1/B-2 apply to function-pointer sites only; for
        // virtual calls the vtable slot plays the role of the field.
        const bool filterable = !(OPT.cxxMode && s.kind == "vcall");

        // B-2 signature compatibility
        if (filterable && OPT.sigFilter && !cur.empty()) {
            unsigned removed = 0;
            if (applySignatureFilter(s.cb, cur, removed)) {
                s.removedSig = removed;
                totRemovedSig += removed;
            }
        }

        // B-1 field store-set intersection
        if (filterable && OPT.fieldFilter && cur.size() > 1) {
            unsigned removed = 0;
            if (applyFieldFilter(s.cb, DL, cur, removed)) {
                s.removedField = removed;
                totRemovedField += removed;
                s.fieldApplied = true;
                ++nFieldApplied;
            }
        }

        s.rawT = cur;
        s.recT = cur;

        // Out-of-scope targets get the same B-2 treatment (reporting only).
        if (OPT.sigFilter && !s.externT.empty()) {
            unsigned removed = 0;
            applySignatureFilter(s.cb, s.externT, removed);
        }
    }

    errs() << "[i] precision filters: removed-by-signature=" << totRemovedSig
           << "  removed-by-field=" << totRemovedField
           << "  (field filter applied to " << nFieldApplied << " sites)\n";
    errs().flush();
}

} // namespace cic
