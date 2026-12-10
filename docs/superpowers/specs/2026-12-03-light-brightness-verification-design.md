# 拍照前白光亮度硬件回读闭环监控设计

**日期**：2026-12-03  
**开发分支**：`feat/light-readback-verify`（父仓库、`moma_light`、`patrol`）  
**适用对象**：`moma_light`（基线 `8356548`）、`patrol`（基线 `5f1f607`）

---

## 1. 背景与问题陈述

现行拍照调光链路为开环流程：

1. `patrol` 通过 `WhiteLightClient.adjust(value)` 调用 `/light/set_brightness`（`color='white'`）。
2. `moma_light` 发送串口**指令 3**（设置亮度），收到控制器单字节 ACK `$` 后，**未经指令 4 硬件读回**即直接把目标值 `value` 乐观写入 `self.state[channel]` 并发布到 `/light/state`（`latch=True`），随后返回 `success=True`。
3. `patrol` 接着调用 `/light/set_power(on=(value > 0))`，固定等待 `light_settle_seconds`（默认 `0.3s`）后记录新帧时间戳边界并取图。

这一实现存在两处闭环隐患：

- **写入确认不足**：串口指令 3 的 `$` 仅表示控制器接收到帧，不保证寄存器已写入目标亮度；
- **状态话题存在假达标与竞态**：`LightState.msg` 无 `Header` / 时间戳 / 通道有效位，且 `handle_set_brightness` 会乐观写缓存；5Hz 轮询失败时也会沿用旧缓存；连续项点亮度相同时，无法从 `/light/state` 区分旧缓存与本次真实硬件读回。

**设计目标**：在不修改 `.msg` / `.srv` 接口定义（免重新 `catkin_make`）、不修改 HTTP `/detect` 及管控中心上报字段、且保持巡检容错边界（失败不中断任务、不缩减 `expected`）的前提下，建立串口**指令 3 写后紧跟指令 4 硬件读回**的两层闭环确认机制。

---

## 2. 总体架构与执行顺序

```mermaid
sequenceDiagram
    participant P as patrol (WhiteLightClient)
    participant L as moma_light (light_control_node)
    participant HW as 光源控制器 (RS232)
    participant Cam as 图像缓存 (_save_latest_images)

    P->>L: SetBrightness(color="white", value=target)
    L->>HW: 指令3 写亮度 ($310XX..)
    HW-->>L: $ (写ACK ~10ms)
    loop 最多 verify_readback_attempts 次 (默认 3)
        Note over L: 锁外等待 verify_readback_delay (默认 0.02s)
        L->>HW: 指令4 读亮度 ($4100011)
        HW-->>L: 8字节读回帧 (~18ms)
    end
    alt actual == target
        Note over L: 用真实读回值更新缓存并发布 /light/state
        L-->>P: success=True, message="success; verified_brightness=<target>"
        P->>L: SetPower(color="white", on=target>0)
        L->>HW: 指令1开 / 指令2关
        HW-->>L: $
        L-->>P: success=True
        Note over P: _task_sleep(0.3s) 后记录 light_boundary
        P->>Cam: 取晚于 light_boundary 的新帧并落盘 _capture.json (verified=true)
    else 读回不匹配 / 超时 / 写失败
        Note over L: 仅在读到有效值时写回真实硬件值，绝不写乐观目标值
        L-->>P: success=False, message="failed: white: ..."
        Note over P: 在 3.0s / 3 次预算内按 50ms 间隔重试；耗尽后告警
        P->>Cam: light_boundary=None，按原 3s 新鲜度继续拍照上传 (verified=false)
    end
```

### 职责边界

- **零消息/服务定义改动**：继续复用 `moma_light/SetBrightness.srv`、`moma_light/SetPower.srv`、`moma_light/LightState.msg`。
- **`moma_light`（内层硬件闭环）**：负责指令 3 写入后执行指令 4 真实读回、过滤虚假乐观缓存更新，并通过 `SetBrightnessResponse.message` 返回结构化校验结果。
- **`patrol`（外层任务重试与容错）**：负责 3s 总预算控制、失败后等待短间隔重发、解析校验标记、在确认后先开灯再稳定等新帧，并将校验明细写入本地 `<项点>_capture.json`。
- **硬件协议固有边界**：DPA12024V-4T-1.0 协议没有“读取开关状态”指令，且关灯后亮度寄存器不归零（`on_from_brightness: false`）。因此 `SetPower`（及任务收尾 `off()`）仍依据串口 `$` ACK，不做开关读回。

---

## 3. `moma_light` 模块设计

涉及文件：
- `moma_light/config/light.yaml`
- `moma_light/scripts/light_control_node.py`
- `moma_light/README.md`

### 3.1 新增配置参数（`light.yaml`）

| 参数名 | 类型 | 默认值 | 限幅范围 | 说明 |
| --- | --- | --- | --- | --- |
| `verify_brightness_readback` | `bool` | `true` | — | `set_brightness` 写入后是否发指令 4 做硬件回读校验 |
| `verify_readback_attempts` | `int` | `3` | `1 ~ 10` | 单次 `set_brightness` 内最多回读次数 |
| `verify_readback_delay` | `float` | `0.02` | `0.0 ~ 0.5` 秒 | 每次回读前的等待，留出控制器刷新寄存器时间 |

### 3.2 `LightController` 改动与函数设计

1. **`LightController.__init__`**：读取并限幅上述三个私有参数。
2. **新增 `_read_channel(self, channel)`**：
   - 持有 `serial_lock`，检查 `self.enabled` 和 `_ensure_serial()` 后调用 `_read_channel_locked(channel)`，返回 `0..255` 整数或 `None`。
3. **新增 `_update_channel_brightness(self, channel, brightness)`**：
   - 持有 `state_lock`，按 `self.on_from_brightness` 规则统一更新 `self.state[channel]`（为 `True` 时设为 `(brightness > 0, brightness)`，否则保持原开关状态 `(self.state[channel][0], brightness)`）。
4. **新增 `_set_and_verify_channel(self, channel, value)`**：
   - 构造 `data = '0' + '%02X' % value`，调用 `_send_command(CMD_BRIGHTNESS, channel, data)`：
     - 返回 `False`：返回 `(False, None, 'device returned failure (&)')`；
     - 返回 `None`：返回 `(False, None, 'no response or send failure')`；以上两类写失败均不修改缓存。
   - 若 `not self.verify_brightness_readback`：按向后兼容模式更新缓存并返回 `(True, None, None)`。
   - 开启校验时循环最多 `verify_readback_attempts` 次：
     - 在**不持有 `serial_lock`** 的情况下 `time.sleep(self.verify_readback_delay)`（避免不必要地阻塞其他锁竞争）；
     - 调用 `actual = self._read_channel(channel)`；若为 `None` 继续下一次；
     - 记录 `last_actual = actual`；若 `actual == value`，调用 `_update_channel_brightness(channel, actual)` 并返回 `(True, actual, None)`。
   - 全部回读尝试仍未匹配：
     - 若 `last_actual is not None`：用**真实硬件值 `last_actual`** 调用 `_update_channel_brightness(channel, last_actual)`（绝不写入未生效的目标值 `value`），返回 `(False, last_actual, 'readback mismatch (expected=%d, actual=%d)' % (value, last_actual))`；
     - 若全程无有效读回：不修改缓存，返回 `(False, None, 'readback failed (no valid response)')`。
5. **修改 `handle_set_brightness(self, request)`**：
   - 移除原写入成功即乐观写缓存的逻辑，改为遍历目标颜色调用 `_set_and_verify_channel(channel, value)`；
   - 汇总完成后调用 `_publish_state()`；
   - 存在失败颜色时返回 `SetBrightnessResponse(success=False, message='failed: %s' % '; '.join(failed))`；
   - 全部成功且开启回读校验时，返回 `SetBrightnessResponse(success=True, message='success; verified_brightness=%d' % value)`；关闭校验时保持返回 `message='success'`。
6. **保持不变**：`handle_set_power`、`_poll_state`、`_publish_state`、`_send_command`、`build_frame`、`parse_read_reply`。

---

## 4. `patrol` 模块设计

涉及文件：
- `patrol/config/patrol.yaml`
- `patrol/patrol/white_light.py`
- `patrol/patrol/patrol.py`
- `patrol/README.md`

### 4.1 新增配置参数（`patrol.yaml`）

| 参数名 | 默认值 | 限幅范围 | 说明 |
| --- | --- | --- | --- |
| `light_require_brightness_verify` | `true` | `bool` | 是否要求 `SetBrightness` 响应中包含 `verified_brightness=<target>` 硬件确认 |
| `light_retry_delay` | `0.05` | `0.0 ~ 2.0` 秒 | 外层重试等待间隔（受 `light_adjust_timeout=3.0` 总预算约束），防止串口连续失败时空转打满总线 |

### 4.2 `white_light.py` 改动与函数设计

1. **新增 `parse_verified_brightness(message)`**：
   - 使用正则 `\bverified_brightness=(\d+)\b` 从 `SetBrightnessResponse.message` 提取整数并经 `brightness_value()` 校验 `0..255`，缺失或非法返回 `None`。
2. **修改 `WhiteLightClient.__init__`**：
   - 新增向后兼容默认参数 `require_verify=True`、`retry_delay=0.05`。
3. **修改 `WhiteLightClient._result`**：
   - 在既有键（`success`、`requested_brightness`、`attempts`、`message`）基础上增加 `verified`（`bool`）与 `verified_brightness`（`int` 或 `None`）。
4. **新增 `WhiteLightClient._sleep_until_retry(self, job)`**：
   - 当 `retry_delay > 0` 且未超时/未取消时，使用 `job['cancel'].wait(min(self.retry_delay, remaining))` 等待，确保取消信号或超时能立即唤醒退出。
5. **修改 `WhiteLightClient._run`**：
   - `call(kind, argument)` 返回服务响应对象 `response`；
   - `off=True`（收尾关灯）：只调 `call('power', False)`，返回 `success=True, verified=False, verified_brightness=None, message='success'`；
   - `off=False`（项点调光）：
     1. 先调 `brightness_resp = call('brightness', value)`，解析 `verified_value = parse_verified_brightness(getattr(brightness_resp, 'message', None))`；
     2. 若 `verified_value is not None and verified_value != value`：抛出异常触发重试（**不执行 `SetPower`**）；
     3. 若 `verified_value is None`（兼容未升级的旧版 `moma_light` 或远端关闭校验）：**不空转重试**，仍然尽力调用 `call('power', value > 0)` 并退出重试循环；当 `require_verify=True` 时置 `success=False, verified=False, verified_brightness=None, message='brightness ACKed without hardware readback verification'`，否则置 `success=True, verified=False, verified_brightness=None, message='success (unverified)'`；
     4. 若 `verified_value == value`：调用 `call('power', value > 0)`，成功后置 `success=True, verified=True, verified_brightness=verified_value`。
   - 异常处理分支：记录失败结果，若 `attempt < self.attempts` 且 `active()`，调用 `_sleep_until_retry(job)` 后进入下一轮尝试。

### 4.3 `patrol.py` 与采集记录扩展

- **`PatrolNode.__init__`**：读取 `~light_require_brightness_verify` 与 `~light_retry_delay` 传给 `WhiteLightClient`。
- **`PatrolNode._prepare_white_light`**：
  - 异常兜底字典补全 `verified=False, verified_brightness=None`；
  - `result['success'] == True` 时日志记录是否回读确认及数值，并继续执行 `_task_sleep(self.light_settle_seconds)` 与 `light_boundary` 设定；
  - `result['success'] == False` 时 `light_boundary=None`，打告警日志并继续拍照上传，不改变 `expected_upload_count`。
- **`<项点>_capture.json.white_light`**：由既有 `_save_latest_images` 原样写入 `light_result`，示例：
  ```json
  {
    "white_light": {
      "success": true,
      "requested_brightness": 50,
      "verified": true,
      "verified_brightness": 50,
      "attempts": 1,
      "message": "success; verified_brightness=50",
      "point_id": "1"
    }
  }
  ```

---

## 5. 时延预算与异常处理矩阵

| 场景 | 预计耗时 | `moma_light` 缓存与返回 | `patrol` 行为与结果 |
| --- | --- | --- | --- |
| 正常 1 次写入 + 1 次读回成功 | ~58ms (+0.3s 稳定) | 更新为目标值；`success=True, verified_brightness=<v>` | 开灯、等 0.3s、设边界取新帧；`verified=true` |
| 控制器延迟 1 拍生效 | ~96ms (+0.3s 稳定) | 第 2 次读回匹配后更新；`success=True` | 1 次 RPC 即通过并正常取新帧 |
| 第 1 次写入丢包，第 2 次重试成功 | ~232ms (+0.3s 稳定) | 第 1 次写回真实旧值并报错；第 2 次成功 | 间隔 50ms 自动重试，第 2 次后开灯拍照 |
| 串口断线/3 次均失败 | ~0.7s（远低于 3s） | 不写乐观值；`success=False` | 不开灯、不设边界，告警后按原 3s 新鲜度拍照上传 |
| ROS RPC 挂死 | 3.0s 硬截断 | — | 主线程到点置取消标记并继续拍照上传 |
| 目标亮度为 `0` | ~58ms (+0.3s 稳定) | 验证寄存器为 `0`；`success=True, verified_brightness=0` | 调用 `SetPower(False)` 关灯并记 `verified=true` |
| 相邻项点同亮度（如连续 `50`） | ~58ms (+0.3s 稳定) | 重新执行指令 3 + 指令 4 实测比对 | 不受 `latched /light/state` 旧值影响 |
| 旧版 `moma_light`（无校验标记） | ~30ms | 返回 `message='success'` | 尽力开灯、不空转重试；`require_verify=true` 时告警并记 `verified=false` |

---

## 6. 验证与分支工作流

### 6.1 三层测试规划（无需先进入现场股道）
1. **第 1 层（本地无硬件单测）**：mock 串口与 ROS 服务，覆盖 `moma_light` 回读成功/延迟生效/不匹配保护缓存/超时/断线/兼容模式、`WhiteLightClient` 解析/重试/兼容降级/超时取消、以及 `patrol` 边界过滤与 `_capture.json` 生成；验证完毕清理临时测试脚本，不留测试文件在仓库中。
2. **第 2 层（机器人原地隔离与串口实测）**：
   - 2A：独立 ROS Master + Python `pty` 虚拟串口运行真实 `light_control_node.py` 与 `patrol` 调光取图链路；
   - 2B：在机器人空闲且光源通电原地测试真实 `/light/set_brightness` 与 `/light/set_power` 串口响应稳定性。
3. **第 3 层（现场巡检回归）**：正常执行一次巡检并抽查 `<项点>_capture.json` 的 `white_light.verified`。

### 6.2 分支、合并与推送顺序
1. 在 `moma_light`（基于 `main`）、`patrol`（基于 `master`）、父仓库（基于 `master`）各自切出特性分支 `feat/light-readback-verify` 开发与验收；
2. 测试全部通过后：**先合并子仓库**（`moma_light → main`、`patrol → master`），再在父仓库更新子模块指针并合并回 `master`（不混入本地 `.vscode/settings.json`）；
3. 推送远端时严格**先推 `moma_light` 和 `patrol`，最后推父仓库 `moma-patrol-system`**。
