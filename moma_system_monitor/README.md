# moma_system_monitor

负责启动阶段与健康监控，并将健康变化、巡检事件和运行反馈转换为语音播报。完整启动通过父仓库 `start_all.sh`；单独调试请使用已有 launch/config，避免与正式节点重名。

## 运行播报

`scripts/runtime_audio_node.py` 持续订阅遥控 Joy、Dobot 连接/运行反馈、上传状态和巡检事件；网络定时检查。参数集中在 `config/runtime_audio.yaml`。`scripts/audio_announce.py` 负责排队、优先级及调用 `robot_audio_player`，收到事件后通过 `/moma_system/audio_event_ack` 确认。

| 来源 | 判定 |
| --- | --- |
| `/joy_teleop/joy` | 有效轴/按键消息判在线，启动等待 5 秒，已连接后超时 2 秒播断开 |
| Dobot RobotStatus、FeedInfo | 本次 patrol 作业请求关联新鲜运行反馈后，播一次作业中 |
| `/move_base/goal`、`/move_base/status` | 关联真实 goal_id；当前目标状态为 4（ABORTED）时播一次导航异常 |
| 实际 Wi-Fi SSID/IPv4 | 必须严格等于大写 JXXT，其他网络禁止新上传 |
| `/moma_system/upload_state` | 图片缓存/恢复补传与上传状态 |

导航文案为“机器人规划失败，请联系相关技术人员处理。”。状态 4 是 action 的 ABORTED，可能由规划或执行失败引起。相同目标反复发布 4 不重复播，新目标失败可再播。启动时只有历史终态的记录忽略；启动后收到目标消息，或观察到 PENDING/ACTIVE，才将其作为当前目标。旧目标的延迟状态不替换较新目标；去重保存在本进程内，重启后不从历史终态重新播。

patrol 已移除自身导航失败播报，避免两处重复；健康监控中原有导航异常诊断仍保留。新依赖为 `move_base_msgs`，构建清单已声明。

网络默认监测 wlp3s0，每 2 秒检查，连续两次通过才就绪；离开 JXXT 或无法读取立即暂停，bridge 还会在每次发送前复核。`network_state=true` 不代表管控中心可达，HTTP 失败继续持久重试。

图片全部上传的播报与完成通知成功是两个状态。前者要求本轮 closed 且 done=total=expected>0；后者看 `/uploads/status` 中 completion_reports 的 done。仅剩完成通知重试时，不会重复上传图片。

## 测试

加载 ROS 工作空间后：

```bash
python3 -B test/test_runtime_audio.py
python3 -B test/voice_integration_check.py
```

单元测试不控制硬件；集成测试使用独立 ROS Master 11313、假播放器、临时队列、本地 HTTP 服务，验证目标去重、图片失败回队尾、完成通知等待图片及进程重启恢复。

`python3 test/listen_voice.py --event navigation_aborted` 可在独立 Master 11312 试听真实扬声器，属于播报入口测试；实际 status 4 的监控来源由上述集成测试验证。

完整操作和实机验收见父仓库 `docs/voice_test_flow_20261124.txt`。修改后需在空闲时重启 monitor/runtime_audio、audio_announce 及相关服务加载代码。
