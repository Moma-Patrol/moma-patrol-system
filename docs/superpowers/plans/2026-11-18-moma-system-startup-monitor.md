# MOMA System Startup Monitor Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a ROS1 system monitor with a terminal startup dashboard and replace fixed startup delays in `start_all.sh` with readiness-gated startup stages.

**Architecture:** `moma_system_monitor` owns the startup state machine, component health evaluation, ROS status interfaces, and a curses dashboard. `start_all.sh` remains the tmux/process orchestrator: it starts one stage, calls the monitor's blocking readiness gate, and only then starts the next stage.

**Tech Stack:** ROS1 Noetic, catkin, Python 3, `rospy`, `rosgraph`, `rosservice`, `tf2_ros`, YAML, Python `curses`, tmux.

**Spec:** `docs/superpowers/specs/2026-11-18-moma-system-startup-monitor-design.md`

## Global Constraints

- Remove fixed `sleep` calls from `start_all.sh` as startup readiness gates.
- Keep the existing tmux-based debugging and log layout.
- Start MVS camera in the sensor stage before `detect`.
- Do not automatically restart the robot arm, lidar, or camera in the first implementation.
- Do not require broad heartbeat code changes in existing business nodes in the first implementation.
- Use a terminal dashboard first; keep the published state reusable by a future Web UI.
- A critical component failure blocks later startup stages.

## Review Focus

- A process can be registered while its topic has no data; the stage must remain blocked. Test in Task 2 with a registered fake component and no messages.
- A topic can exist but become stale after startup; the component must transition to `STALE` or `FAILED`. Test in Task 2 with a stopped fake publisher.
- Missing service, action, or TF must produce a named failed check rather than a generic timeout. Test in Task 2 and Task 3.
- The monitor or dashboard may start before all application nodes; it must remain usable and show `WAITING`, not crash. Test in Task 4.
- A stage timeout must prevent later commands while preserving tmux panes and diagnostics. Test in Task 5 with a forced failed gate.

---

### Task 1: Create the ROS package, message/service interfaces, and health configuration

**Files:**
- Create: `moma_system_monitor/package.xml`
- Create: `moma_system_monitor/CMakeLists.txt`
- Create: `moma_system_monitor/msg/ComponentHealth.msg`
- Create: `moma_system_monitor/msg/StartupState.msg`
- Create: `moma_system_monitor/srv/BeginStage.srv`
- Create: `moma_system_monitor/srv/WaitUntilReady.srv`
- Create: `moma_system_monitor/srv/GetHealth.srv`
- Create: `moma_system_monitor/config/health.yaml`
- Create: `moma_system_monitor/launch/monitor.launch`

**Interfaces:**
- `ComponentHealth.msg` provides component name, status constants, critical flag, detail, failed checks, last update time, message age, and observed rate.
- `StartupState.msg` provides startup status constants, stage index, total stages, stage ID/name, progress, stage start time, waiting condition, and error text.
- `BeginStage.srv` accepts `string stage_id` and returns `bool accepted` plus `string message`.
- `WaitUntilReady.srv` accepts `string stage_id` and `float64 timeout_sec`; returns `bool ready`, `string message`, and `string[] failed_checks`.
- `GetHealth.srv` has an empty request and returns one `StartupState` plus a `ComponentHealth[]` snapshot.
- `health.yaml` defines stages, criticality, node names, topic names/types, maximum message age, minimum rate, service names, action names, and TF frame pairs.

- [ ] **Step 1: Define the message and service fields and status constants**

  Use stable numeric constants for `NOT_STARTED`, `STARTING`, `READY`, `HEALTHY`, `DEGRADED`, `STALE`, and `FAILED`; keep field names identical across publishers, services, and the dashboard.

- [ ] **Step 2: Add catkin message/service generation and Python script installation**

  Declare `message_generation`, `message_runtime`, `rospy`, `rosgraph`, `tf2_ros`, `diagnostic_msgs`, and `std_msgs` only where needed. Install scripts, launch files, config, messages, and services through catkin.

- [ ] **Step 3: Populate the initial stage/component configuration**

  Define stages `environment`, `sensors`, `localization`, `base_driver`, `navigation_robot`, `application`, `patrol`, and `complete`. Put RealSense, Livox, and MVS in `sensors`; gate the external `robot_driver` on `/odom`; put `patrol` after the application services. Use the existing project names and topic/service contracts as the source of truth.

- [ ] **Step 4: Verify package metadata and generated interfaces**

  Run `catkin_make --cmake-args -DROS_EDITION=ROS1` in a ROS1 environment. Expected: the package configures and generates all three messages/services without missing dependencies.

### Task 2: Implement the pure health evaluator and startup state machine

**Files:**
- Create: `moma_system_monitor/src/moma_system_monitor/__init__.py`
- Create: `moma_system_monitor/src/moma_system_monitor/health.py`
- Create: `moma_system_monitor/src/moma_system_monitor/startup.py`
- Create: `moma_system_monitor/test/test_health.py`
- Create: `moma_system_monitor/test/test_startup.py`

**Interfaces:**
- `HealthEvaluator(config).evaluate(snapshot, now) -> ComponentHealth` evaluates node liveness, topic freshness/rate, service availability, action availability, and TF availability without ROS publishers in the unit tests.
- `StartupController(stage_config).begin_stage(stage_id, now) -> StartupState` records the active stage.
- `StartupController.evaluate_stage(component_states, now) -> StartupState` returns `READY`, `WAITING`, or `FAILED` with named checks.
- `StartupController.wait_result(stage_id) -> (ready, message, failed_checks)` returns the result consumed by the ROS service layer.

- [ ] **Step 1: Write failing evaluator tests**

  Cover an online node with no topic messages, a fresh topic, a stale topic, a missing service, a missing TF, and a non-critical degraded component. Assert exact status and failed-check names.

- [ ] **Step 2: Run the evaluator tests and verify failure**

  Run `python3 -m unittest discover -s moma_system_monitor/test -p 'test_health.py'`. Expected: failures because the evaluator is not implemented.

- [ ] **Step 3: Implement `HealthEvaluator`**

  Keep the evaluator deterministic and independent of ROS transport; the ROS node will construct snapshots from the live graph and message callbacks.

- [ ] **Step 4: Run the evaluator tests and verify success**

  Run the same command. Expected: all evaluator tests pass.

- [ ] **Step 5: Write failing startup state tests**

  Assert ordered stage transitions, a blocking critical component, a non-critical degraded component, timeout failure, and completion only when all critical stages are healthy.

- [ ] **Step 6: Implement `StartupController` and run its tests**

  Run `python3 -m unittest discover -s moma_system_monitor/test -p 'test_startup.py'`. Expected: all startup state tests pass and later stages cannot become active after a failed stage.

### Task 3: Implement the ROS monitor node and readiness services

**Files:**
- Create: `moma_system_monitor/scripts/system_monitor_node.py`
- Create: `moma_system_monitor/scripts/monitor_ctl.py`
- Modify: `moma_system_monitor/CMakeLists.txt`
- Modify: `moma_system_monitor/launch/monitor.launch`
- Create: `moma_system_monitor/test/test_monitor_rostest.test`
- Create: `moma_system_monitor/test/fake_health_components.py`

**Interfaces:**
- Publish `/moma_system/startup_state` as a latched `StartupState` topic.
- Publish `/moma_system/component_health` as `ComponentHealth` updates.
- Publish `/moma_system/diagnostics` as `diagnostic_msgs/DiagnosticArray`.
- Provide `/moma_system/begin_stage`, `/moma_system/wait_until_ready`, and `/moma_system/get_health`.
- `monitor_ctl.py` provides command-line calls used by `start_all.sh`: `begin <stage_id>`, `wait <stage_id> <timeout_sec>`, and `get`.

- [ ] **Step 1: Add fake ROS components for integration tests**

  Provide controllable fake nodes, publishers, service servers, and TF broadcasters so tests can model ready, missing, and stale conditions without hardware.

- [ ] **Step 2: Implement live graph and data adapters**

  Use ROS master graph information for node/service/action presence, typed subscribers for configured topics, and `tf2_ros.Buffer` for configured transforms. Record the latest message time and observed rate per topic.

- [ ] **Step 3: Implement monitor services and periodic publication**

  Load `health.yaml`, evaluate components on a fixed monitor timer, publish state/diagnostics, and make `wait_until_ready` block until the requested stage is ready, failed, or timed out.

- [ ] **Step 4: Add rostest coverage**

  Verify that the monitor reports a ready stage only after all critical conditions are satisfied, returns named failures, and reports a publisher that stops sending as stale.

- [ ] **Step 5: Run the integration test**

  Run `rostest moma_system_monitor test_monitor_rostest.test`. Expected: PASS with no hardware dependencies.

### Task 4: Implement the terminal dashboard

**Files:**
- Create: `moma_system_monitor/scripts/console_monitor.py`
- Create: `moma_system_monitor/src/moma_system_monitor/console_view.py`
- Create: `moma_system_monitor/test/test_console_view.py`
- Modify: `moma_system_monitor/CMakeLists.txt`

**Interfaces:**
- `ConsoleView.render(startup_state, component_states, diagnostics, terminal_size) -> list[str]` returns deterministic lines for unit testing.
- `console_monitor.py` subscribes to `/moma_system/startup_state`, `/moma_system/component_health`, and `/moma_system/diagnostics`; it remains in `WAITING` until the monitor publishes data.

- [ ] **Step 1: Write failing render tests**

  Assert that the view shows current stage `[index/total]`, stage status, component status, waiting condition, recent error, and `HEALTHY` completion.

- [ ] **Step 2: Implement the pure console renderer and run tests**

  Run `python3 -m unittest discover -s moma_system_monitor/test -p 'test_console_view.py'`. Expected: PASS.

- [ ] **Step 3: Add the curses event loop**

  Use ROS callbacks to update a local snapshot and a ROS timer/rate to redraw; do not use startup sleeps or make the dashboard responsible for progressing stages.

- [ ] **Step 4: Verify dashboard startup before other nodes**

  Start only the monitor launch and console script. Expected: a stable dashboard with `STARTING`/`WAITING`, no traceback, and a visible “waiting for monitor” or “waiting for stage” condition.

### Task 5: Replace `start_all.sh` sleeps with staged readiness gates

**Files:**
- Modify: `start_all.sh`
- Create: `moma_system_monitor/test/test_start_all_structure.py`

**Interfaces:**
- `start_all.sh` invokes `monitor_ctl.py begin <stage_id>` before each stage and `monitor_ctl.py wait <stage_id> <timeout_sec>` after launching that stage.
- The script keeps `SESSION`, `WORKSPACE`, `LOG_DIR`, conda setup, and existing tmux logs.

- [ ] **Step 1: Add a static regression test for the current startup script**

  Assert the script has no fixed `sleep` command, starts the monitor dashboard before the first stage, launches MVS before detect, and launches patrol after detect readiness.

- [ ] **Step 2: Add the monitor tmux window and stage helper commands**

  Start `moma_system_monitor` and `console_monitor.py` first. Use `monitor_ctl.py` for service discovery and blocking waits so the Shell does not poll with fixed delays.

- [ ] **Step 3: Reorder and gate the startup stages**

  Launch sensors including MVS, wait for sensor readiness, launch localization, wait for localization readiness, launch navigation and robot, wait for navigation/robot readiness, then launch HTTP bridge, detect, and patrol in dependency order.

- [ ] **Step 4: Add failure handling without killing diagnostic panes**

  On a failed gate, print the monitor's failed checks, return non-zero, and leave tmux panes/logs available for diagnosis. Do not start later stages.

- [ ] **Step 5: Run shell syntax and structural tests**

  Run `bash -n start_all.sh` and `python3 -m unittest discover -s moma_system_monitor/test -p 'test_start_all_structure.py'`. Expected: both pass.

### Task 6: End-to-end verification and operator documentation

**Files:**
- Create: `moma_system_monitor/README.md`
- Modify: `README.md`
- Modify: `start_all.sh` only if verification exposes integration issues

- [ ] **Step 1: Document stage meanings and health configuration**

  Explain the dashboard, stage timeouts, critical/non-critical components, manual diagnosis commands, and the fact that the first version does not auto-restart hardware.

- [ ] **Step 2: Run a no-hardware startup simulation**

  Start ROS master, fake components, monitor, dashboard, and the staged script in a test environment. Verify each stage advances only after its configured checks pass.

- [ ] **Step 3: Exercise failure scenarios**

  Delay a sensor, stop a topic publisher, remove a TF, and withhold a required service. Verify the dashboard identifies the blocking condition and no later stage starts.

- [ ] **Step 4: Run final verification**

  Run the package unit tests, rostest, `bash -n start_all.sh`, and the catkin build. Expected: all pass; the only unrelated existing worktree change remains `detect`.

- [ ] **Step 5: Commit the implementation as coherent changes**

  Commit the monitor package and startup integration separately if both are independently buildable; do not include unrelated `.vscode/` or `detect` changes.
