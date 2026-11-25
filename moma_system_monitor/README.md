# moma_system_monitor

负责启动阶段与健康监控，并将健康变化、巡检事件和运行反馈转换为语音播报。完整启动通过父仓库 `start_all.sh`；单独调试请使用已有 launch/config，避免与正式节点重名。

## 运行播报

`scripts/runtime_audio_node.py` 持续订阅遥控 Joy、Dobot 连接/运行反馈、上传状态和巡检事件；网络定时检查。参数集中在 `config/runtime_audio.yaml`。`scripts/audio_announce.py` 负责FIFO排队、去重及调用 `robot_audio_player`，收到事件后通过 `/moma_system/audio_event_ack` 确认。

| 来源 | 判定 |
| --- | --- |
| `/joy_teleop/joy` | 底盘初始化就绪后开始判定，等待5秒；已连接后超时2秒播断开 |
| `/moma_system/arm_task_state` | 区分待机/任务执行/下使能失败；monitor不再发使能命令 |
| Livox 健康状态 | 已触发异常后，连续两次完整健康才播一次恢复 |
| Dobot RobotStatus、FeedInfo | 本次 patrol 作业请求关联新鲜运行反馈后，播一次作业中 |
| `/move_base/goal`、`/move_base/status` | 关联真实 goal_id；当前目标状态为 4（ABORTED）时播一次导航异常 |
| 实际 Wi-Fi SSID/IPv4 | 必须严格等于大写 JXXT，其他网络禁止新上传 |
| `/moma_system/upload_state` | 图片缓存/恢复补传与上传状态 |

导航文案为“机器人规划失败，请联系相关技术人员处理。”。状态 4 是 action 的 ABORTED，可能由规划或执行失败引起。相同目标反复发布 4 不重复播，新目标失败可再播。启动时只有历史终态的记录忽略；启动后收到目标消息，或观察到 PENDING/ACTIVE，才将其作为当前目标。旧目标的延迟状态不替换较新目标；去重保存在本进程内，重启后不从历史终态重新播。

patrol 已移除自身导航失败播报，避免两处重复；健康监控中原有导航异常诊断仍保留。新依赖为 `move_base_msgs`，构建清单已声明。

网络默认监测 wlp3s0，每 2 秒检查，连续两次通过才就绪；离开 JXXT 或无法读取立即暂停，bridge 还会在每次发送前复核。`network_state=true` 不代表管控中心可达，HTTP 失败继续持久重试。

图片全部上传的播报与完成通知成功是两个状态。前者要求本轮 closed 且 done=total=expected>0；后者看 `/uploads/status` 中 completion_reports 的 done。仅剩完成通知重试时，不会重复上传图片。

## 检测服务恢复与启动门控

检测服务异常/恢复播报只在系统 `complete` 阶段 READY/HEALTHY 后启用。初始化期间的 HTTP 失败不会积累成“待恢复”状态；就绪后首次正常不播恢复，首次异常播一次，持续异常不重复。异常后连续 `detect_recovery_samples` 次通过才播“检测服务恢复正常。”，默认 2 次；一次成功后又失败会重新计数。再次异常、恢复可以各播一次。

系统就绪标记会锁存，后续运行期 DEGRADED 不关闭告警；进入新一轮 environment 初始化时重置。这里只判断 `http://127.0.0.1:8080/health` 的 HTTP 和业务结果，不代表模型可推理，也不要求相机故障同时恢复。初始化阶段的健康探测与启动门禁继续运行，避免启动相互等待。

遥控监控从 `base_driver` READY/HEALTHY 后开启，两类连接播报此前均保持静默。底盘就绪时，已有 2 秒内的新鲜有效 Joy 消息则播一次连接成功；没有或消息已过旧，则从就绪时刻开始完整等待 5 秒。收到新消息可立即判在线，之后中断超过 2 秒播未连接，恢复再播连接成功。重复的就绪状态不重置计时。

runtime 节点中途重启时，收到导航、应用、巡检或 complete 等较后阶段的锁存状态，也能识别底盘已经初始化完成；新一轮 environment 会重置本轮计时和旧心跳。此修改不改变 teleop_joy_ctrl 的实际控制和控制超时。没有收到足够的启动状态时保持静默。

## 验证记录与手工验收

本次在独立临时目录完成 73 项单元/配置检查、12 项隔离 ROS 集成检查，覆盖初始化静默、底盘就绪计时、新鲜/过期 Joy、节点重启、检测服务恢复去重，并回归急停、作业、导航和持久上传。使用假播放器、独立 Master11313、临时数据库及本地 HTTP 服务，没有控制真实机器人或访问真实管控中心。

验证完成后已按要求删除本会话涉及的测试/试听代码以及对应构建注册。手工验证、历史记录与重启加载步骤保留在父仓库 `docs/voice_test_flow_20261124.txt`。

加载新版建议在机器人空闲时按父仓库 start_all.sh 完整重新初始化。若只局部重启，应保留 system_monitor 进程及其锁存启动状态，仅重启 moma_runtime_audio 和 audio_announce；如果连 system_monitor 也重启，必须重新执行分阶段初始化，才能重新打开上述门控。本次未自动重启正式节点。

## 机械臂只读监控与待机未使能

已移除 monitor 的 EnableRobot 代理、自动调用及判定函数，配置 auto_enable=false。机械臂使能由patrol在任务开始时持有，监控不会在初始化或任务结束后重新使能。

初始化/待机允许模式4（未使能），仍必须连接正常、状态/模式/报警查询新鲜且无报警；健康就绪不再等于电机已经使能。patrol准备和收尾阶段允许短暂未使能；executing阶段的模式4属于故障。运动模式7/8沿用驱动允许的 is_enable=false 语义。

patrol每秒发布锁存的 /moma_system/arm_task_state；非idle状态超过3秒未刷新会产生 robot_task:stale，下使能未确认会产生 robot_task:disable_failed。诊断中带任务阶段和错误说明。monitor只报警、不自动操作机械臂。

## 雷达恢复播报

新增 livox_recovered.mp3：“雷达恢复正常。”。沿用传感器阶段门控和启动宽限期，只有本轮已经触发雷达异常后才考虑恢复；完整健康需节点和 /livox/lidar 的检查全部通过，ComponentHealth为READY/HEALTHY。

默认连续 livox_recovery_samples=2 次健康检查后播一次恢复，持续健康不重复；中间失败或未知状态会打断连续计数。节点缺失、话题无数据/超时、频率不足不会被当成恢复。再次异常、恢复可再次各播一次。新一轮environment初始化重置该状态，首次正常不播恢复。

本批在06完成48项临时逻辑检查、8项独立Master11315集成检查，新雷达音频完整解码通过。使用假机械臂、假播放器和雷达话题，未控制实际硬件。验证后的临时测试代码清理，记录保留在原测试流程TXT。

部署本批变更必须同时加载新patrol和system_monitor，不能只重启播报器：旧monitor仍有自动使能逻辑。建议空闲时通过start_all.sh完整重新初始化；本次未重启正式节点。
