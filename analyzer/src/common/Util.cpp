//===- src/common/Util.cpp - Small helpers --------------------------------===//
//
// (icstat)
//
//===----------------------------------------------------------------------===//
#include "cic/common/Util.h"

#include "llvm/IR/DebugInfoMetadata.h"
#include "llvm/IR/Function.h"
#include "llvm/IR/Instruction.h"

#include <cstdio>

using namespace llvm;

namespace cic {

std::string jsonEsc(const std::string& s) {
    std::string o;
    o.reserve(s.size() + 8);
    for (char c : s) {
        switch (c) {
        case '"':  o += "\\\""; break;
        case '\\': o += "\\\\"; break;
        case '\n': o += "\\n";  break;
        case '\r': o += "\\r";  break;
        case '\t': o += "\\t";  break;
        default:
            if ((unsigned char)c < 0x20) {
                char b[8];
                snprintf(b, sizeof(b), "\\u%04x", (unsigned)(unsigned char)c);
                o += b;
            } else {
                o += c;
            }
        }
    }
    return o;
}

bool startsWith(const std::string& s, const std::string& p) {
    return s.size() >= p.size() && s.compare(0, p.size(), p) == 0;
}

std::string funcFile(const Function* F) {
    if (!F) return "";
    if (DISubprogram* sp = F->getSubprogram()) {
        std::string f = sp->getFilename().str();
        if (!f.empty() && f[0] == '/') return f;
        std::string d = sp->getDirectory().str();
        return d.empty() ? f : (d + "/" + f);
    }
    return "";
}

std::string instLoc(const Instruction* I) {
    if (!I) return "";
    if (const DebugLoc& dl = I->getDebugLoc()) {
        if (DILocation* L = dl.get()) {
            std::string f = L->getFilename().str();
            std::string d = L->getDirectory().str();
            std::string p = (!f.empty() && f[0] == '/') ? f
                            : (d.empty() ? f : d + "/" + f);
            return p + ":" + std::to_string(L->getLine());
        }
    }
    return funcFile(I->getFunction()) + ":0";
}

} // namespace cic
