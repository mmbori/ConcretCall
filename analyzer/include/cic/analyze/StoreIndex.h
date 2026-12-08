//===- cic/analyze/StoreIndex.h - Function-address store index -*- C++ -*-===//
//
// (icstat)
//
// A syntactic index of every place a function address is written to memory,
// collected from both dynamic stores and static global initializers.
//
//   STORE_IDX     : (container, byte offset) -> functions stored in that slot
//   CONTAINER_IDX : container -> functions stored anywhere in it
//                   (field-insensitive)
//   TYPE_IDX      : function type -> address-taken functions of that type
//
// A container is named either "@<global>" or "%<struct type>".
//
// UNSAFE_FIELD / UNSAFE_CONTAINER mark slots whose index may be incomplete
// (memcpy/memmove/memset destinations, whole-struct assignments, stores of
// pointers of unknown origin, imprecise offsets). The B-1 field filter
// (reduce/FieldFilter) is applied only to slots without such a mark, so that
// it never removes a real target because of an incomplete index.
//
// The same index drives Field-Collapse recovery in Stage 2
// (classify/BackwardSlice).
//
//===----------------------------------------------------------------------===//
#pragma once

#include <cstdint>
#include <map>
#include <set>
#include <string>
#include <utility>
#include <vector>

namespace llvm {
class DataLayout;
class Function;
class FunctionType;
class Value;
} // namespace llvm

namespace cic {

using FieldKey = std::pair<std::string, uint64_t>;

extern std::map<FieldKey, std::set<const llvm::Function*>> STORE_IDX;
extern std::map<std::string, std::set<const llvm::Function*>> CONTAINER_IDX;
extern std::map<llvm::FunctionType*, std::set<const llvm::Function*>> TYPE_IDX;

extern std::set<FieldKey> UNSAFE_FIELD;
extern std::set<std::string> UNSAFE_CONTAINER;

/// Derive (container, offset) keys for a pointer by walking constant GEPs
/// and bitcasts back to a global or a named struct type.
///   out        : precise keys (offset fully determined)
///   containers : container names only (field-insensitive fallback)
///   imprecise  : set if some GEP has a non-constant index
/// Returns true if at least one key or container was found.
bool fieldKeyOf(const llvm::Value* ptr, const llvm::DataLayout& DL,
                std::vector<FieldKey>& out,
                std::vector<std::string>& containers,
                bool& imprecise);

/// Build STORE_IDX / CONTAINER_IDX / TYPE_IDX and the UNSAFE_* marks over
/// the whole module. Must run before Stage 1b and Stage 2.
void buildStoreIndex();

} // namespace cic
