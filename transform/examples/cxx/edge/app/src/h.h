#pragma once
#include <cstdio>
#include <string>
// ---- header-only hierarchy used from two TUs, with nested classes
struct Outer {
  struct Node {
    Node() { std::printf("  Node ctor id=%d\n", id()); }
    Node(const Node& o) : val(o.val) { std::printf("  Node copy id=%d\n", id()); }
    virtual ~Node() { std::printf("  ~Node id=%d\n", id()); }
    virtual int id() const { return 0; }
    virtual int eval(int x) const noexcept { return x + val; }
    virtual int eval(double x) const { return (int)(x * 2) + val; }        // overload, separate family
    virtual void visit(void (*cb)(int), const int arr[], int) const { cb(arr[0] + id()); }
    virtual std::string kind() const = 0;
    int val = 1;
  };
  struct Leaf : Node {               // implicit copy ctor; base has a user copy ctor
    int id() const override { return 1; }
    int eval(int x) const noexcept final { return x * 10; }
    std::string kind() const override { return "leaf"; }
    ~Leaf() override { std::printf("  ~Leaf id=%d\n", id()); }
  };
  struct Twig : Node {
    int id() const override { return 2; }
    std::string kind() const override { return "twig"; }
  };
};
inline std::string Outer_kind(const Outer::Node& n) { return n.kind(); }

// ---- name hiding: Derived overrides f(int) and adds a non-virtual f(double)
struct Hb { virtual ~Hb() {} virtual const char* f(int) { return "Hb::f(int)"; } };
struct Hd : Hb { const char* f(int) override { return "Hd::f(int)"; } const char* f(double) { return "Hd::f(double)"; } };

// ---- pure virtual with a definition, single implementation
struct P { virtual ~P() {} virtual int g() const = 0; };
inline int P::g() const { return 100; }
struct Q : P { int g() const override { return P::g() + 1; } };

// ---- dynamic_cast on a hierarchy with a virtual dtor
struct A0 { virtual ~A0() {} virtual int who() const { return 0; } };
struct A1 : A0 { int who() const override { return 1; } };

// ---- unsupported: template, multiple and virtual inheritance
template <class T> struct TB { virtual ~TB() {} virtual T get() const { return T(); } };
struct TI : TB<int> { int get() const override { return 7; } };
struct M1 { virtual ~M1() {} virtual int m1() const { return 1; } };
struct M2 { virtual ~M2() {} virtual int m2() const { return 2; } };
struct MM : M1, M2 { int m1() const override { return 11; } int m2() const override { return 22; } };
struct V0 { virtual ~V0() {} virtual int v() const { return 0; } };
struct V1 : virtual V0 { int v() const override { return 1; } };

void second_tu();
