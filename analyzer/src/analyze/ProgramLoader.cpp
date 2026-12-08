//===- src/analyze/ProgramLoader.cpp - Load bitcode via SVF ---------------===//
//
// (icstat)
//
//===----------------------------------------------------------------------===//
#include "cic/analyze/ProgramLoader.h"
#include "cic/common/Options.h"
#include "cic/common/State.h"

#include "SVF-LLVM/LLVMModule.h"
#include "SVF-LLVM/SVFIRBuilder.h"
#include "Util/CommandLine.h"
#include "Util/Options.h"

#include "llvm/IR/Function.h"
#include "llvm/IR/GlobalVariable.h"
#include "llvm/IR/Module.h"
#include "llvm/Support/raw_ostream.h"

#include <string>
#include <vector>

using namespace llvm;
using namespace SVF;

namespace cic {

SVFIR* loadProgram(const char* argv0, unsigned totalPhases) {
    // ---- phase 1: SVF options (including pass-through options) ----
    errs() << "[i] phase 1/" << totalPhases << " : parseOptions\n"; errs().flush();
    std::vector<char*> svfArgv;
    svfArgv.push_back(const_cast<char*>(argv0));
    for (auto& sa : OPT.svfArgs) svfArgv.push_back(const_cast<char*>(sa.c_str()));
    svfArgv.push_back(const_cast<char*>(OPT.bc.c_str()));
    auto moduleNameVec = OptionBase::parseOptions(
        (int)svfArgv.size(), svfArgv.data(),
        OPT.cxxMode ? "ConcretCall indirect-call target measurement (C++)"
                    : "ConcretCall indirect-call target measurement",
        "[options] <input-bitcode>");

    // ---- phase 2: SVF module ----
    errs() << "[i] phase 2/" << totalPhases << " : buildSVFModule\n"; errs().flush();
    LLVMModuleSet::buildSVFModule(moduleNameVec);

    // ---- phase 3: SVFIR (PAG) ----
    errs() << "[i] phase 3/" << totalPhases << " : SVFIRBuilder::build\n"; errs().flush();
    SVFIRBuilder builder;
    SVFIR* pag = builder.build();

    // ---- module tables ----
    LLVMModuleSet* lms = LLVMModuleSet::getLLVMModuleSet();
    for (const Function* F : lms->getFunctionSet()) {
        FUNCS.push_back(F);
        FUNC_BY_NAME.emplace(F->getName().str(), F);
        if (!MOD) MOD = F->getParent();
    }
    if (!MOD || FUNCS.empty()) {
        errs() << "[!] could not obtain the LLVM module / functions.\n";
        return nullptr;
    }
    errs() << "[i] functions in module : " << FUNCS.size() << "\n";
    return pag;
}

void detectLanguage() {
    // A module is treated as C++ iff it defines a vtable (_ZTV*) global.
    for (const GlobalVariable& G : MOD->globals())
        if (G.getName().starts_with("_ZTV")) { MODULE_HAS_CXX = true; break; }

    errs() << "[i] language : "
           << (OPT.lang == LangMode::C ? "C (forced)"
               : OPT.lang == LangMode::Cpp ? "C++ (forced)"
               : (MODULE_HAS_CXX ? "C++ (auto: _ZTV found)"
                                 : "C (auto: no _ZTV)")) << "\n";
    errs().flush();
}

} // namespace cic
