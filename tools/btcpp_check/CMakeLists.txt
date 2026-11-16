cmake_minimum_required(VERSION 3.16)
project(btcpp_check LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()

find_package(behaviortree_cpp REQUIRED)

add_executable(btcpp_check btcpp_check.cpp)
if(TARGET BT::behaviortree_cpp)
  target_link_libraries(btcpp_check BT::behaviortree_cpp)
else()
  target_link_libraries(btcpp_check behaviortree_cpp::behaviortree_cpp)
endif()
