#!/usr/bin/env bash
# 停止指定 tmux 会话和同一项目中仍在执行的启动脚本。
set -euo pipefail

die() { echo "[stop] $*" >&2; exit 1; }

# /proc 的第 22 个字段是进程启动时间。发信号前再核对，避免 PID 被复用。
start_time() {
  local stat
  local -a fields
  IFS= read -r stat < "/proc/$1/stat" || return 1
  read -ra fields <<< "${stat##*) }"
  [[ ${fields[0]} != Z ]] || return 1
  echo "${fields[19]}"
}

collect_tree() {
  local pid=$1 child started
  [[ -O /proc/$pid && -z ${tracked[$pid]+seen} ]] || return 0
  started=$(start_time "$pid" 2>/dev/null) || return 0
  tracked[$pid]=$started
  while read -r child; do
    collect_tree "$child"
  done < <(pgrep -P "$pid")
}

signal_tracked() {
  local signal=$1 pid
  for pid in "${!tracked[@]}"; do
    [[ $(start_time "$pid" 2>/dev/null) == "${tracked[$pid]}" ]] || continue
    kill -s "$signal" "$pid" 2>/dev/null || true
  done
}

wait_for_exit() {
  local deadline=$((SECONDS + $1)) pid
  while (( ${#tracked[@]} )); do
    for pid in "${!tracked[@]}"; do
      if [[ $(start_time "$pid" 2>/dev/null) != "${tracked[$pid]}" ]]; then
        unset 'tracked[$pid]'
      fi
    done
    (( ${#tracked[@]} && SECONDS < deadline )) || break
    sleep 0.2
  done
}

stop_system() {
  local session=$1 launcher=$2 socket=$3 lock=$4
  local dir pid script owner_session panes target="=$session"
  local -A tracked=()
  local -a mux=(tmux -S "$socket")
  exec 9>"$lock"
  flock -x 9

  # 先停止启动流程，防止它在收集窗格的同时继续创建新窗口。
  for dir in /proc/[0-9]*; do
    [[ -O $dir && -L $dir/fd/255 ]] || continue
    script=$(readlink "$dir/fd/255") || continue
    [[ ${script% (deleted)} == "$launcher" ]] || continue
    [[ ! "$dir/fd/9" -ef "$lock" ]] || continue  # 正等待下一轮启动的脚本
    owner_session=$(grep -za '^SESSION=' "$dir/environ" | tr -d '\0') || owner_session=
    [[ ${owner_session:-SESSION=robot} == "SESSION=$session" ]] || continue
    collect_tree "${dir##*/}"
  done
  signal_tracked TERM
  wait_for_exit 2
  signal_tracked KILL

  if "${mux[@]}" has-session -t "$target" 2>/dev/null; then
    panes=$("${mux[@]}" list-panes -s -t "$target" -F '#{pane_pid}')
    while read -r pid; do collect_tree "$pid"; done <<< "$panes"
    echo "[stop] 正在停止 $session 会话及其进程"
    signal_tracked TERM
    "${mux[@]}" kill-session -t "$target" 2>/dev/null || true
  fi
  wait_for_exit 10
  if (( ${#tracked[@]} )); then
    signal_tracked KILL
    wait_for_exit 3
  fi
  (( ${#tracked[@]} == 0 )) || die "仍有进程存活：${!tracked[*]}"
  if "${mux[@]}" has-session -t "$target" 2>/dev/null; then die "会话仍存在：$session"; fi
  echo "[stop] 检查完成：会话 $session 已关闭，已跟踪的进程均已退出。"
}

# 由用户级 systemd 执行清理。这样关闭 monitor 窗格后仍能完成校验。
if [[ ${1:-} == --worker && $# == 5 ]]; then
  stop_system "$2" "$3" "$4" "$5"
  exit 0
fi
(( $# == 0 )) || die "用法：SESSION=robot rosrun moma_system_monitor stop_system.sh"
session=${SESSION:-robot}
[[ $session =~ ^[a-zA-Z0-9_-]+$ ]] || die "无效的会话名：$session"
self=$(readlink -f "$0")
project=${MOMA_PROJECT_DIR:-$(dirname "$self")/../..}
launcher=$(realpath -e "$project/start_all.sh") || die "请用 MOMA_PROJECT_DIR 指定含 start_all.sh 的项目目录"
command -v tmux >/dev/null || die "找不到 tmux"
# 把调用方的 socket 传给服务，即使会话已经退出也不会误用另一个 tmux 服务。
if ! socket=$(tmux display-message -p '#{socket_path}' 2>/dev/null) || [[ -z $socket ]]; then
  socket=${TMUX:-}
  socket=${socket%%,*}
  socket=${socket:-${TMUX_TMPDIR:-/tmp}/tmux-$UID/default}
fi
lock="${XDG_RUNTIME_DIR:-/tmp}/moma-start-all-${UID}-$session.lock"
unit="moma-stop-$session"
echo "[stop] 停止任务日志：journalctl --user -u $unit"
exec systemd-run --user --unit="$unit" --collect --wait \
  /bin/bash "$self" --worker "$session" "$launcher" "$socket" "$lock"
