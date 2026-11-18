# RealSense/MVS Library Isolation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Prevent RealSense nodelet startup from loading MVS's incompatible libusb while preserving the MVS camera environment.

**Architecture:** `start_all.sh` will define a clean ROS setup command that unsets inherited `LD_LIBRARY_PATH` and `LD_PRELOAD` before sourcing the workspace. MVS and localization commands will explicitly switch to a separate MVS library path after the clean ROS setup.

**Tech Stack:** Bash, ROS Noetic, Python `unittest` static checks.

**Spec:** `docs/superpowers/specs/2026-11-18-realsense-library-isolation-design.md`

## Global Constraints

- Do not modify RealSense or MVS driver source code.
- Keep the existing staged startup order and monitor commands unchanged.
- Do not include unrelated existing worktree changes in the commit.

## Review Focus

- An inherited `LD_LIBRARY_PATH` containing MVS paths must not reach RealSense or Livox.
- An inherited `LD_PRELOAD` must not reach ordinary ROS nodes.
- MVS must still receive its explicit SDK library paths.
- The generated shell command must remain valid under `set -euo pipefail`.

### Task 1: Isolate startup environments

**Files:**
- Modify: `start_all.sh`
- Create: `moma_system_monitor/test/test_start_all_library_isolation.py`

- [ ] Write static tests for clean ROS setup and explicit MVS setup.
- [ ] Run the tests and confirm they fail against the current script.
- [ ] Add `ROS_SETUP` and `MVS_SETUP` environment boundaries in `start_all.sh`.
- [ ] Route ordinary ROS commands through `ROS_SETUP` and MVS-dependent commands through `MVS_SETUP`.
- [ ] Run the static tests and `bash -n start_all.sh`.
- [ ] Commit only the intended startup isolation files and documentation.

### Task 2: Improve live startup diagnostics

**Files:**
- Modify: `moma_system_monitor/scripts/monitor_ctl.py`
- Create: `moma_system_monitor/src/moma_system_monitor/progress.py`
- Modify: `moma_system_monitor/src/moma_system_monitor/console_view.py`
- Test: `moma_system_monitor/test/test_monitor_progress.py`
- Modify: `moma_system_monitor/test/test_console_view.py`

- [ ] Report changing component health while `wait` is blocked on the readiness service.
- [ ] Convert ROS numeric status codes to readable names in both logs and the dashboard.
- [ ] Verify focused unit tests, Python compilation, and shell syntax.
