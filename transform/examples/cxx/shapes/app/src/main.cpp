#include "shape.h"
#include "handler.h"
#include <cstdio>
#include <memory>
#include <vector>
using namespace geo;
static void show(const Shape& s) { std::printf("%s\n", s.describe().c_str()); }
int main() {
  std::vector<std::unique_ptr<Shape>> v;
  std::printf("== build\n");
  v.emplace_back(new Circle(1.0));
  v.emplace_back(new Square(2.0));
  v.emplace_back(new Cube(1.0));
  v.emplace_back(makeTri(2.0, 3.0));
  std::printf("== use\n");
  for (auto& s : v) show(*s);
  v[0]->scale(2.0);            // Circle default k = Round via Shape static type
  Circle* c = static_cast<Circle*>(v[0].get());
  c->scale(1.5);               // Circle default k = Angular
  c->scale(50);                // non-virtual int overload via using
  dump(*v[1]);
  std::printf("== clone\n");
  std::unique_ptr<Shape> k(v[2]->clone());
  show(*k);
  Cube cu(3.0); Cube cu2(cu); cu2 = cu;
  show(cu2);
  Square sq(1.0); Square sq2 = sq; show(sq2);
  std::printf("== handlers\n");
  Handler h; LoudHandler lh;
  ext::ExtBase* bases[] = {&h, &lh};
  for (auto* b : bases) b->fire(7);           // library path (vtable)
  Handler* hp = &lh;
  hp->onEvent(3);                             // app path
  std::printf("priority %d %d\n", h.priority(), hp->priority());
  std::printf("== teardown\n");
  return 0;
}
