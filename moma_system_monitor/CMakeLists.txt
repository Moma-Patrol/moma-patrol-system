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
  test/fake_health_components.py
  test/test_monitor_rostest.py
  DESTINATION ${CATKIN_PACKAGE_BIN_DESTINATION}
)

install(DIRECTORY config launch
  DESTINATION ${CATKIN_PACKAGE_SHARE_DESTINATION}
)

if(CATKIN_ENABLE_TESTING)
  find_package(rostest REQUIRED)
  catkin_add_nosetests(test/test_console_view.py)
  catkin_add_nosetests(test/test_emergency_audio.py)
  catkin_add_nosetests(test/test_runtime_audio.py)
  catkin_add_nosetests(test/test_health.py)
  catkin_add_nosetests(test/test_health_config.py)
  catkin_add_nosetests(test/test_monitor_core.py)
  catkin_add_nosetests(test/test_monitor_progress.py)
  catkin_add_nosetests(test/test_start_all_library_isolation.py)
  catkin_add_nosetests(test/test_startup.py)
  add_rostest(test/test_monitor_rostest.test)
endif()
