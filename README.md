# MOMA Patrol System

广州机车巡检系统工作空间。

本仓库只将各功能包作为 Git submodule 纳入管理。主仓库维护子模块引用、整车启动脚本和公共说明。

所有使用但**不会修改**的第三方软件包（例如硬件驱动）应放置在 `3rd/` 目录下。

## 子模块分支自动切换

克隆并初始化子模块后，在主仓库根目录执行一次：

```bash
sh .githooks/install.sh
# 首次按当前 .gitmodules 同步各仓库的分支
sh .githooks/post-checkout HEAD HEAD 1
```

以后使用普通的 `git switch <分支>`，hook 会读取切换后的 `.gitmodules`，
将其中配置了 `branch` 的仓库切换到对应分支；没有配置的跳过。
`branch = .` 表示跟随主仓库同名分支。这里只处理本层配置，不递归处理嵌套子模块。
不需要添加 `--recurse-submodules`，避免同时按主仓库记录的提交检出子模块。

hook 不自动拉取或更新分支。本地目标分支不存在时，会从已有的 `origin/<分支>`
创建跟踪分支；远程引用缺失时，请在对应仓库执行 `git fetch origin`，再重新同步。
尚未初始化的仓库会报错跳过。未提交的修改阻止切换时不会强制覆盖；
此时主仓库及部分子模块可能已切换成功，需要查看报错后重新同步。

请将 `.gitmodules` 和 `.githooks/` 一起提交，并确保需要使用此规则的各主仓库分支都有这些文件。
Git 不会在 clone 后自动安装 hook，每位使用者需要执行一次上述安装命令。
按分支切换可能使子模块提交不同于主仓库记录的提交，因此 `git status` 中可能显示子模块已修改。

## 克隆、依赖与编译

建议将本仓库放置在 ROS 工作空间的 `src/` 目录中。以下以 `~/moma_github_ws` 为例；
克隆地址采用当前主仓库的 Moma-Patrol 组织地址。

```bash
# 准备 ROS 工作空间源码目录
mkdir -p ~/moma_github_ws/src
cd ~/moma_github_ws/src

# 克隆主仓库并初始化所有子模块；模型统一通过后面的下载脚本获取
GIT_LFS_SKIP_SMUDGE=1 git clone --recurse-submodules \
  https://github.com/Moma-Patrol/moma-patrol-system.git

# 进入主仓库，安装并首次执行分支同步 hook
cd moma-patrol-system
sh .githooks/install.sh
sh .githooks/post-checkout HEAD HEAD 1

# 返回 ROS 工作空间根目录：rosdep 与 catkin_make 均在这里执行
cd ../..
source /opt/ros/noetic/setup.bash

# 更新索引并安装工作空间依赖
rosdep update
rosdep install \
  --from-paths src \
  --ignore-src \
  --rosdistro noetic \
  -r -y

# 编译 ROS 1 工作空间
catkin_make \
  -j$(nproc) \
  -l$(nproc) \
  --cmake-args -DROS_EDITION=ROS1

# 加载当前工作空间环境
source devel/setup.bash
```

> [!TIP]
> 如果克隆时没有初始化子模块，在主仓库根目录执行：
>
> ```bash
> git pull
> GIT_LFS_SKIP_SMUDGE=1 git submodule update --init --recursive
> sh .githooks/post-checkout HEAD HEAD 1
> ```
>
> `git submodule update` 用于检出主仓库记录的提交；最后一条命令重新应用当前分支的 hook 规则。

## 检测模型下载

当前检测服务为 `detect_http`。使用其中的下载脚本准备模型与车型模板。

```bash
cd ~/moma_github_ws/src/moma-patrol-system/detect_http

# 使用整车检测服务对应的 Python 环境
source ~/miniconda3/etc/profile.d/conda.sh
conda activate detection

# 确认该环境已配置适合设备的推理依赖；补齐模型下载依赖
python -m pip install -U modelscope

# 只下载模型与车型模板，不启动 HTTP 服务
python models/download_models.py
```

- 脚本从 ModelScope 的 `Moma-Patrol/models` 补齐 `models/`，已有完整文件会跳过。
- 下载所用环境应与整车启动的 `CONDA_ENV` 一致，默认是 `detection`。
- 下载完成后，由 `start_all.sh` 启动检测服务。
- 独立联调需要下载后立即启动时，可运行 `python models/download_models.py --start`。
- 新环境的完整依赖和部署说明见 [detect_http/README.md](detect_http/README.md)。

## 整车启动与点云融合

```bash
cd ~/moma_github_ws/src/moma-patrol-system
bash start_all.sh

# 查看各阶段与节点日志
tmux attach -t robot
```

- `start_all.sh` 按监控阶段依次启动底盘、传感器、定位、导航、应用和巡检。
- 底盘驱动启动左、前、右三个 RoboSense 雷达，传感器阶段启动 MID360。
- 定位阶段新增独立的 `pointcloud_fusion` tmux 窗口，启动正式融合入口。
- 定位入口设置 `publish_scan:=false`，由融合入口统一输出 `/scan`。
- 等待 `/pointcloud_fused` 和 `/scan` 收到数据后才启动导航，等待失败则中止本轮后续启动。
- 机器人模型已经发布雷达 TF，整车启动传入 `broadcast_tf:=false`，避免重复发布。
- 正式运行保持 `enable_filter:=false`，旁路距离、地面和内外边界过滤。
- 机体区域剔除由独立的 `enable_self_filter` 控制，默认开启，在 `mid_laser_link` 坐标系中处理四路点云。
- 三组外参需按当前车辆标定并核对，整车入口使用 `extrinsics_ready:=true`。

```mermaid
flowchart LR
    MID["MID360 CustomMsg<br/>/livox/lidar"] --> CONV["转换为 PointCloud2<br/>mid_laser_link"]
    CONV --> FUSION["四路同步与外参变换"]
    RS["左 / 前 / 右 RoboSense"] --> FUSION
    FUSION --> BOX["机体盒子剔除<br/>MID360 坐标系"]
    BOX --> CLOUD["/pointcloud_fused"]
    CLOUD --> SCAN["点云转扫描<br/>/scan"]
    SCAN --> NAV["导航"]
```

机体盒子剔除同时满足以下严格不等式的点，边界上的点保留：

| 轴 | 剔除范围，单位 m |
|---|---|
| X | −1.0 < X < 0.1 |
| Y | −0.5 < Y < 0.5 |
| Z | −0.5 < Z < 2.0 |

边界在 `pointcloud_fusion/config/fusion.yaml` 的 `self_filter_bounds` 中配置。
开启在线调参时，可通过 rqt 的 `/pointcloud_fusion/self_filter_bounds` 调整。
详见 [pointcloud_fusion/README.md](pointcloud_fusion/README.md)。

## Git 命令说明

以下命令默认在主仓库根目录执行。
以 `battery` 为例，其仓库地址为 `https://github.com/Lucid-A/lebang_battery_driver.git`。

> [!IMPORTANT]
> 提交信息遵循 [Conventional Commits 规范](https://www.conventionalcommits.org/en/v1.0.0/)。
> 子模块内的修改先在子仓库提交，再在主仓库提交更新后的子模块引用。

> [!IMPORTANT]
> 提交后请按团队流程使用 `git push` 推送到远程仓库，先推子仓库，再推主仓库。
> 推送前同步对应分支并解决冲突；不要覆盖其他人的修改。

### 添加 Submodule

```bash
git submodule add https://github.com/Lucid-A/lebang_battery_driver.git battery
git add battery .gitmodules
git commit -m "chore(battery): add battery driver submodule"
```

> [!TIP]
> 远程仓库名称为 `lebang_battery_driver`，在本工作空间可以命名为 `battery`。
> 无需修改的第三方包应最终放在 `3rd/` 下。

### 移动 Submodule

```bash
git mv battery 3rd/battery
git add 3rd/battery .gitmodules
git commit -m "chore(battery): move battery to 3rd/battery"
```

### 更新 Submodule 到指定版本

```bash
git -C 3rd/battery fetch
git -C 3rd/battery checkout <commit-hash>
git add 3rd/battery
git commit -m "chore(battery): update battery to <short-hash>"
```

> [!NOTE]
> 只更新子模块提交时，无需再次执行 `git add .gitmodules`。

> [!TIP]
> 可以使用 `git submodule update --remote` 按子模块配置的分支更新远程版本。
> 该命令会改变子模块当前检出的提交，执行前确认本地修改已经处理。

### 删除 Submodule

```bash
git submodule deinit -f 3rd/battery # 删除本地工作空间中的注册信息和文件
git rm -f 3rd/battery               # 删除父仓库中的 submodule 引用
rm -rf .git/modules/3rd/battery     # 删除已删除 submodule 的本地缓存
git commit -m "chore: remove battery submodule"
```

## 各功能包的 README

### 机器人厂商提供

- [电池信息发布节点](https://github.com/Lucid-A/lebang_battery_driver/blob/6e3a86be3d8b97b30107e738b974ca5d68297a82/readme.md)

### 传感器驱动

- [Livox MID360 驱动](https://github.com/Lucid-A/livox_ros_driver2/blob/Guangtie/README.md)

### 自研功能包

- [四雷达标定与点云融合](pointcloud_fusion/README.md)
- [检测 HTTP 服务与模型下载](detect_http/README.md)
- [巡检流程](patrol/README.md)
- [HTTP 上报桥接](ros_http_bridge/README.md)
- [系统监控](moma_system_monitor/README.md)
- [导航](moma_nav/README.md)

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
