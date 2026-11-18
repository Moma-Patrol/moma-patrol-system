# 机械臂安全健康检查设计

## 目标

将机械臂健康判断从“ROS 节点和服务存在”升级为“驱动连接正常、状态消息正常、机械臂已使能、当前模式允许工作且没有控制器报警”。监控器只做被动读取，不主动发送任何 `ServoJ` 或其他运动指令。

## 范围

- 检查 `/dobot_v4_bringup/msg/RobotStatus` 的连接状态和使能状态。
- 只读调用 `/dobot_v4_bringup/srv/RobotMode` 获取当前模式。
- 只读调用 `/dobot_v4_bringup/srv/GetErrorID` 获取控制器报警码。
- 检查状态消息和只读服务是否超时或调用失败。
- 将报警码、模式、连接状态、使能状态显示在健康详情和控制台日志中。
- 启动阶段中，机械臂组件只有在上述检查全部通过时才允许进入下一阶段。

## 明确不做

- 监控器不发送 `ServoJ`、`EnableRobot`、`DisableRobot`、`ClearError` 或任何会改变机械臂状态的指令。
- 不通过“零位移 ServoJ”做主动探测。
- 不把可写或运动服务（例如 `EnableRobot`、`ServoJ`）注册成功当作机械臂控制器正常。
- 不在本次修改中伪造或推断 ServoJ 的运动完成结果；运动执行结果由实际业务调用方负责处理。

## 判定规则

机械臂为 `HEALTHY` 必须同时满足：

1. `RobotStatus` 消息在允许时间内持续到达。
2. `RobotStatus.is_connected == true`。
3. 机械臂处于使能状态：空闲模式要求 `RobotStatus.is_enable == true`；当前驱动在运行/单步运动模式 `7/8` 时该字段仍可能为 `false`，此时以允许的 `RobotMode` 作为使能依据。
4. `RobotMode` 服务可调用且返回模式为允许工作模式（当前驱动定义为 `5/7/8`）。
5. `RobotMode` 不为错误或碰撞模式（当前驱动定义为 `9/11`）。
6. `GetErrorID` 服务可调用且返回报警码为空；任何非零报警码都判定为不健康。

状态超时、服务调用失败、断连、未使能、异常模式和报警均判定为 `FAILED`，并保留具体原因。

## 实现边界

当前驱动已提供：

- `dobot_v4_bringup/RobotStatus`：`is_enable`、`is_connected`。
- `/dobot_v4_bringup/msg/RobotStatus`：状态话题。
- `/dobot_v4_bringup/srv/RobotMode`：返回 `mode` 和 `res`，实际模式在 `res`。
- `/dobot_v4_bringup/srv/GetErrorID`：返回 `error_id[]` 和 `res`。

监控器将机械臂检查作为一个专用健康检查接入现有组件健康框架，保留节点检查和只读 `RobotMode`/`GetErrorID` 服务检查，同时增加上述语义状态检查。

## 方案选择

- 方案 A：被动订阅状态 + 只读查询模式和报警。安全，不会让监控器产生运动；本设计采用此方案。
- 方案 B：主动发送 ServoJ 探测。存在误动作风险，放弃。
- 方案 C：改造底层驱动增加统一健康接口。完整但改动范围更大，暂不采用。

## 验收标准

- 机械臂报警码非空时，组件不是 `HEALTHY`，启动阶段不能继续。
- `RobotStatus.is_connected == false` 或消息超时时，组件不是 `HEALTHY`。
- `RobotStatus.is_enable == false` 时，组件不是 `HEALTHY`。
- `RobotMode` 返回错误、碰撞或其他不允许模式时，组件不是 `HEALTHY`。
- `GetErrorID` 服务失败时，组件不是 `HEALTHY`。
- 监控器源码中不存在主动调用 `ServoJ` 的逻辑。
- 健康详情包含可诊断的模式、报警码、连接和使能状态。

## 定位健康补充条件

定位阶段还要求：

- `map -> body` TF 必须存在，并且其最新 TF 时间戳持续变化；超过 3 秒没有新的 TF 更新时判定为 `STALE`。
- `/initialpose` 必须至少收到过一次 `geometry_msgs/PoseWithCovarianceStamped` 消息；这是一次性初始化事件，收到后不要求持续发布。

监控器只观察 TF 和 `/initialpose`，不会发布或伪造 `map -> body` TF。
