cmake_minimum_required(VERSION 3.0.2)
project(moma_system_monitor)

find_package(catkin REQUIRED COMPONENTS
  actionlib_msgs
  diagnostic_msgs
  dobot_v4_bringup
  message_generation
  nav_msgs
  move_base_msgs
  rospy
  robot_audio_player
  sensor_msgs
  std_msgs
  std_srvs
  tf2_ros
)

catkin_python_setup()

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
    actionlib_msgs
    diagnostic_msgs
    dobot_v4_bringup
    message_runtime
    nav_msgs
    move_base_msgs
    rospy
    robot_audio_player
    sensor_msgs
    std_msgs
    std_srvs
    tf2_ros
)

catkin_install_python(PROGRAMS
  scripts/system_monitor_node.py
  scripts/monitor_ctl.py
  scripts/console_monitor.py
  scripts/audio_announce.py
  scripts/runtime_audio_node.py
  DESTINATION ${CATKIN_PACKAGE_BIN_DESTINATION}
)

install(DIRECTORY config launch
  DESTINATION ${CATKIN_PACKAGE_SHARE_DESTINATION}
)

install(PROGRAMS scripts/stop_system.sh
  DESTINATION ${CATKIN_PACKAGE_BIN_DESTINATION}
)
