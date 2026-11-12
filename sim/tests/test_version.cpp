#include <gtest/gtest.h>

#include "teststand/version.hpp"

TEST(Version, IsNotEmpty) { EXPECT_FALSE(teststand::version().empty()); }
