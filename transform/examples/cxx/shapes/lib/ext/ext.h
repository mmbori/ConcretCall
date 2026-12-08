#pragma once
#include <cstdio>
namespace ext {
// "library" class: outside the application directory
class ExtBase {
public:
  virtual ~ExtBase() {}
  virtual void onEvent(int code) = 0;
  virtual const char* tag() const { return "ext"; }
  void fire(int code) { std::printf("[lib] fire %s\n", tag()); onEvent(code); }
};
}
