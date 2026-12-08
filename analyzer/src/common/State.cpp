//===- src/common/State.cpp - Shared analysis state -----------------------===//


#include "cic/common/State.h"

namespace cic {

std::vector<SiteRec> SITES;
std::map<const llvm::CallBase*, size_t> SITE_IDX;

const llvm::Module* MOD = nullptr;
std::vector<const llvm::Function*> FUNCS;
std::map<std::string, const llvm::Function*> FUNC_BY_NAME;

bool SCOPE_DISABLED = false;
bool MODULE_HAS_CXX = false;

} // namespace cic
