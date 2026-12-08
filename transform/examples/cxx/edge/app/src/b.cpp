#include "h.h"
void second_tu() {
  std::printf("== second tu\n");
  Outer::Twig t;
  Outer::Node* n = &t;
  std::printf("%s %d\n", n->kind().c_str(), n->eval(2));
}
