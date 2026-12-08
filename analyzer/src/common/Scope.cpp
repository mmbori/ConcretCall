//===- src/common/Scope.cpp - Application scope ---------------------------===//


#include "cic/common/Scope.h"
#include "cic/common/Options.h"
#include "cic/common/State.h"
#include "cic/common/Util.h"

#include "llvm/IR/Function.h"
#include "llvm/Support/raw_ostream.h"

#include <algorithm>
#include <map>
#include <string>
#include <utility>
#include <vector>

using namespace llvm;

namespace cic {

bool inScope(const Function* F) {
    if (!F) return false;
    if (F->isDeclaration()) return false;
    if (F->isIntrinsic()) return false;
    if (SCOPE_DISABLED) return true;
    if (OPT.srcRoot.empty() && OPT.srcMatch.empty()) return true;

    std::string f = funcFile(F);
    if (f.empty()) return false;
    if (startsWith(f, "/usr/") || startsWith(f, "/opt/")) return false;

    if (!OPT.srcMatch.empty())
        return f.find(OPT.srcMatch) != std::string::npos;
    return startsWith(f, OPT.srcRoot);
}

void reportScope() {
    size_t defined = 0, scoped = 0, noDebug = 0;
    std::map<std::string, size_t> dirHist;

    for (const Function* F : FUNCS) {
        if (F->isDeclaration() || F->isIntrinsic()) continue;
        ++defined;
        std::string f = funcFile(F);
        if (f.empty()) { ++noDebug; continue; }
        size_t slash = f.find_last_of('/');
        dirHist[slash == std::string::npos ? f : f.substr(0, slash)]++;
    }
    for (const Function* F : FUNCS)
        if (inScope(F)) ++scoped;

    errs() << "[i] scope: defined=" << defined << "  in-scope=" << scoped
           << "  no-debug-info=" << noDebug << "\n";

    std::vector<std::pair<size_t, std::string>> top;
    for (auto& kv : dirHist) top.push_back({kv.second, kv.first});
    std::sort(top.rbegin(), top.rend());
    errs() << "[i] source directories seen in bitcode (top 8):\n";
    for (size_t i = 0; i < top.size() && i < 8; ++i)
        errs() << "      " << top[i].first << "\t" << top[i].second << "\n";

    if (scoped == 0 && defined > 0) {
        errs() << "\n[!] --src-root / --src-match filtered out every function.\n"
               << "    given value : "
               << (OPT.srcMatch.empty() ? OPT.srcRoot : OPT.srcMatch) << "\n"
               << "    -> the scope filter is disabled for this run and all "
                  "defined functions are analyzed.\n"
               << "    -> pass a --src-root matching one of the directories "
                  "above, or use --src-match <substring>.\n\n";
        SCOPE_DISABLED = true;
        scoped = 0;
        for (const Function* F : FUNCS)
            if (inScope(F)) ++scoped;
        errs() << "[i] scope (filter disabled): in-scope=" << scoped << "\n";
    }
    if (noDebug > defined / 2)
        errs() << "[!] more than half of the functions have no debug info "
                  "(was the program compiled with -g?).\n";
    errs().flush();
}

} // namespace cic
