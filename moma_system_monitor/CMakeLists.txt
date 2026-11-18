cmake_minimum_required(VERSION 3.0.2)
project(moma_system_monitor)

find_package(catkin REQUIRED COMPONENTS
  diagnostic_msgs
  message_generation
  rospy
  std_msgs
  tf2_ros
)

add_message_files(
  FILES
    ComponentHealth.msg
    StartupState.msg
)

add_service_files(
  FILES
    BeginStage.srv
    WaitUntilReady.srv
    GetHealth.srv
)

generate_messages(
  DEPENDENCIES
    std_msgs
)

catkin_package(
  CATKIN_DEPENDS
    diagnostic_msgs
    message_runtime
    rospy
    std_msgs
    tf2_ros
)

catkin_install_python(PROGRAMS
  scripts/system_monitor_node.py
  scripts/monitor_ctl.py
  scripts/console_monitor.py
  DESTINATION ${CATKIN_PACKAGE_BIN_DESTINATION}
)

install(DIRECTORY config launch
  DESTINATION ${CATKIN_PACKAGE_SHARE_DESTINATION}
)
