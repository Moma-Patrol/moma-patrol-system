# 彩色启动终端 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** 将启动控制台升级为不增加依赖的彩色、tqdm 风格动态阶段仪表盘。

**Architecture:** 继续由 `monitor_ctl.py` 负责轮询和刷新；由 `progress.py` 负责纯函数式终端文本渲染。颜色通过 ANSI 序列注入，并提供关闭颜色后的纯文本输出。

**Tech Stack:** Python 3、现有 ROS Python 节点、ANSI escape sequences、unittest。

**Spec:** `docs/superpowers/specs/2026-11-18-terminal-dashboard-design.md`

## Global Constraints

- 不新增 Python 运行时依赖。
- 不改变启动阶段、超时、健康判断和 tmux 命令。
- 保留标题 `moma-patrol-system` 和最多 10 行日志限制。
- 非 TTY 或设置 `NO_COLOR` 时不得输出 ANSI 颜色控制码。

## Review Focus

- 进度为 0% 或 100% 时条块数量和百分比应正确。
- 长等待原因和日志不能破坏固定布局或造成异常。
- 状态码未知时仍能渲染，不应抛出异常。
- `NO_COLOR` 或非 TTY 输出必须保持可读且无 ANSI 控制码。
- `monitor_ctl.py` 的轮询、超时和返回码行为不能改变。

### Task 1: 彩色进度渲染

**Files:**
- Modify: `moma_system_monitor/src/moma_system_monitor/progress.py`
- Test: `moma_system_monitor/test/test_monitor_progress.py`

- [ ] 添加颜色开关、状态颜色和 Unicode 条块渲染的失败测试。
- [ ] 运行进度渲染测试，确认测试因新格式尚未实现而失败。
- [ ] 实现最小渲染改动，支持 `color=True/False`，并保持现有函数接口兼容。
- [ ] 运行进度渲染测试，确认通过。

### Task 2: 接入控制台刷新

**Files:**
- Modify: `moma_system_monitor/scripts/monitor_ctl.py`
- Test: `moma_system_monitor/test/test_monitor_progress.py`

- [ ] 添加 `NO_COLOR`/TTY 选择行为的测试。
- [ ] 运行测试确认失败。
- [ ] 让 `monitor_ctl.py` 根据 stdout TTY 和 `NO_COLOR` 选择彩色或纯文本模式。
- [ ] 运行完整 `moma_system_monitor` Python 测试、语法检查和 `git diff --check`。
