//===- cic/analyze/CxxAbi.h - Itanium C++ ABI: vtables + CHA ---===//
//
// (icstat_cxx)
//
// Virtual-call support (paper §III-B, eqs. (1)-(2)):
//   - per-class vtable layout recovered from the _ZTV* globals
//     (slot table + address points),
//   - class hierarchy recovered from the RTTI (_ZTI*) structures,
//     Sub(T) as the transitive closure,
//   - SVF's own class hierarchy graph (CHGraph), built here because
//     SVFIRBuilder does not build it, used by Andersen::getVFnsFromPts and
//     by the PTS-Starved VCall fallback.
//
// A class key is the mangled type name without its _ZT? prefix:
// "_ZTV5Shape" / "_ZTI5Shape" -> "5Shape".
//
//===----------------------------------------------------------------------===//
#pragma once

#include <map>
#include <set>
#include <string>
#include <vector>

namespace llvm {
class CallBase;
class Constant;
class DataLayout;
class Function;
class GlobalVariable;
class LoadInst;
} // namespace llvm

namespace SVF {
class CHGraph;
class SVFIR;
} // namespace SVF

namespace cic {

struct VTableInfo {
    const llvm::GlobalVariable* gv = nullptr;
    std::vector<const llvm::Constant*> slots;   // flattened pointer slots
    std::vector<unsigned> addressPoints;        // index after each RTTI entry
    bool hasBody = false;                       // initializer present
};

extern SVF::CHGraph* CHG;
extern std::map<std::string, VTableInfo> VTABLES;                  // key -> vtable
extern std::map<std::string, std::set<std::string>> DIRECT_BASES;  // key -> bases
extern std::map<std::string, std::set<std::string>> SUBCLASSES;    // key -> Sub(T)
extern std::set<std::string> ALL_CLASSES;
extern std::map<std::string, std::string> VTNAME_TO_KEY;           // "_ZTV5Shape" -> "5Shape"

/// "5Shape" -> "Shape", "N3ns15InnerE" -> "ns1::Inner"; the key itself if
/// it cannot be decoded (e.g. templates).
std::string prettyClass(const std::string& key);

/// Build SVF's CHGraph and register it with the PAG.
void buildSvfCHG(SVF::SVFIR* pag);

/// Index every _ZTV* global (slot table + address points).
void buildVTableIndex();

/// Direct bases from the RTTI structures, and Sub(T) for every class.
void buildCHA();

/// Functions in slot k of the vtable of `classKey` (union over address points).
void vtableSlotTargets(const std::string& classKey, long k,
                       std::set<const llvm::Function*>& out);

/// Extract the vptr load and slot index from the IR dispatch sequence.
bool getVCallSlot(const llvm::CallBase* CB, const llvm::DataLayout& DL,
                  const llvm::LoadInst** vptrLoad, long* slot);

/// T_static(c), best effort: the receiver is `this` of the enclosing member
/// function, whose mangled name contains the class key.
std::string recoverStaticType(const llvm::CallBase* CB, const llvm::LoadInst* vptrLoad);

/// Mangled-name prefixes of the constructors / destructors of a class,
/// e.g. "5Shape" -> "_ZN5ShapeC" / "_ZN5ShapeD".
std::string ctorPrefix(const std::string& key);
std::string dtorPrefix(const std::string& key);

/// Source-level name and declaration of a class, from its DWARF
/// DICompositeType (identifier "_ZTS<key>"); falls back to prettyClass.
struct ClassDebugInfo {
    std::string name;      // qualified, "(anonymous namespace)" for unnamed ones
    std::string file;
    unsigned line = 0;
};
ClassDebugInfo classDebugInfo(const std::string& key);

} // namespace cic
