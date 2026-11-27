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

机械臂简化为任务前调用 EnableRobot、任务结束/取消/异常时在 finally 直接调用 DisableRobot；启动与空闲不主动使能。不再查询模式、发布任务状态心跳或后台重试下使能。monitor 保留 GetErrorID 急停与错误码只读监测，不操作机械臂。

Livox 雷达增加“雷达恢复正常。”播报，只有本轮曾触发异常并连续两次恢复健康才播一次；首次正常和持续正常不播。完整规则和手工验收见原测试流程 TXT。

## 2026-11-26 机械臂简化与语音恢复

06 正式部署保持 `patrol/config/patrol.yaml` 的 `mode: online`。机械臂只保留任务使能/下使能服务调用及回执校验，不再进行模式4/5/7/8、连接/反馈或任务生命周期管理。使能失败不执行巡检，但仍尝试一次下使能；下使能失败记日志，不会后台重试或据此阻止下一任务。该简化不提供硬件最终状态确认；monitor 仍独立查询 GetErrorID用于健康诊断；语音仅保留机械臂急停1537及解除，其他错误码的通用报警/恢复播报停用。

不再轮询 detect `/health`：monitor 移除 detector 检查及初始化依赖，patrol 移除任务前健康接口等待；检测 POST、图片缓存、持久重试和所有图片成功后才上报完成的流程沿用。相机仍独立监测。

持续故障增加对应恢复：RealSense、工业相机、雷达、map→body TF、odom、机械臂急停、底盘急停、低电量。默认连续两次有效正常才确认恢复，未知/过期/无效结果打断计数，首次正常不播恢复。导航状态4按目标去重，只有后续新目标成功才播导航恢复。遥控继续延后到底盘初始化就绪才检测。

网络语音统一称“生产网”，实际 SSID 校验仍严格等于大写 `JXXT`。语音音频和当前手工验收见 `docs/voice_test_flow_20261124.txt` 的2026-11-26章节；历史章节中被撤回的模式管理、detect健康监测及旧测试脚本不再适用。测试脚本已按要求清理。本次只更新源码，未重启正式服务、未提交Git；空闲时完整重新初始化以加载新版。

## 2026-11-26 深度相机、定位初始化与图片采集时间

RealSense设备对外统一称“深度相机”，故障为“深度相机异常，请检查。”，恢复为“深度相机恢复正常。”。监测仍同时检查该设备的彩色与深度话题，工业相机单独处理。

定位初始化必须同时满足原有节点、FAST-LIO数据、map→body TF及本轮有效/initialpose，还必须收到本轮真正的/map_to_odom匹配成功结果。默认TF和旧轮次消息不能代替成功结果；定位成功语音统一跟随monitor定位阶段READY/HEALTHY。未收到初始位姿播等待位姿，收到位姿但未有成功结果播等待地图匹配；60秒阶段超时播失败并保持FAILED，需要完整重新初始化后重试，不由迟到消息自动恢复。

巡检图片POST /detect的timestamp改为该图片有效header.stamp对应的本机日期时间，格式仍YYYY-MM-DD HH:MM:SS。默认接收时间和有效图像时间都不能超过3秒；过期图等待新帧，超时失败，不将旧图伪装为当前采集。只有时间戳无效/不适用且接收新鲜时才回退保存时间，并写明原因。每项原图旁新增*_capture.json，保留完整秒小数capture_unix、时间来源、原header、任务下发时间和深度图元数据。原任务目录名仍是任务时间，完成通知仍是首次任务结束时间；补传、重试、重启及重复入队不会改写已保存图片时间，已有队列记录不回填。

本批127项逻辑检查、27项独立Master11317与本地假HTTP集成检查通过；3段音频完整解码检查。测试脚本清理，手工验收追加至原docs/voice_test_flow_20261124.txt。未提交Git、未重启正式服务，需机器人空闲时完整重新初始化加载。

## 2026-11-26 07机器人ServoJ兼容调整

07当前运行目录为`/home/shansu/moma_test_http_ws/src/moma-patrol-system`。patrol不再将ServoJ的response.res非零作为中断任务依据；仍记录回执，正常返回后等待5.5秒。服务调用异常仍进入收尾下使能；任务开始EnableRobot、结束DisableRobot及其回执校验不变。未修改dobot_v4_bringup包。语音只移除机械臂通用报警及恢复，保留1537急停及解除、底盘急停及其他语音；monitor诊断规则不变。忽略ServoJ回执数值也意味着不能据此拦截真实的非零错误或证明运动完成。验证及加载步骤见原测试TXT末尾07章节。

## 2026-11-26 07 CSV白光与逐动作作业播报

patrol按CSV表头light_white_brightness读取0～255白光亮度，忽略light_white_on。每次拍照前设置white亮度和开关；成功后稳定0.3秒并等待新帧；调光最多3次、总等待默认3秒，任何失败或无效亮度只告警，继续原拍照、检测和持久上传，不缩减应有图片数。原图旁_capture.json记录本次白光请求结果。

每次patrol发送机械臂运动请求都异步发布arm_working（含TEMP、关节/笛卡尔运动），复用既有MP3和事件去重；不等待播放，不恢复模式检查或错误码拦截。1537急停及解除保留，通用机械臂报警语音仍关闭；ServoJ保留5.5秒等待和任务使能/下使能，不修改dobot。

start_all.sh在patrol前启动独立moma_light窗口，不新增光源健康/启动门槛；部署时禁用旧串口光源节点。当前工作目录/home/shansu/moma_test_http_ws/src/moma-patrol-system。未重启生产节点、未提交Git，加载和验收见原测试TXT最新章节。
