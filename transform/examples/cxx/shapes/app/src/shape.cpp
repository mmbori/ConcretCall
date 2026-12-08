#include "shape.h"
#include <cstdio>
namespace geo {
Shape::Shape() { std::printf("  ctor sees %s\n", name().c_str()); }
Shape::~Shape() { std::printf("  ~Shape sees %s\n", name().c_str()); }
void Shape::scale(double f, Kind k) { factor_ *= f; log("scale k=" + std::to_string((int)k)); }
void Shape::log(const std::string& msg) const { std::printf("  [%s] %s\n", name().c_str(), msg.c_str()); }
std::string Shape::describe() const {
  return name() + " area=" + std::to_string(area()) + " sides=" + std::to_string(sides());
}
Circle::Circle(double r) : r_(r) {}
double Circle::area() const { return 3.0 * r_ * r_ * factor_; }
void Circle::scale(double f, Kind k) { Shape::scale(f * 2, k); }
void Circle::log(const std::string& m) const { std::printf("  (circle log) %s\n", m.c_str()); }
Square* Square::clone() const { return new Square(*this); }
void dump(const Shape& s) { s.log("dump " + s.describe()); }
}
