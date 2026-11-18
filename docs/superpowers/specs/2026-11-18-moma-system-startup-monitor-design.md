# MOMA 系统严格启动与控制台监控设计

## 1. 目标与背景

当前 `start_all.sh` 通过 tmux 启动传感器、定位、导航、机械臂和应用节点，并使用固定时长的 `sleep` 作为启动间隔。固定等待无法判断节点是否真正注册、硬件是否可用、topic 是否开始发布数据，因此会产生启动竞态。

本设计新增 `moma_system_monitor` ROS1 包，并将启动流程改为基于就绪条件的阶段式 SOP，同时提供 tmux 中的终端监控界面，实时显示当前启动阶段、组件健康状态、等待条件和失败原因。

## 2. 目标

- 移除 `start_all.sh` 中用于启动依赖的固定 `sleep`。
- 按明确阶段启动系统，上一阶段未就绪时禁止进入下一阶段。
- 监控关键 ROS 节点、topic、service、action 和 TF。
- 在终端界面实时显示当前阶段和每个组件的状态。
- 启动失败时给出具体阻塞条件，并停止后续阶段。
- 保留现有 tmux 调试方式和日志窗口。

## 3. 非目标与安全边界

- 第一版不自动重启机械臂、雷达或相机等硬件节点。
- 第一版不修改所有已有业务节点来强制加入原生 heartbeat。
- 监控包不直接发送机械臂运动、急停或巡检控制指令。
- 不把“进程存在”直接等同于“业务健康”。
- 暂不引入 Web 前端；终端监控使用 Python `curses`，后续可复用同一状态接口接入 Web。

## 4. 现状与约束

当前 `start_all.sh` 启动内容大致如下：

```text
传感器窗口：RealSense、Livox、robot_driver
定位导航窗口：moma_localize、move_base、Dobot
应用窗口：HTTP bridge、detect、patrol
相机窗口：MVS camera_stream
```

现有依赖关系要求：

```text
环境检查
  -> 传感器（RealSense、Livox、MVS）
  -> 定位（FAST_LIO、地图、全局定位、TF）
  -> 导航与机械臂（move_base、Dobot）
  -> 应用（HTTP bridge、detect）
  -> patrol
```

MVS 相机应归入传感器阶段，检测节点必须在图像 topic 就绪后启动。`patrol` 应最后启动，因为它依赖导航 action、机械臂 service、检测 service 和 HTTP bridge service。

## 5. 方案选择

### 方案 A：保留 tmux，Shell 编排，ROS 包提供就绪门和健康监控（采用）

`start_all.sh` 仍负责创建 tmux 窗口和启动命令，但每个阶段开始前向监控包报告阶段，随后调用阻塞式 `wait_until_ready` 服务。监控包负责判断就绪条件并发布状态。

优点：改动范围可控、保留现有调试方式、适合现有 conda 和 MVS 命令；缺点是启动编排仍有一部分在 Shell 中。

### 方案 B：ROS 包同时负责所有进程启动和健康监控

由集中式 supervisor 统一启动 launch、Python 和硬件进程。

优点：状态和进程生命周期集中；缺点是需要重构现有直接 `rosrun`、conda 环境和 tmux 日志管理，第一阶段改动较大。

### 方案 C：仅合并为一个 ROS launch

通过 `<include>`、`required` 和 `respawn` 组合所有 launch。

不采用：ROS1 XML launch 无法可靠表达“等待 topic 首帧、service 可调用或 TF 建立后再启动”的条件，仍然会留下竞态。

## 6. 总体架构

```text
start_all.sh
    |
    | begin_stage / wait_until_ready
    v
moma_system_monitor
    |-- health_monitor_node.py
    |-- startup_state_node.py
    |-- console_monitor.py
    |-- config/health.yaml
    |-- msg/ComponentHealth.msg
    |-- msg/StartupState.msg
    |-- srv/WaitUntilReady.srv
    |-- launch/monitor.launch
    v
ROS graph: nodes / topics / services / actions / TF
```

监控节点是启动状态的唯一事实来源。控制台订阅结构化状态，不通过解析 Shell 日志推断当前阶段。

## 7. 启动阶段与就绪条件

### 阶段 0：环境检查

- ROS Master 可连接。
- workspace `devel/setup.bash` 存在且可 source。
- 必需脚本、launch 和依赖包可解析。
- 监控节点成功启动。

### 阶段 1：传感器

- RealSense 节点注册，关键图像 topic 有数据。
- Livox 节点注册，关键点云或 IMU topic 有数据。
- MVS 相机节点注册，关键图像 topic 有数据。
- 必要时检查消息时间新鲜度和最低发布频率。

### 阶段 2：定位

- FAST_LIO 的 `laserMapping` 节点在线。
- `/Odometry` 和 `/cloud_registered` 等关键 topic 有数据。
- 地图发布和全局定位节点在线。
- 关键 TF（至少 `map -> odom`，以及定位链路所需 TF）已建立。

### 阶段 3：导航与机械臂

- Dobot 节点在线。
- 必需机械臂 service 已注册。
- `move_base` 节点和 action server 可用。
- 导航所需的地图、里程计、扫描和 TF 仍然健康。

### 阶段 4：应用

- HTTP bridge 的 ROS service 已注册。
- detect 节点在线，`/detectPic` 可调用。
- 报告和任务完成 service 可用。

### 阶段 5：系统就绪

- 所有 critical 组件为 `HEALTHY`。
- 监控节点发布整体 `HEALTHY`。
- 控制台显示启动完成和总耗时。

## 8. 健康状态模型

组件状态固定为：

```text
NOT_STARTED -> STARTING -> READY -> HEALTHY
                         \-> FAILED
HEALTHY -> DEGRADED -> STALE / FAILED
```

健康判断分三层：

1. **Liveness**：节点是否注册、XML-RPC 是否可响应。
2. **Readiness**：topic、service、action、TF 是否具备。
3. **Data health**：消息是否持续更新、时间是否新鲜、频率是否满足配置。

组件配置使用 YAML 保存节点名、关键 topic、service、action、TF、超时、最低频率和 `critical` 标志。critical 组件失败会阻止后续启动；非 critical 组件可显示为 `DEGRADED`。

## 9. 控制台监控界面

新增一个 tmux 窗口 `monitor`，由 `console_monitor.py` 使用 Python `curses` 绘制，不引入额外 Web 依赖。

界面必须显示：

- 系统整体状态：`STARTING`、`HEALTHY`、`DEGRADED`、`FAILED`。
- 当前阶段编号、阶段名称、阶段耗时和整体耗时。
- 所有阶段的完成、进行中、等待和失败状态。
- 组件名称及其健康状态。
- 当前等待的节点、topic、service、action 或 TF。
- 最近错误和超时原因。
- 系统完成时的启动总耗时。

建议界面布局：

```text
标题与整体状态
当前阶段与进度
阶段列表
组件状态表
当前等待条件
最近错误与日志摘要
```

监控界面的刷新由 ROS 定时器或 `rospy.Rate` 驱动，只用于刷新画面，不作为启动延迟机制。

## 10. ROS 接口

### Topic

- `/moma_system/startup_state`：当前启动阶段和阶段状态。
- `/moma_system/component_health`：各组件健康状态。
- `/moma_system/diagnostics`：兼容 `diagnostic_msgs/DiagnosticArray` 的诊断信息。

### Service

- `/moma_system/begin_stage`：由 `start_all.sh` 通知阶段开始。
- `/moma_system/wait_until_ready`：阻塞等待指定阶段满足就绪条件，带超时和失败原因。
- `/moma_system/get_health`：查询完整健康状态。

`StartupState` 至少包含：阶段 ID、阶段名称、总阶段数、状态、开始时间、当前等待项、错误说明和完成百分比。

## 11. 失败处理

- 阶段等待超过配置超时后进入 `FAILED`。
- `start_all.sh` 不再启动后续阶段。
- 控制台将失败阶段和具体检查项标红。
- 输出对应 tmux pane 和日志文件位置。
- 不自动重启机械臂等高风险节点。
- 未来可为非关键软件节点增加受控重试，但必须单独设计安全策略。

## 12. 验收标准

- `start_all.sh` 不再使用固定 `sleep` 作为阶段启动条件。
- 延迟启动传感器时，后续阶段不会提前启动。
- 相机无图像时，detect 阶段不会被判定为就绪。
- 缺失关键 TF、topic 或 service 时，流程会在对应阶段停止并显示原因。
- 终端监控界面能实时显示当前阶段和各组件状态。
- 任意关键节点退出后，健康状态在配置的检测周期内变为 `FAILED` 或 `STALE`。
- 所有阶段通过后，系统显示 `HEALTHY`。
- 现有 tmux 日志和调试方式保留。

## 13. 后续实现边界

实现时先创建 `moma_system_monitor` 包、消息/服务接口、健康配置和终端监控，再改造 `start_all.sh` 的阶段编排。已有业务节点不在第一阶段大范围改造；确认外部健康判断稳定后，再考虑为关键节点加入原生 heartbeat。
