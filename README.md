# MOMA Patrol System

广州机车巡检系统工作空间。

本仓库只将各功能包作为 Git submodule 纳入管理。

所有使用但**不会修改**的第三方软件包（例如硬件驱动）应放置在 `3rd/` 目录下。

建议将本仓库放置在 ROS 工作空间的 `src/` 目录中：

克隆主仓库，并同时初始化所有 Git 子模块：

```bash
git clone --recurse-submodules git@github.com:Moma-Patrol/moma-patrol-system.git
```

进入 ROS 工作空间源码目录：

```bash
cd moma-patrol-system
```

加载 ROS 1 Noetic 环境：

```bash
source /opt/ros/noetic/setup.bash
```

更新 rosdep 依赖索引：

```bash
rosdep update
```

安装工作区依赖：

```bash
rosdep install --from-paths src --ignore-src --rosdistro noetic -r -y
```

使用全部 CPU 并行编译，并指定 ROS 1：

```bash
catkin_make -j$(nproc) -l$(nproc) --cmake-args -DROS_EDITION=ROS1
```

加载当前工作空间环境：

```bash
source devel/setup.bash
```

安装 Git LFS：

```bash
sudo apt install -y git-lfs
```

初始化 Git LFS：

```bash
git lfs install
```

进入 detect 包：

```bash
cd src/moma-patrol-system/detect
```

下载大模型文件：

```bash
git lfs pull
```

## 当前单机巡检与上报链路

patrol 调 detect_http 完成推理并将图片/结果写入共享持久队列，ros_http_bridge 后台上传。巡检主流程结束后先持久登记统计，等本轮所有应有图片上传成功，才向管控中心 HTTP `/api/third/robot/completed` 上报完成；失败记录落盘并持续重试，重启可恢复。

默认数据目录为工作空间 `var/report_uploads`。若设置 `MOMA_UPLOAD_DIR`，三个进程必须相同。成功图片仅删除私有缓存副本，原图和成功记录保留。两类 HTTP 上传仅允许已验证的实际大写 SSID `JXXT`。

导航状态 4 播报由 monitor 统一监听实际目标并按 goal_id 去重。巡检主流程完成、图片上传完成、管控中心完成回执是独立状态。

- [bridge 接口、持久化与完成状态](ros_http_bridge/README.md)
- [检测 HTTP 接口与队列](detect_http/README.md)
- [patrol 流程](patrol/README.md)
- [monitor 事件及导航去重](moma_system_monitor/README.md)
- [语音与上传测试流程](docs/voice_test_flow_20261124.txt)

更新源码后应在空闲时重启相关 Python 服务加载；保留原队列数据库。旧版未登记的历史完成统计不能自动恢复。

检测服务的运行期异常/恢复播报在系统 `complete` 就绪后启用，恢复需连续两次 HTTP 健康检查通过；遥控连接监控在底盘初始化就绪后启用，并从该时刻开始等待 5 秒。初始化阶段的检测健康探测仍保留。相关手工验收见 `docs/voice_test_flow_20261124.txt`。

按本次要求，已在验证通过后清理本会话涉及的测试/试听代码及构建引用；测试流程 TXT 保留历史结果与手工验收步骤。

机械臂采用任务持有使能：06 的 online 模式下，初始化和待机不主动使能，收到有效巡检任务后才使能并确认反馈；任务正常结束、捕获异常或正常退出时统一下使能。monitor 只读监控，未使能模式 4 在待机时允许健康，在任务执行中视为异常。下使能未确认会阻止新任务并重试，图片补传不会重新使能。

Livox 雷达增加“雷达恢复正常。”播报，只有本轮曾触发异常并连续两次恢复健康才播一次；首次正常和持续正常不播。完整规则和手工验收见原测试流程 TXT。
