cmake_minimum_required(VERSION 3.18)
project(concretcall_analyzer LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

# ---------------------------------------------------------------------------
# Inputs (CMake cache variables or environment variables, as set by SVF's
# build.sh):
#   SVF_DIR   SVF source/install root
#   LLVM_DIR  LLVM root, or <llvm>/lib/cmake/llvm
#   Z3_DIR    Z3 root (only needed when SVF's CMake package is not found)
# ---------------------------------------------------------------------------
foreach(_v SVF_DIR LLVM_DIR Z3_DIR)
  if(NOT ${_v} AND DEFINED ENV{${_v}})
    set(${_v} "$ENV{${_v}}")
  endif()
endforeach()

# ---- LLVM -----------------------------------------------------------------
find_package(LLVM REQUIRED CONFIG
  HINTS "${LLVM_DIR}" "${LLVM_DIR}/lib/cmake/llvm")
message(STATUS "LLVM ${LLVM_PACKAGE_VERSION} (${LLVM_DIR})")

separate_arguments(_llvm_defs NATIVE_COMMAND "${LLVM_DEFINITIONS}")
add_definitions(${_llvm_defs})
include_directories(SYSTEM ${LLVM_INCLUDE_DIRS})
link_directories(${LLVM_LIBRARY_DIRS})
if(NOT LLVM_ENABLE_RTTI)
  add_compile_options(-fno-rtti)
endif()

if(LLVM_LINK_LLVM_DYLIB)
  set(ICSTAT_LLVM_LIBS LLVM)
else()
  llvm_map_components_to_libnames(ICSTAT_LLVM_LIBS
    analysis bitwriter core instcombine instrumentation ipo irreader
    linker scalaropts support target transformutils)
endif()

# ---- SVF ------------------------------------------------------------------
# Prefer SVF's exported CMake package; fall back to a source-tree build
# (<SVF_DIR>/Release-build).
find_package(SVF CONFIG QUIET HINTS "${SVF_DIR}")

if(SVF_FOUND)
  message(STATUS "SVF ${SVF_VERSION} (CMake package)")
  set(ICSTAT_SVF_LIBS SVF::SvfLLVM SVF::SvfCore)
else()
  if(NOT SVF_DIR)
    message(FATAL_ERROR "SVF not found: set SVF_DIR to the SVF root directory")
  endif()
  if(NOT SVF_BUILD_DIR)
    if(CMAKE_BUILD_TYPE STREQUAL "Debug")
      set(SVF_BUILD_DIR "${SVF_DIR}/Debug-build")
    else()
      set(SVF_BUILD_DIR "${SVF_DIR}/Release-build")
    endif()
  endif()
  message(STATUS "SVF (source tree) : ${SVF_DIR}, build dir ${SVF_BUILD_DIR}")

  include_directories(SYSTEM
    "${SVF_DIR}/svf/include"
    "${SVF_DIR}/svf-llvm/include"
    "${SVF_BUILD_DIR}/include"
    "${SVF_BUILD_DIR}/svf/include"
    "${SVF_BUILD_DIR}/svf-llvm/include")

  find_library(SVF_LLVM_LIB NAMES SvfLLVM
    HINTS "${SVF_BUILD_DIR}/lib" "${SVF_BUILD_DIR}/svf-llvm" REQUIRED)
  find_library(SVF_CORE_LIB NAMES SvfCore
    HINTS "${SVF_BUILD_DIR}/lib" "${SVF_BUILD_DIR}/svf" REQUIRED)
  find_library(Z3_LIB NAMES z3
    HINTS "${Z3_DIR}" PATH_SUFFIXES bin lib lib64 REQUIRED)

  set(ICSTAT_SVF_LIBS ${SVF_LLVM_LIB} ${SVF_CORE_LIB} ${Z3_LIB})
endif()

# ---- analyzer library + executables ---------------------------------------
#   icstat      : C programs (function-pointer calls)
#   icstat_cxx  : C++ programs (function-pointer + virtual calls)
add_library(cic_core STATIC
  src/common/Options.cpp
  src/common/OptionsCxx.cpp
  src/common/Scope.cpp
  src/common/State.cpp
  src/common/Util.cpp

  src/analyze/ProgramLoader.cpp
  src/analyze/StoreIndex.cpp
  src/analyze/CalleeOrigin.cpp
  src/analyze/CallSiteCollector.cpp
  src/analyze/CxxAbi.cpp
  src/analyze/CxxCallSiteCollector.cpp

  src/reduce/SignatureFilter.cpp
  src/reduce/FieldFilter.cpp
  src/reduce/Refine.cpp

  src/classify/Reachability.cpp
  src/classify/BackwardSlice.cpp
  src/classify/Recovery.cpp
  src/classify/VCallRecovery.cpp
  src/classify/Report.cpp
)
target_include_directories(cic_core PUBLIC "${CMAKE_CURRENT_SOURCE_DIR}/include")
target_link_libraries(cic_core PUBLIC ${ICSTAT_SVF_LIBS} ${ICSTAT_LLVM_LIBS})
find_package(Threads)
if(Threads_FOUND)
  target_link_libraries(cic_core PUBLIC Threads::Threads ${CMAKE_DL_LIBS})
endif()

add_executable(icstat src/main.cpp)
target_link_libraries(icstat PRIVATE cic_core)

add_executable(icstat_cxx src/main_cxx.cpp)
target_link_libraries(icstat_cxx PRIVATE cic_core)
