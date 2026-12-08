#pragma once
#include <string>
namespace geo {
struct Point { double x, y; };

class Shape {
public:
  enum Kind { Round, Angular };
  Shape();
  virtual ~Shape();
  virtual double area() const = 0;
  virtual std::string name() const { return "shape"; }
  virtual void scale(double f, Kind k = Round);
  virtual Shape* clone() const = 0;
  std::string describe() const;
  void scale(int percent) { scale(percent / 100.0); }   // non-virtual overload
protected:
  virtual int sides() const { return 0; }
  double factor_ = 1.0;
private:
  virtual void log(const std::string& msg) const;
  friend void dump(const Shape&);
};

class Circle : public Shape {
  double r_;
public:
  explicit Circle(double r);
  double area() const override;
  std::string name() const override { return "circle"; }
  Circle* clone() const override { return new Circle(*this); }
  void scale(double f, Kind k = Angular) override;
  using Shape::scale;
private:
  void log(const std::string&) const override;
};

class Square : public Shape {
  double s_;
public:
  Square(double s) : s_(s) {}
  double area() const override { return s_ * s_ * factor_; }
  Square* clone() const override;
  int sides() const override { return 4; }
};

class Cube final : public Square {
public:
  using Square::Square;
  std::string name() const override { return "cube:" + Square::name(); }
  double area() const override { return 6 * Square::area(); }
  Cube* clone() const override { return new Cube(*this); }
};

void dump(const Shape&);
Shape* makeTri(double b, double h);
}
