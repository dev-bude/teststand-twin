#include <iostream>

#include "teststand/version.hpp"

int main() {
  std::cout << "teststand-sim " << teststand::version() << '\n';
  return 0;
}
