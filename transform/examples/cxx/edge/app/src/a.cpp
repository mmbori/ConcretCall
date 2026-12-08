#include "h.h"
static void pr(int v) { std::printf("  visit cb %d\n", v); }
int main() {
  std::printf("== nodes\n");
  Outer::Leaf l; Outer::Twig t;
  Outer::Leaf l2(l);                       // implicit copy of Leaf (Node has a user copy ctor)
  Outer::Node* ns[] = {&l, &t, &l2};
  int arr[2] = {5, 6};
  for (auto* n : ns) {
    std::printf("%s id=%d eval(i)=%d eval(d)=%d\n", Outer_kind(*n).c_str(), n->id(), n->eval(3), n->eval(1.5));
    n->visit(pr, arr, 2);
  }
  Outer::Node& r1 = l; Outer::Node& r2 = t;
  r1 = r2;                                 // assignment must not change the dynamic type
  std::printf("after assign: %s %d\n", r1.kind().c_str(), r1.id());
  std::printf("== hiding\n");
  Hd d; Hb* hb = &d;
  std::printf("%s %s %s\n", d.f(1), d.f(1.0), hb->f(1));
  std::printf("== pure with body\n");
  Q q; P* p = &q;
  std::printf("%d\n", p->g());
  std::printf("== dynamic_cast\n");
  A1 a1; A0* a0 = &a1;
  std::printf("%d %d\n", a0->who(), dynamic_cast<A1*>(a0) ? 1 : 0);
  std::printf("== unsupported\n");
  TI ti; MM mm; V1 v1;
  TB<int>* tb = &ti; M2* m2 = &mm; V0* v0 = &v1;
  std::printf("%d %d %d\n", tb->get(), m2->m2(), v0->v());
  second_tu();
  std::printf("== end\n");
}
