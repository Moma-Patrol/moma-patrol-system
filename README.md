# MOMA Patrol System

[中文](README.zh-CN.md) | [English](README.MD)

广州机车巡检系统工作空间。

本仓库只将各功能包作为 Git submodule 纳入管理。

## 子模块分支自动切换

克隆并初始化子模块后，在主仓库根目录执行一次：

```bash
sh .githooks/install.sh
# 首次按当前 .gitmodules 同步各仓库的分支
sh .githooks/post-checkout HEAD HEAD 1
```

以后使用普通的 `git switch <分支>`，hook 会读取切换后的 `.gitmodules`，
将其中配置了 `branch` 的仓库切换到对应分支；没有配置的跳过。
`branch = .` 表示跟随主仓库同名分支。这里只处理本层配置，不递归处理嵌套子模块。
不需要添加 `--recurse-submodules`，避免同时按主仓库记录的提交检出子模块。

hook 不自动拉取或更新分支。本地目标分支不存在时，会从已有的 `origin/<分支>`
创建跟踪分支；远程引用缺失时，请在对应仓库执行 `git fetch origin`，再重新同步。
尚未初始化的仓库会报错跳过。未提交的修改阻止切换时不会强制覆盖；
此时主仓库及部分子模块可能已切换成功，需要查看报错后重新同步。

请将 `.gitmodules` 和 `.githooks/` 一起提交，并确保需要使用此规则的各主仓库分支都有这些文件。
Git 不会在 clone 后自动安装 hook，每位使用者需要执行一次上述安装命令。
按分支切换可能使子模块提交不同于主仓库记录的提交，因此 `git status` 中可能显示子模块已修改。

所有使用但**不会修改**的第三方软件包（例如硬件驱动）应放置在 `3rd/` 目录下。

建议将本仓库放置在 ROS 工作空间的 `src/` 目录中：

```bash
# 克隆主仓库，并同时初始化所有 Git 子模块
git clone --recurse-submodules \
  https://github.com/yangzhaofeng496/moma-patrol-system.git

# 进入 ROS 工作空间源码目录
cd moma-patrol-system

# 加载 ROS 1 Noetic 环境
source /opt/ros/noetic/setup.bash

# 更新 rosdep 依赖索引
rosdep update

# 安装工作区依赖
rosdep install \
  --from-paths src \
  --ignore-src \
  --rosdistro noetic \
  -r -y

# 使用全部 CPU 并行编译，并指定 ROS 1
catkin_make \
  -j$(nproc) \
  -l$(nproc) \
  --cmake-args -DROS_EDITION=ROS1

# 加载当前工作空间环境
source devel/setup.bash

# 安装 Git LFS
sudo apt install -y git-lfs
git lfs install

# 进入 detect 包并下载大模型文件
cd src/moma-patrol-system/detect
git lfs pull
```

> [!TIP]
> 如果克隆时没有使用 `--recurse-submodules`，可以执行：
>
> ```bash
> git pull
> git submodule update --init --recursive
> ```
>
> 或者：
>
> ```bash
> git pull --recurse-submodules
> ```

## 系统监控与节点健康判断

系统监控包为 `moma_system_monitor`，健康检查配置位于
`moma_system_monitor/config/health.yaml`。启动脚本 `start_all.sh` 按以下顺序
打开阶段；只有当前阶段的所有关键组件达到健康条件后，才会继续启动下一阶段：

`environment` → `sensors` → `localization` → `base_driver` →
`navigation_robot` → `application` → `patrol` → `complete`

### 判断规则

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

## Git 命令说明

以下命令默认在当前本地仓库的根目录执行。

以 `battery` 为例，其仓库地址为：
`https://github.com/Lucid-A/lebang_battery_driver.git`。

> [!IMPORTANT]
> 编写提交信息时，请遵循
> [Conventional Commits 规范](https://www.conventionalcommits.org/en/v1.0.0/)。
> 如有需要，可以使用 LLM 帮助将提交信息修改为规范格式。

> [!IMPORTANT]
> 提交后请使用 `git push` 将提交推送到远程仓库。
> 建议在推送前先执行 `pull`，并及时解决可能出现的冲突。

### 添加 Submodule

```bash
git submodule add https://github.com/Lucid-A/lebang_battery_driver.git battery
git add battery .gitmodules
git commit -m "chore(battery): add battery driver submodule"
```

> [!TIP]
> 虽然远程仓库名称是 `lebang_battery_driver`，但可以在本工作空间中将它命名为 `battery`。

### 移动 Submodule

```bash
git mv battery 3rd/battery
git add 3rd/battery .gitmodules
git commit -m "chore(battery): move battery to 3rd/battery"
```

### 更新 Submodule 到指定版本

```bash
git -C 3rd/battery fetch
git -C 3rd/battery checkout <commit-hash>
git add 3rd/battery
git commit -m "chore(battery): update battery to <short-hash>"
```

> [!NOTE]
> 此时不需要再次执行 `git add .gitmodules`。

> [!TIP]
> 可以使用 `git submodule update --remote` 更新到远程仓库的最新版本。

### 删除 Submodule

```bash
git submodule deinit -f 3rd/battery # 删除本地工作空间中的注册信息和文件
git rm -f 3rd/battery               # 删除父仓库中的 submodule 引用
rm -rf .git/modules/3rd/battery     # 删除已删除 submodule 的本地缓存
git commit -m "chore: remove <repo> submodule"
```

## 各功能包的 README

### 机器人厂商提供

- [电池信息发布节点](https://github.com/Lucid-A/lebang_battery_driver/blob/6e3a86be3d8b97b30107e738b974ca5d68297a82/readme.md)

### 传感器驱动

- [Livox MID360 驱动](https://github.com/Lucid-A/livox_ros_driver2/blob/Guangtie/README.md)
