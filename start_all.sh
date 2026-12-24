#!/usr/bin/env bash

set -euo pipefail

# Deterministic startup entrypoint. Every stage is opened only after the
# previous stage has reported READY through moma_system_monitor.
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
SESSION="${SESSION:-robot}"
# 重启清理：锁只覆盖清理过程，下一次运行仍可结束本轮启动。
restart_lock="${XDG_RUNTIME_DIR:-/tmp}/moma-start-all-${UID}-${SESSION}.lock"
exec 9>"$restart_lock"
flock -x 9

CONDA_SH="${CONDA_SH:-$HOME/miniconda3/etc/profile.d/conda.sh}"
CONDA_ENV="${CONDA_ENV:-detection}"
LOG_DIR="${LOG_DIR:-$HOME/diff_driver_log}"
ROBOT_TYPE="${DOBOT_TYPE:-cr5}"

if [[ -n "${WORKSPACE:-}" ]]; then
  WORKSPACE="$(cd -- "${WORKSPACE}" && pwd)"
elif [[ -f "${SCRIPT_DIR}/devel/setup.bash" ]]; then
  WORKSPACE="${SCRIPT_DIR}"
elif [[ -f "${SCRIPT_DIR}/../devel/setup.bash" ]]; then
  WORKSPACE="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
else
  WORKSPACE="$(cd -- "${SCRIPT_DIR}/../.." && pwd)"
fi

if [[ -d "${WORKSPACE}/src/moma-patrol-system/moma_system_monitor" ]]; then
  PROJECT_DIR="${WORKSPACE}/src/moma-patrol-system"
elif [[ -d "${WORKSPACE}/moma_system_monitor" ]]; then
  PROJECT_DIR="${WORKSPACE}"
else
  echo "Cannot locate moma-patrol-system under workspace: ${WORKSPACE}" >&2
  exit 1
fi

# Keep vendor SDK libraries process-local. In particular, MVS ships a libusb
# that conflicts with librealsense when it leaks into the RealSense nodelet.
ROS_SETUP="unset LD_LIBRARY_PATH LD_PRELOAD && source '${WORKSPACE}/devel/setup.bash'"
MVS_SETUP="${ROS_SETUP} && export LD_PRELOAD= && export LD_LIBRARY_PATH='${WORKSPACE}/devel/lib:/opt/ros/noetic/lib:/opt/ros/noetic/lib/x86_64-linux-gnu:/usr/lib/x86_64-linux-gnu:/opt/MVS/lib/64:/opt/MVS/lib/32:/usr/local/cuda/lib64'"
MONITOR_CTL="${WORKSPACE}/devel/lib/moma_system_monitor/monitor_ctl.py"
AUDIO_CONFIG="${PROJECT_DIR}/moma_system_monitor/config/audio.yaml"
AUDIO_ANNOUNCE_CONFIG="${PROJECT_DIR}/moma_system_monitor/config/audio_announce.yaml"

HTTP_BRIDGE_SCRIPT="${PROJECT_DIR}/ros_http_bridge/ros_http_bridge/http_bridge_node.py"
DETECT_HTTP_URL="${DETECT_HTTP_URL:-http://127.0.0.1:8080}"
PATROL_SCRIPT="${PROJECT_DIR}/patrol/patrol/patrol.py"

echo "Script directory: ${SCRIPT_DIR}"
echo "ROS workspace:    ${WORKSPACE}"
echo "Project directory: ${PROJECT_DIR}"

for script in "${HTTP_BRIDGE_SCRIPT}" "${PATROL_SCRIPT}"; do
  if [[ ! -f "${script}" ]]; then
    echo "Python script not found: ${script}" >&2
    exit 1
  fi
  chmod +x "${script}"
done

for required_file in "${WORKSPACE}/devel/setup.bash" "${MONITOR_CTL}" "${AUDIO_CONFIG}" "${AUDIO_ANNOUNCE_CONFIG}"; do
  if [[ ! -f "${required_file}" ]]; then
    echo "Required file not found: ${required_file}" >&2
    exit 1
  fi
done

process_start_time() {
  local stat
  local -a fields
  IFS= read -r stat < "/proc/$1/stat" || return 1
  read -ra fields <<< "${stat##*) }"
  [[ ${fields[0]} != Z ]] || return 1
  echo "${fields[19]}"
}

stop_previous_startup() {
  local target="=${SESSION}" pane_pids pid child started deadline sig dir script session_var
  local -a roots=()
  local -A tracked=()
  if tmux has-session -t "$target" 2>/dev/null; then
    pane_pids=$(tmux list-panes -s -t "$target" -F '#{pane_pid}')
    mapfile -t roots <<< "$pane_pids"
  fi
  # 只选择同一用户、项目和会话的旧脚本。新版入口持有或正在等待同一把锁。
  for dir in /proc/[0-9]*; do
    [[ -O $dir && -L $dir/fd/255 ]] || continue
    script=$(readlink "$dir/fd/255") || continue
    [[ ${script% (deleted)} == "$SCRIPT_DIR/start_all.sh" ]] || continue
    [[ ${dir##*/} != "$$" && ! "$dir/fd/9" -ef "$restart_lock" ]] || continue
    session_var=$(grep -za '^SESSION=' "$dir/environ" 2>/dev/null | tr -d '\0') || session_var=
    [[ ${session_var:-SESSION=robot} == "SESSION=$SESSION" ]] || continue
    roots+=("${dir##*/}")
  done

  (( ${#roots[@]} )) || return 0
  echo "[restart] 正在清理上一轮启动进程：$SESSION"
  # 在关闭窗口前收集各窗格和启动脚本的子进程。
  while (( ${#roots[@]} )); do
    pid=${roots[-1]}
    unset 'roots[-1]'
    [[ -z ${tracked[$pid]+known} ]] || continue
    started=$(process_start_time "$pid" 2>/dev/null) || continue
    tracked[$pid]=$started
    while read -r child; do roots+=("$child"); done < <(pgrep -P "$pid")
  done

  for sig in TERM KILL; do
    for pid in "${!tracked[@]}"; do
      [[ $(process_start_time "$pid" 2>/dev/null) == "${tracked[$pid]}" ]] || continue
      kill -s "$sig" "$pid" 2>/dev/null || true
    done
    if [[ $sig == TERM ]]; then
      tmux kill-session -t "$target" 2>/dev/null || true
      deadline=$((SECONDS + 10))
    else
      deadline=$((SECONDS + 3))
    fi
    while (( SECONDS < deadline )); do
      for pid in "${!tracked[@]}"; do
        if [[ $(process_start_time "$pid" 2>/dev/null) != "${tracked[$pid]}" ]]; then
          unset 'tracked[$pid]'
        fi
      done
      (( ${#tracked[@]} )) || break
      sleep 0.1
    done
    (( ${#tracked[@]} )) || break
  done
  if (( ${#tracked[@]} )) || tmux has-session -t "$target" 2>/dev/null; then
    echo "[restart] 旧会话清理未完成，本轮启动已取消" >&2
    return 1
  fi
  echo "[restart] 旧版 tmux 会话已清理"
}

# 兼容之前测试过的 systemd 版本；只停止它记录的本用户、本会话服务。
if [[ -n ${XDG_RUNTIME_DIR:-} && -d $XDG_RUNTIME_DIR/moma-patrol ]]; then
  prefix="moma-patrol-$(systemd-escape -- "$SESSION")"
  state="$XDG_RUNTIME_DIR/moma-patrol/$prefix.unit"
  if [[ -s $state ]]; then
    read -r unit < "$state"
    [[ $unit == "$prefix"-*.service && $unit != */* ]]
    loaded=$(systemctl --user show "$unit" -p LoadState --value) || [[ $loaded == not-found ]]
    if [[ $loaded != not-found ]]; then systemctl --user stop "$unit"; fi
    rm -f -- "$state"
  fi
fi
stop_previous_startup
exec 9>&-

mkdir -p "${LOG_DIR}"

monitor_begin_stage() {
  local stage_id="$1"
  echo "[startup] begin stage: ${stage_id}"
  timeout --foreground 30s bash -lc \
    "${ROS_SETUP} && python3 '${MONITOR_CTL}' begin '${stage_id}'"
}

monitor_wait_stage() {
  local stage_id="$1"
  local timeout_sec="$2"
  local control_timeout=$((timeout_sec + 15))
  echo "[startup] wait stage: ${stage_id} (timeout ${timeout_sec}s)"
  timeout --foreground "${control_timeout}s" bash -lc \
    "${ROS_SETUP} && python3 '${MONITOR_CTL}' wait '${stage_id}' '${timeout_sec}'"
}

monitor_wait_ready() {
  echo "[startup] wait monitor service"
  timeout --foreground 30s bash -lc \
    "${ROS_SETUP} && python3 -c \"import rospy; rospy.init_node('moma_startup_wait', anonymous=True, disable_signals=True); rospy.wait_for_service('/moma_system/get_health', timeout=25.0)\""
}

tmux new-session -d -s "${SESSION}" -n monitor
tmux send-keys -t "${SESSION}:monitor.0" \
  "${ROS_SETUP} && roslaunch moma_system_monitor monitor.launch" C-m
monitor_wait_ready
tmux split-window -h -t "${SESSION}:monitor.0"
tmux send-keys -t "${SESSION}:monitor.1" \
  "${ROS_SETUP} && python3 '${PROJECT_DIR}/moma_system_monitor/scripts/console_monitor.py'" C-m
tmux select-layout -t "${SESSION}:monitor" tiled

tmux new-window -t "${SESSION}" -n audio
tmux send-keys -t "${SESSION}:audio.0" \
  "${ROS_SETUP} && roslaunch robot_audio_player audio.launch config_file:='${AUDIO_CONFIG}'" C-m
tmux split-window -h -t "${SESSION}:audio.0"
tmux send-keys -t "${SESSION}:audio.1" \
  "${ROS_SETUP} && rosrun moma_system_monitor audio_announce.py _config:='${AUDIO_ANNOUNCE_CONFIG}'" C-m
tmux select-layout -t "${SESSION}:audio" tiled

monitor_begin_stage environment
monitor_wait_stage environment 30

monitor_begin_stage base_driver
BASE_DRIVER_LOG="${LOG_DIR}/diff_driver_$(date +%Y%m%d_%H%M%S).log"
tmux new-window -t "${SESSION}" -n base_driver
tmux send-keys -t "${SESSION}:base_driver.0" \
  "${ROS_SETUP} && export PATH="${WORKSPACE}/devel/bin:/opt/ros/noetic/bin:/usr/bin:/bin:/usr/sbin:/sbin" && roslaunch robot_driver diff_driver.launch --screen 2>&1 | tee '${BASE_DRIVER_LOG}'" C-m
monitor_wait_stage base_driver 60

# Reuse the system Joy input and velocity mux. The original speed node is disabled in robot_driver.
tmux new-window -t "${SESSION}" -n teleop
tmux send-keys -t "${SESSION}:teleop.0" \
  "${ROS_SETUP} && roslaunch teleop_joy_ctrl teleop_joy_ctrl.launch --screen \
  cmd_vel_topic:=/joy_teleop/cmd_vel start_takeover_mux:=false \
  restore_system_teleop_on_shutdown:=false" C-m

monitor_begin_stage sensors
tmux new-window -t "${SESSION}" -n sensors
tmux send-keys -t "${SESSION}:sensors.0" \
  "${ROS_SETUP} && roslaunch realsense2_camera rs_camera.launch align_depth:=true" C-m
tmux split-window -h -t "${SESSION}:sensors.0"
tmux send-keys -t "${SESSION}:sensors.1" \
  "${ROS_SETUP} && roslaunch livox_ros_driver2 msg_MID360.launch" C-m
tmux split-window -v -t "${SESSION}:sensors.1"
tmux send-keys -t "${SESSION}:sensors.2" \
  "${MVS_SETUP} && rosrun mvs camera_stream" C-m
tmux select-layout -t "${SESSION}:sensors" tiled
monitor_wait_stage sensors 90

monitor_begin_stage localization
tmux new-window -t "${SESSION}" -n localization
tmux send-keys -t "${SESSION}:localization.0" \
  "${MVS_SETUP} && roslaunch lm_bringup moma_localize.launch publish_scan:=true" C-m
tmux select-layout -t "${SESSION}:localization" tiled

# # The base driver already starts all three RoboSense lidars and their URDF TF.
# # Fusion owns /scan; keep the production filtering bypass and avoid duplicate TF.
# tmux new-window -t "${SESSION}" -n pointcloud_fusion
# tmux send-keys -t "${SESSION}:pointcloud_fusion.0" \
#   "${ROS_SETUP} && roslaunch pointcloud_fusion fusion.launch extrinsics_ready:=true broadcast_tf:=false enable_filter:=false publish_scan:=true scan_topic:=/scan" C-m
monitor_wait_stage localization 120

# # Require live fusion and scan messages before opening navigation.
# echo "[startup] wait fused pointcloud and /scan (timeout 45s)"
# timeout --foreground 45s bash -lc \
#   "${ROS_SETUP} && python3 -c \"import rospy; from sensor_msgs.msg import PointCloud2, LaserScan; rospy.init_node('moma_startup_wait_fusion', anonymous=True, disable_signals=True); rospy.wait_for_message('/pointcloud_fused', PointCloud2, timeout=20.0); rospy.wait_for_message('/scan', LaserScan, timeout=20.0); print('[startup] pointcloud fusion and /scan ready')\""

monitor_begin_stage navigation_robot
tmux new-window -t "${SESSION}" -n navigation
tmux send-keys -t "${SESSION}:navigation.0" \
  "${ROS_SETUP} && roslaunch moma_nav sentry_movebase.launch" C-m
tmux split-window -h -t "${SESSION}:navigation.0"
tmux send-keys -t "${SESSION}:navigation.1" \
  "${ROS_SETUP} && export DOBOT_TYPE='${ROBOT_TYPE}' && roslaunch dobot_v4_bringup bringup_v4.launch" C-m
tmux select-layout -t "${SESSION}:navigation" tiled
monitor_wait_stage navigation_robot 90

monitor_begin_stage application
tmux new-window -t "${SESSION}" -n application
tmux send-keys -t "${SESSION}:application.0" \
  "${ROS_SETUP} && source '${CONDA_SH}' && conda activate '${CONDA_ENV}' && cd '${PROJECT_DIR}' && rosrun ros_http_bridge http_bridge_node.py" C-m
tmux split-window -h -t "${SESSION}:application.0"
tmux send-keys -t "${SESSION}:application.1" \
  "${ROS_SETUP} && source '${CONDA_SH}' && conda activate '${CONDA_ENV}' && cd '${PROJECT_DIR}/detect_http' && export SKIP_REPORT_DATA='false' &&
python -m uvicorn detect_http.app:app --host 0.0.0.0 --port 8080 --log-level warning" C-m
tmux select-layout -t "${SESSION}:application" tiled
monitor_wait_stage application 90

# 在独立窗格启动灯控，巡检阶段可继续启动。
tmux new-window -t "${SESSION}" -n light
tmux send-keys -t "${SESSION}:light.0" \
  "${ROS_SETUP} && roslaunch moma_light light.launch" C-m

monitor_begin_stage patrol
tmux new-window -t "${SESSION}" -n patrol
tmux send-keys -t "${SESSION}:patrol.0" \
  "${ROS_SETUP} && conda deactivate && cd '${PROJECT_DIR}' && roslaunch patrol patrol.launch" C-m
monitor_wait_stage patrol 60

monitor_begin_stage complete
monitor_wait_stage complete 5

tmux select-window -t "${SESSION}:monitor"
echo "Startup sequence completed."
echo "Attach with: tmux attach -t ${SESSION}"
