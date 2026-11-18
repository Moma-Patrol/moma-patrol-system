# moma_system_monitor

系统监控包负责启动阶段管理、组件健康检查和终端状态显示。健康检查配置位于
`config/health.yaml`，启动脚本 `start_all.sh` 按以下顺序打开阶段；只有当前阶段的
所有关键组件达到健康条件后，才会继续启动下一阶段：

`environment` → `sensors` → `localization` → `base_driver` →
`navigation_robot` → `application` → `patrol` → `complete`

## 系统监控与节点健康判断

### 健康判断规则

- **节点存在**：通过 ROS master 的系统状态确认节点已经注册。配置了
  `any_node: true` 的组件，只要候选节点中存在一个即可。
- **话题健康**：监控节点必须收到消息；除特别注明外，还必须同时满足
  `max_age_sec`（最近消息最大允许年龄）和 `min_rate_hz`（最低发布频率）。
- **服务健康**：普通组件检查服务是否出现在 ROS graph 中；机械臂的
  `RobotMode` 和 `GetErrorID` 会实际进行只读调用，并检查调用结果是否持续更新。
- **TF 健康**：不仅要求 TF 存在，还要求 TF 的时间戳持续刷新。只存在一个长期不更新
  的缓存 TF 不算健康。
- **一次性话题**：配置 `once: true` 的话题只要求至少收到过一次消息，之后不再要求
  持续发布。
- **关键组件**：当前所有业务组件均为 `critical: true`。任一检查失败都会阻止所在
  阶段进入就绪状态。

### 各组件健康条件

| 阶段 | 组件/节点 | 健康条件 |
| --- | --- | --- |
| 环境检查 | `ros_master` | ROS master 可访问，能够读取 ROS graph。 |
| 传感器 | RealSense：`/camera/realsense2_camera_manager`、`/camera/realsense2_camera` | 两个节点都存在；`/camera/color/image_raw` 和 `/camera/depth/image_rect_raw` 都能收到消息，最近消息不超过 3 秒，发布频率不低于 0.1 Hz。 |
| 传感器 | Livox：`/livox_lidar_publisher2` | 节点存在；`/livox/lidar` 最近消息不超过 3 秒，发布频率不低于 0.1 Hz。 |
| 传感器 | MVS：`/mvs_trigger` 或 `/mvs_camera_trigger` | 两个候选节点至少存在一个；`/left_camera/image` 最近消息不超过 5 秒，发布频率不低于 0.1 Hz。 |
| 定位 | FAST-LIO：`/laserMapping` | 节点存在；`/Odometry` 最近消息不超过 3 秒且频率不低于 0.1 Hz；`/cloud_registered` 最近消息不超过 5 秒且频率不低于 0.1 Hz。 |
| 定位 | 全局定位：`/global_localization`、`/transform_fusion` | 两个节点都存在；不再将 `/map_to_odom` 话题作为健康约束。定位结果通过持续刷新的 `map → body` TF 和一次性的 `/initialpose` 进行确认。 |
| 定位 | 定位 TF | `map → body` TF 存在，并且 TF 持续刷新；最近一次刷新距当前不超过 3 秒。 |
| 定位 | 初始位姿 | `/initialpose` 至少成功收到过一次 `geometry_msgs/PoseWithCovarianceStamped` 消息。 |
| 底盘 | 底盘里程计 | `/odom` 最近消息不超过 3 秒，发布频率不低于 0.1 Hz。 |
| 导航 | `/move_base`、`/project_body_to_map_2d` | 两个节点都存在；`/move_base/status` 最近消息不超过 10 秒，发布频率不低于 0.01 Hz。 |
| 机械臂 | `/CRRobot`、`/cr5_robot` 或 `/cr10_robot` | 候选节点至少存在一个；`/dobot_v4_bringup/srv/RobotMode`、`/dobot_v4_bringup/srv/GetErrorID` 和 `/dobot_v4_bringup/srv/EnableRobot` 服务存在，并且只读查询结果持续更新。检测到已连接、模式为 4 且无报警时，监控会自动调用 `EnableRobot`，每 2 秒最多重试一次。 |
| 机械臂 | 机械臂状态 | `RobotStatus` 消息最近不超过 3 秒，频率不低于 0.1 Hz，且 `is_connected=true`。机械臂必须使能；当前驱动在模式 7、8 运动时可能把 `is_enable` 报为 false，因此允许模式 7、8 作为使能状态豁免。 |
| 机械臂 | 机械臂模式 | `RobotMode` 查询结果最近不超过 3 秒，模式必须是配置允许的 `5、7、8`。 |
| 机械臂 | 机械臂报警 | `GetErrorID` 查询结果最近不超过 3 秒，且返回的报警码列表必须为空；存在任意报警码即判定不健康。自动使能不会清除报警、不会自动上电，监控也不会发送 `ServoJ` 或其他运动指令探测健康状态。 |
| 应用 | HTTP bridge：`/http_ros_flask_node`、`/http_ros_worker_node` | 两个节点都存在，并且 `/robot/report/data`、`/robot/complete` 服务已注册。 |
| 应用 | 检测：`/detect_node` | 节点存在，且 `/detectPic` 服务已注册。 |
| 巡检 | `/patrol_node` | 节点存在，且 `/robot/start` 服务已注册。 |

### 健康状态含义

控制台中的组件状态含义如下：

- `STARTING`：节点或话题还没有产生有效数据，通常表示正在启动。
- `HEALTHY`：该组件的全部配置检查均通过。
- `STALE`：曾经有数据，但话题或 TF 超过允许更新时间。
- `FAILED`：关键节点、服务、模式、连接状态或报警检查失败。
- `DEGRADED`：仅适用于非关键组件；当前配置没有非关键组件。

具体失败原因会显示在控制台最近日志中，例如：
`localization_tf:tf:map->body:stale`、`robot:alarm:xxx`、
`realsense:topic:/camera/depth/image_rect_raw:no_data`。
