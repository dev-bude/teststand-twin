cmake_minimum_required(VERSION 3.20)
project(teststand_sim VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(MSVC)
  add_compile_options(/W4 /WX)
else()
  add_compile_options(-Wall -Wextra -Werror)
endif()

add_library(simcore src/version.cpp)
target_include_directories(simcore PUBLIC include)
target_compile_definitions(simcore PUBLIC TESTSTAND_SIM_VERSION="${PROJECT_VERSION}")

add_executable(teststand-sim src/main.cpp)
target_link_libraries(teststand-sim PRIVATE simcore)

include(CTest)
if(BUILD_TESTING)
  include(FetchContent)
  FetchContent_Declare(googletest
    URL https://github.com/google/googletest/archive/refs/tags/v1.15.2.tar.gz)
  set(gtest_force_shared_crt ON CACHE BOOL "" FORCE)
  set(INSTALL_GTEST OFF CACHE BOOL "" FORCE)
  FetchContent_MakeAvailable(googletest)
  add_executable(sim_tests tests/test_version.cpp)
  target_link_libraries(sim_tests PRIVATE simcore GTest::gtest_main)
  include(GoogleTest)
  gtest_discover_tests(sim_tests)
endif()
