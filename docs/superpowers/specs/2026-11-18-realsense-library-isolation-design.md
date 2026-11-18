# RealSense/MVS 动态库隔离设计

## 意图

修复 `start_all.sh` 启动 RealSense nodelet 时继承 MVS 动态库环境的问题。远程日志已经证明，RealSense 加载了 `/opt/MVS/lib/64/libusb-1.0.so.0`，导致 nodelet 初始化返回 255；在纯 ROS/系统库环境下，D435i 能正常启动并开启深度流。

## 目标

- RealSense、Livox、监控器和普通 ROS 节点使用不含 MVS/CUDA 路径的 ROS 动态库环境。
- MVS 相机和依赖 MVS SDK 的定位节点继续使用自己的 MVS 动态库环境。
- 清空外部注入的 `LD_PRELOAD`，避免非 ROS 库影响 ROS 进程。
- 不修改 RealSense 或 MVS 驱动源码。

## 非目标

- 不处理 RealSense 后续运行中的 USB 带宽、设备固件或深度数据质量问题。
- 不改变已有启动阶段顺序、健康检查条件和 MVS 驱动参数。

## 方案

1. **进程级环境隔离（采用）**：让通用 `ROS_SETUP` 在 source 工作空间前清空继承的动态库变量；为 MVS/定位节点增加独立的 MVS 库环境。改动集中在现有启动脚本，边界清晰。
2. **全局调整 `LD_LIBRARY_PATH` 顺序**：依赖所有节点共享一套库顺序，无法保证 MVS 和 RealSense 同时兼容，排除。
3. **新增多个包装脚本**：隔离效果明确，但会增加部署文件和维护入口，当前问题不需要，排除。

## 验证

检查 `start_all.sh` 的 shell 语法，并通过静态回归检查确认普通 ROS 命令使用纯 ROS 环境、MVS 命令使用专用环境。

## 启动日志可观测性

阶段等待期间，`monitor_ctl.py wait` 通过并行读取健康服务实时输出当前阶段、进度、等待条件、组件状态和失败检查；状态无变化时每 10 秒输出一次心跳。控制台视图将 ROS 数字状态码转换为可读状态名。
