#include "shape.h"
namespace {
class Tri : public geo::Shape {
  double b_, h_;
public:
  Tri(double b, double h) : b_(b), h_(h) {}
  double area() const override { return 0.5 * b_ * h_ * factor_; }
  std::string name() const override { return "tri"; }
  Tri* clone() const override { return new Tri(*this); }
  int sides() const override { return 3; }
};
}
geo::Shape* geo::makeTri(double b, double h) { return new Tri(b, h); }
