#pragma once
#include <ext/ext.h>
#include <cstdio>
class Handler : public ext::ExtBase {
public:
  void onEvent(int code) override { std::printf("  Handler::onEvent %d (%s)\n", code, tag()); }
  const char* tag() const override { return "handler"; }
  virtual int priority() const { return 1; }
};
class LoudHandler : public Handler {
public:
  void onEvent(int code) override { std::printf("  LOUD "); Handler::onEvent(code * 10); }
  int priority() const override { return 9; }
};
