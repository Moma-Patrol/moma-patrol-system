# 机械臂安全健康检查 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** 将机械臂健康判定升级为基于连接、使能、RobotMode、RobotStatus 和控制器报警码的纯被动检查。

**Architecture:** 在现有健康评估器中增加 `RobotSnapshot` 语义检查；ROS 适配层订阅 `RobotStatus`，只读轮询 `RobotMode` 和 `GetErrorID`，再把结果交给通用启动状态机。监控器不调用 `ServoJ` 或任何改变机械臂状态的服务。

**Tech Stack:** ROS Noetic、Python 3、rospy、现有 `moma_system_monitor` 健康评估框架、Dobot `dobot_v4_bringup` 消息和服务。

**Spec:** `docs/superpowers/specs/2026-11-18-robot-health-safety-design.md`

## Global Constraints

- 机械臂报警码非空、未连接、未使能、状态超时、异常模式或只读查询失败时不得判定为 `HEALTHY`。
- 允许工作模式为 `5/7/8`。
- 监控器不得发送 `ServoJ`、`EnableRobot`、`DisableRobot`、`ClearError` 或其他运动/控制指令。
- 保留现有节点、Topic、Service 的基础检查。

## Review Focus

- 报警服务返回多个非零错误码时，所有错误码都应出现在诊断信息中；由 Task 1 测试。
- RobotStatus、RobotMode 或 GetErrorID 数据超时时，不能沿用旧的 healthy 状态；由 Task 1 和 Task 2 测试。
- 未使能但模式值看起来正常时，仍必须失败；由 Task 1 测试。
- ROS 服务暂不可用时，监控节点不能崩溃；由 Task 2 的语法/静态检查和运行逻辑覆盖。
- 代码中不能出现主动 ServoJ 探测调用；由 Task 3 静态检查覆盖。

---

### Task 1: Add pure robot health evaluation

**Files:**
- Modify: `moma_system_monitor/src/moma_system_monitor/health.py`
- Test: `moma_system_monitor/test/test_health.py`

**Interfaces:**
- Consumes: `RobotSnapshot` values from the ROS adapter.
- Produces: `HealthEvaluator.evaluate("robot", snapshot, now)` failures containing connection, enable, mode, alarm, and freshness reasons.

- [ ] **Step 1: Write failing tests** for healthy connected/enabled mode 5, alarm IDs, disabled status, disallowed mode, stale status/mode/error checks, and unavailable read-only queries.
- [ ] **Step 2: Run the focused health tests** and confirm the new robot tests fail because the robot snapshot/checks do not exist.
- [ ] **Step 3: Implement `RobotSnapshot` and robot-specific evaluation** with configurable ages and allowed modes; preserve generic checks.
- [ ] **Step 4: Run the focused health tests** and confirm all pass.
- [ ] **Step 5: Commit** with `feat: evaluate robot controller health`.

### Task 2: Connect ROS RobotStatus and read-only controller probes

**Files:**
- Modify: `moma_system_monitor/scripts/system_monitor_node.py`
- Modify: `moma_system_monitor/config/health.yaml`
- Modify: `moma_system_monitor/package.xml`
- Modify: `moma_system_monitor/CMakeLists.txt`
- Test: `moma_system_monitor/test/test_health_config.py`

**Interfaces:**
- Consumes: `RobotSnapshot` evaluation from Task 1.
- Produces: status subscriber and read-only `RobotMode`/`GetErrorID` snapshots attached to the `robot` component.

- [ ] **Step 1: Extend configuration tests** for RobotStatus topic, RobotMode service, GetErrorID service, and allowed modes.
- [ ] **Step 2: Run the config tests** and confirm they fail against the old robot configuration.
- [ ] **Step 3: Add the Dobot ROS dependencies and implement** thread-safe RobotStatus capture plus exception-safe read-only service polling; never construct a ServoJ proxy.
- [ ] **Step 4: Update health configuration** with status freshness/rate, read-only services, and allowed modes while retaining basic API checks.
- [ ] **Step 5: Run config and Python syntax checks** and confirm they pass.
- [ ] **Step 6: Commit** with `feat: probe robot status without motion commands`.

### Task 3: Diagnostics, regression checks, and push

**Files:**
- Modify: `moma_system_monitor/src/moma_system_monitor/progress.py`
- Modify: `moma_system_monitor/src/moma_system_monitor/console_view.py`
- Test: `moma_system_monitor/test/test_monitor_progress.py`
- Test: `moma_system_monitor/test/test_start_all_library_isolation.py`

**Interfaces:**
- Consumes: robot failure details emitted by Tasks 1 and 2.
- Produces: visible mode/alarm/connection/enable diagnostics and a pushed `patrol-monitor` branch.

- [ ] **Step 1: Add failing formatting/static tests** for robot diagnostics and absence of ServoJ probing.
- [ ] **Step 2: Run them and confirm the new assertions fail.**
- [ ] **Step 3: Implement concise robot diagnostic formatting** without adding control behavior.
- [ ] **Step 4: Run the complete non-ROS test suite, `py_compile`, `bash -n`, and `git diff --check`.**
- [ ] **Step 5: Review the diff and confirm unrelated dirty files remain untouched.**
- [ ] **Step 6: Commit, push `patrol-monitor`, and verify the remote branch points at the new commit.**
