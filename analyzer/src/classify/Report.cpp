//===- src/classify/Report.cpp - Output -----------------------------------===//
//
// (icstat)
//
//===----------------------------------------------------------------------===//
#include "cic/classify/Report.h"
#include "cic/analyze/CxxAbi.h"
#include "cic/classify/Reachability.h"
#include "cic/common/Options.h"
#include "cic/common/State.h"
#include "cic/common/Util.h"

#include "llvm/IR/Function.h"
#include "llvm/Support/Format.h"
#include "llvm/Support/raw_ostream.h"

#include <cctype>
#include <fstream>
#include <map>
#include <set>
#include <vector>

using namespace llvm;

namespace cic {

static const std::set<std::string>& pick(const SiteRec& s, Which w) {
    switch (w) {
    case Which::Svf: return s.svfT;
    case Which::Raw: return s.rawT;
    default:         return s.recT;
    }
}

template <typename Container>
static void writeStrArray(std::ostream& os, const Container& c) {
    os << "[";
    bool first = true;
    for (const std::string& t : c) {
        if (!first) os << ",";
        os << "\"" << jsonEsc(t) << "\"";
        first = false;
    }
    os << "]";
}

static void writeOrigin(std::ostream& os, const CalleeOrigin& o) {
    os << "{\"kind\":\"" << jsonEsc(o.kind) << "\"";
    if (o.kind == "param") {
        os << ",\"func\":\"" << jsonEsc(o.func) << "\""
           << ",\"index\":" << o.index
           << ",\"name\":\"" << jsonEsc(o.name) << "\""
           << ",\"index_from\":\"" << jsonEsc(o.indexFrom) << "\"";
    } else if (o.kind == "field") {
        os << ",\"struct_names\":";
        writeStrArray(os, o.structNames);
        os << ",\"field\":\"" << jsonEsc(o.field) << "\""
           << ",\"container\":\"" << jsonEsc(o.container) << "\""
           << ",\"offset\":";
        if (o.offsetKnown) os << o.offset; else os << "null";
    } else if (o.kind == "global") {
        os << ",\"name\":\"" << jsonEsc(o.name) << "\"";
    }
    os << "}";
}

void dumpJSONL(const std::string& path, Which w, const char* stageName) {
    std::ofstream os(path);
    if (!os) {
        errs() << "[!] cannot write " << path << "\n";
        return;
    }
    for (const SiteRec& s : SITES) {
        const auto& T = pick(s, w);
        os << "{"
           << "\"stage\":\"" << stageName << "\","
           << "\"site_id\":\"" << jsonEsc(s.id) << "\","
           << "\"func\":\"" << jsonEsc(s.parent->getName().str()) << "\","
           << "\"loc\":\"" << jsonEsc(s.loc) << "\","
           << "\"kind\":\"" << s.kind << "\","
           << "\"src_func\":\"" << jsonEsc(s.srcFunc) << "\","
           << "\"col\":" << s.col << ","
           << "\"origin\":";
        writeOrigin(os, s.origin);
        os << ","
           << "\"n_targets\":" << T.size() << ","
           << "\"n_targets_svf\":" << s.svfT.size() << ","
           << "\"n_targets_filtered\":" << s.rawT.size() << ","
           << "\"removed_by_signature\":" << s.removedSig << ","
           << "\"removed_by_field\":" << s.removedField << ","
           << "\"field_filter_applied\":" << (s.fieldApplied ? "true" : "false") << ",";
        if (OPT.cxxMode && s.kind == "vcall") {
            os << "\"vtable_slot\":" << s.vtableSlot << ","
               << "\"static_type\":\"" << jsonEsc(prettyClass(s.staticType)) << "\","
               << "\"cha_applied\":" << (s.chaApplied ? "true" : "false") << ","
               << "\"n_pts_types\":" << s.ptsTypes.size() << ","
               << "\"n_dyn_types\":" << s.dynTypes.size() << ","
               << "\"dyn_types\":[";
            bool f1 = true;
            for (const std::string& t : s.dynTypes) {
                if (!f1) os << ",";
                os << "\"" << jsonEsc(prettyClass(t)) << "\"";
                f1 = false;
            }
            os << "],";
        }
        if (w == Which::Rec) {
            os << "\"n_targets_raw\":" << s.rawT.size() << ","
               << "\"recovered\":" << (s.recovered ? "true" : "false") << ","
               << "\"dead\":" << (s.dead ? "true" : "false") << ","
               << "\"category\":\"" << jsonEsc(s.category) << "\",";
        }
        os << "\"extern_targets\":";
        writeStrArray(os, s.externT);
        os << ",\"targets\":";
        writeStrArray(os, T);
        os << "}\n";
    }
    errs() << "[+] wrote " << path << "\n";
}

static void printSummaryKind(const char* label, Which w, const char* kindSel) {
    size_t n = 0, n0 = 0, n1 = 0, nm = 0, tot = 0;
    std::map<size_t, size_t> hist;
    for (const SiteRec& s : SITES) {
        if (kindSel && s.kind != kindSel) continue;
        size_t k = pick(s, w).size();
        ++n; hist[k]++; tot += k;
        if (k == 0) n0++; else if (k == 1) n1++; else nm++;
    }
    double avg = (n1 + nm) ? (double)tot / (double)(n1 + nm) : 0.0;
    outs() << "\n== " << label << (kindSel ? std::string(" [") + kindSel + "]" : std::string())
           << " ==\n"
           << "  call sites    : " << n << "\n"
           << "  total targets : " << tot << "\n"
           << "  |T|=0 : " << n0 << "   |T|=1 : " << n1 << "   |T|>1 : " << nm << "\n"
           << "  Avg |T| (|T|>=1) : " << format("%.2f", avg) << "\n"
           << "  histogram (|T| -> #sites): ";
    for (auto& kv : hist) outs() << kv.first << ":" << kv.second << "  ";
    outs() << "\n";
}

void printSummary(const char* label, Which w) {
    printSummaryKind(label, w, nullptr);
    // icstat_cxx: also per call-site kind
    if (OPT.cxxMode && OPT.doVcall && OPT.doFptr) {
        printSummaryKind(label, w, "fptr");
        printSummaryKind(label, w, "vcall");
    }
}

void printCategoryBreakdown() {
    std::map<std::string, size_t> cat;
    size_t nDead = 0, nDeadVcall = 0;
    for (const SiteRec& s : SITES) {
        if (!s.category.empty()) cat[s.category]++;
        if (s.dead) { ++nDead; if (s.kind == "vcall") ++nDeadVcall; }
    }
    outs() << "\n== Empty-set category breakdown ==\n";
    for (auto& kv : cat) outs() << "  " << kv.first << " : " << kv.second << "\n";
    if (OPT.cxxMode)
        outs() << "\n  (note) sites marked unreachable from main in the static call graph: "
               << nDead << " (vcall " << nDeadVcall << ")\n";
}

void dumpClassesJSON(const std::string& path) {
    std::ofstream os(path);
    if (!os) {
        errs() << "[!] cannot write " << path << "\n";
        return;
    }
    // reachability with every recovered edge
    buildCallGraph(/*includeIndirect=*/true);
    computeReachable();
    const bool known = !REACHABLE.empty();

    os << "{\"reachability_known\":" << (known ? "true" : "false") << ",\"classes\":[\n";
    bool first = true;
    for (const std::string& key : ALL_CLASSES) {
        ClassDebugInfo di = classDebugInfo(key);
        auto vt = VTABLES.find(key);
        std::vector<std::string> ctors;
        bool constructed = false;
        const std::string cp = ctorPrefix(key), dp = dtorPrefix(key);
        for (const llvm::Function* F : FUNCS) {
            if (F->isDeclaration()) continue;
            std::string n = F->getName().str();
            bool isCtor = startsWith(n, cp), isDtor = startsWith(n, dp);
            if (!isCtor && !isDtor) continue;
            char c = n.size() > cp.size() ? n[cp.size()] : '\0';
            if (!(isdigit((unsigned char)c) || c == 'I')) continue;   // C1/C2/CI1, D0/D1/D2
            if (isCtor) ctors.push_back(n);
            if (REACHABLE.count(F)) constructed = true;
        }
        if (!first) os << ",\n";
        first = false;
        os << "{\"key\":\"" << jsonEsc(key) << "\","
           << "\"name\":\"" << jsonEsc(di.name) << "\","
           << "\"decl_file\":\"" << jsonEsc(di.file) << "\","
           << "\"decl_line\":" << di.line << ","
           << "\"vtable\":" << (vt != VTABLES.end() ? "\"_ZTV" + jsonEsc(key) + "\"" : std::string("null")) << ","
           << "\"vtable_defined\":" << ((vt != VTABLES.end() && vt->second.hasBody) ? "true" : "false") << ","
           << "\"bases\":[";
        bool f2 = true;
        for (const std::string& b : DIRECT_BASES[key]) {
            if (!f2) os << ",";
            os << "\"" << jsonEsc(b) << "\"";
            f2 = false;
        }
        os << "],\"constructed\":" << (known ? (constructed ? "true" : "false") : "null")
           << ",\"ctor_functions\":";
        writeStrArray(os, ctors);
        os << "}";
    }
    os << "\n]}\n";
    errs() << "[+] wrote " << path << "\n";
}

} // namespace cic
