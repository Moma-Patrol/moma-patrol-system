# moma_system_monitor

负责分阶段初始化、组件健康检查，以及状态变化和巡检业务事件的语音。完整启动使用父仓库start_all.sh；请在机器人空闲时重新初始化以加载本批修改。只重启播报器不能替换仍在运行的旧patrol/monitor。

## 停止机器人程序

在 tmux 的 monitor 仪表盘按 `S`，再按 `Y` 确认，按 `N` 取消。`Q` 只关闭仪表盘。也可以在已加载工作区环境的终端执行：

```bash
rosrun moma_system_monitor stop_system.sh
journalctl --user -u moma-stop-robot -n 30
```

两个入口都由同一用户的 systemd 服务执行 Bash 清理，终端命令会等待并返回清理结果。默认会话为 `robot`，自定义启动时请使用相同的 `SESSION`。安装空间运行时用 `MOMA_PROJECT_DIR` 指向包含 `start_all.sh` 的源码项目目录。清理范围是匹配的启动脚本、目标 tmux 会话和收集到的子进程。单独运行的 ROS Master 和已经脱离这些进程树的节点不在此范围内。

## 整机启动顺序

定位配准阈值统一配置在 `config/localization.yaml` 的 `fitness_threshold`，当前值为 `0.93`。`moma_localize.launch` 和 `global_localization.launch` 都会加载该配置至 `/moma_system/localization`。定位节点启动时读取并打印阈值，匹配分数严格大于阈值后才接受配准结果。修改配置后需重启定位节点，可用 `rosparam get /moma_system/localization/fitness_threshold` 查询加载值。monitor 继续根据定位消息检查就绪状态。

`start_all.sh` 首批启动 monitor 和底盘驱动（含原配遥控）。monitor 的 roslaunch 可启动 ROS Master，底盘使用 `roslaunch --wait` 等待同一个 Master。语音播报器收到首条启动状态后，脚本依次检查环境和底盘。底盘就绪由 `/odom` 判断，就绪或超时均有对应播报。随后启动巡检传感器、定位、导航与机械臂、应用服务、光源和巡检。手柄状态从底盘就绪后单独监测。

## 当前组件边界（2026-11-26）

机械臂仅保留 `/dobot_v4_bringup/srv/GetErrorID` 只读查询。仅res=0有效；非零回执、调用异常、尚无数据或超过3秒未更新都不是报警解除。过滤0码后，1537为机械臂急停，其他非零码为通用报警。monitor不查询RobotMode，不订阅RobotStatus/arm_task_state，不管理使能、任务阶段或下使能重试；patrol在任务开始/结束直接调用EnableRobot/DisableRobot。机械臂健康只代表本范围内报警查询有效且无报警，不代表已使能。

移除detector组件、应用初始化中的detector依赖及detect健康检查；不轮询HTTP /health，不播检测服务异常/恢复。相机检查、实际检测POST与上传流程仍保留在各自模块。

## 故障与恢复播报

`scripts/audio_announce.py` 通过统一RecoveryEdges处理持续故障。首次正常不播恢复；异常只播一次，持续异常不重复；异常后连续recovery_samples=2次有效正常才播一次恢复，未知/失败会打断计数。重新异常可再次失败/恢复。

| 对象 | 失败依据 | 恢复依据 |
| --- | --- | --- |
| RealSense深度相机 | 组件检查失败，包括节点、彩色及深度话题/频率/frame_id | 完整组件READY/HEALTHY且无failed_checks |
| 工业相机 | 节点、图像数据/频率/有效性失败 | 完整组件健康 |
| Livox | 任一组件检查失败 | 完整组件健康 |
| map→body TF | missing/no_data/stale | 完整TF组件健康 |
| odom | no_data/stale/rate | 完整底盘组件健康 |
| 机械臂急停 | 有效报警含1537 | 连续两次有效报警不含1537 |
| 底盘急停 | 两路合法Error_code任一路为0x5442 | 连续两条两路合法且均不是0x5442 |
| 低电量 | /battery的Int32低于5连续10秒，消息间隔不超过2秒 | 异常后连续两条有效电量>=5；断流/无效值打断恢复计数 |

传感器阶段门控及5秒启动宽限保留；TF在初始化定位就绪后、odom在底盘就绪后才开始故障播报。机械臂/底盘急停不等待阶段就绪。机械臂通用错误码的报警及恢复播报已停用，robot_alarm/robot_alarm_recovered不再配置或触发；GetErrorID诊断查询及其健康/初始化判定仍保留。有效1537急停及其解除播报保持原规则。初始定位失败与底盘初始化失败由相应就绪播报闭环；通用初始化失败由实际重新初始化成功后的系统就绪闭环，不能据语音自动跳过启动失败。

`scripts/runtime_audio_node.py` 订阅Joy、导航目标/状态及上传状态；不再订阅机械臂FeedInfo/RobotStatus或识别arm_working。遥控在底盘阶段READY/HEALTHY或后续阶段开始检测，初始等待5秒，已连接后2秒无有效Joy播断开，再次有效Joy播连接。导航仅对本轮真实目标的状态4播失败，同一目标一次；失败后后续新目标SUCCEEDED才播一次navigation_recovered，历史终态及原失败目标的状态回跳均不恢复。

## 生产网与上传业务语音

network_connected/disconnected/cached/upload_resumed音频统一使用“生产网”。实际网卡仍为wlp3s0，实际SSID必须严格为大写JXXT，并有有效IPv4；其他热点、jxxt和名为JXXT的连接配置不算。网络每2秒检查、连续两次确认变化；未知状态立即使上传门控为false但不误播恢复。缓存提示每次离线周期一次，恢复补传由上传器实际领取积压任务后发出；连接恢复不等于图片或完成HTTP上传成功。

巡检接收/到点/主流程完成、图片全部上传为独立业务事件，不强行配成故障恢复。upload_completed不等于管控中心completed成功。后台上传持久化及完成上报逻辑未改。

## 播放、去重和验证

定位、导航、管控通信和巡检节点从 ROS Master 的注册列表中消失时，播报器按节点名称播放掉线提示。覆盖 `/laserMapping`、`/global_localization`、`/transform_fusion`、`/move_base`、`/project_body_to_map_2d`、`/http_ros_flask_node`、`/http_ros_worker_node` 和 `/patrol_node`。

每个节点从所属启动阶段开始享有 `startup_grace_seconds`（默认 5 秒）的注册时间。随后首次发现缺失时播一次，连续 `recovery_samples` 次（默认 2 次）确认重新注册后，再次掉线可重新播报。Master 查询失败时暂停节点判断，并中断连续恢复计数。事件对应的 MP3 在 `config/audio_announce.yaml` 的 `event_files` 中配置。

FIFO串行播放；同一event_id只入队一次，重发仍ACK。ACK表示播报器收到/去重，不表示声音成功。FINISHED才算单段播放完成，FAILED/STOPPED/未知任务均视为失败，最多重播一次；播放器暂不可用可等待，但每条公告默认120秒期限，避免单条永久阻塞队列。服务RPC本身没有硬超时保证。故障与恢复按入队顺序播放，排队期间可能已发生状态变化；队列和去重历史仍在内存，未增加持久化或急停抢占。

本批通过152项临时逻辑检查、23项独立Master11316 ROS集成检查，假机械臂/假播放器验证，没有控制真实硬件或自动播放扬声器。13段新增/替换音频通过完整解码检查。测试完成清理临时脚本与隔离Master，手工验收和历史记录保留在父仓库docs/voice_test_flow_20261124.txt。

## 本轮定位初始化结果门控（2026-11-26）

原global_localization匹配评分通过才发布/map_to_odom，但transform_fusion在没有结果时也会发布单位变换。为避免默认TF造成假就绪，health.yaml新增critical的localization_result，列入localization阶段。原节点、数据、TF检查保留，算法及TF发布器没有修改。

/initialpose和/map_to_odom配置once:true、since_stage:localization、initialization_pose:true。SystemMonitor在成功begin_stage(localization)时记录本轮单调与ROS时钟边界，阶段前接收或header早于本轮的消息不计入。新environment轮次清空边界；Graph读取并发时，HealthEvaluator仍按snapshot.topic_epochs检查记录归属，旧快照不能满足新轮次。

位姿须frame_id为map（允许/map）、时间戳有效且不早于阶段开始，消息不旧于5秒、不超前当前ROS时间0.5秒；位置与四元数有限，四元数平方范数距1不超过0.1。无效消息被忽略并记录限频日志，不覆盖既有有效初始化记录。成功结果只用于初始化一次性确认，不对0.5Hz结果话题增加运行时超时告警；运行期间继续监测map→body TF。

audio_announce不再直接订阅/map_to_odom来播成功。localization阶段WAITING且缺/initialpose时播localization_wait_initial_pose；有本轮位姿但缺成功结果时播localization_wait_match一次；只有整个阶段READY/HEALTHY才播localization_ready一次。超时FAILED统一播localization_failed，晚到结果不绕过控制器失败锁存；按原完整启动流程重启monitor并重新初始化后才能恢复。

RealSense对外故障/恢复音频统一叫深度相机，设备内部彩色/深度话题名保留。127项逻辑检查与27项隔离ROS/HTTP集成检查通过，临时测试脚本和Master11317清理；未操作实际机器人或播放扬声器。

## 07 按运动请求恢复作业语音（2026-11-26）

arm_working恢复为patrol业务事件，映射现有arm_working.mp3。patrol每次实际调用运动服务前发送独立动作UUID，包括TEMP、重复项点动作以及关节/笛卡尔模式；audio_announce沿用FIFO、event_id去重和单次播放，不等待模式反馈，也不向巡检返回控制条件。发布失败、缺失音频、播放失败或积压不能阻止运动、调光、拍照和上传；排队可能导致提示晚于实际动作。

runtime_audio仍不识别机械臂模式，不恢复任务生命周期管理。1537急停与解除逻辑保持不变，robot_alarm/robot_alarm_recovered仍停用。此次没有新增光源失败/恢复播报、光源健康门槛或机械臂错误码拦截。
