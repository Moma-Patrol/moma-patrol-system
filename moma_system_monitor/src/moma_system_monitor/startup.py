"""Deterministic startup stage state machine."""

from dataclasses import dataclass, field


# 启动播报和遥控检测共用 health.yaml 的默认阶段顺序。
STAGES = (
    "environment", "base_driver", "sensors", "localization",
    "navigation_robot", "application", "patrol", "complete",
)


@dataclass(frozen=True)
class StageDefinition:
    stage_id: str
    name: str
    timeout_sec: float
    components: list


@dataclass(frozen=True)
class ComponentState:
    name: str
    status: str
    critical: bool
    failed_checks: list = field(default_factory=list)


@dataclass
class StartupState:
    status: str
    stage_id: str = ""
    stage_name: str = ""
    stage_index: int = 0
    stage_total: int = 0
    progress: float = 0.0
    stage_started_at: float = 0.0
    waiting_for: str = ""
    error: str = ""
    failed_checks: list = field(default_factory=list)


class StartupController:
    def __init__(self, stages):
        self.stages = list(stages)
        self.stage_by_id = {stage.stage_id: stage for stage in self.stages}
        self.current_stage_id = ""
        self.current_stage_started_at = 0.0
        self.failed = False
        self.state = StartupState(status="IDLE", stage_total=len(self.stages))

    def begin_stage(self, stage_id, now):
        if stage_id not in self.stage_by_id:
            return self._failed_state("stage:{}:unknown".format(stage_id))
        if self.failed:
            return self._failed_state("startup:previous_stage_failed")

        requested_index = self._index(stage_id)
        if requested_index > 0:
            previous_stage_id = self.stages[requested_index - 1].stage_id
            if self.current_stage_id != previous_stage_id:
                return self._failed_state("stage:{}:out_of_order".format(stage_id))
            if self.state.status not in ("READY", "HEALTHY"):
                return self._failed_state("stage:{}:previous_not_ready".format(stage_id))

        stage = self.stage_by_id[stage_id]
        self.current_stage_id = stage_id
        self.current_stage_started_at = float(now)
        self.state = StartupState(
            status="WAITING",
            stage_id=stage.stage_id,
            stage_name=stage.name,
            stage_index=requested_index + 1,
            stage_total=len(self.stages),
            progress=float(requested_index) / max(1, len(self.stages)),
            stage_started_at=float(now),
        )
        return self.state

    def evaluate_stage(self, component_states, now):
        if not self.current_stage_id:
            return self._failed_state("startup:no_active_stage")
        if self.failed:
            return self.state

        stage = self.stage_by_id[self.current_stage_id]
        failed_checks = []
        waiting_checks = []
        for component_name in stage.components:
            component = component_states.get(component_name)
            if component is None:
                failed_checks.append("{}:not_started".format(component_name))
                continue
            if component.critical and component.status not in ("READY", "HEALTHY"):
                target = component.failed_checks or [component.status.lower()]
                failed_checks.extend("{}:{}".format(component.name, check) for check in target)
                waiting_checks.extend(failed_checks[-len(target):])

        if not failed_checks:
            self.state.status = "READY"
            self.state.progress = float(self._index(self.current_stage_id) + 1) / max(1, len(self.stages))
            self.state.waiting_for = ""
            self.state.error = ""
            self.state.failed_checks = []
            return self.state

        elapsed = float(now) - self.current_stage_started_at
        if elapsed >= stage.timeout_sec:
            self.failed = True
            self.state.status = "FAILED"
            self.state.error = "stage timeout: {}".format(stage.stage_id)
            self.state.failed_checks = ["timeout:{}".format(stage.stage_id)] + failed_checks
            self.state.waiting_for = ", ".join(waiting_checks)
        else:
            self.state.status = "WAITING"
            self.state.waiting_for = ", ".join(waiting_checks)
            self.state.error = ""
            self.state.failed_checks = failed_checks
        return self.state

    def _index(self, stage_id):
        if not stage_id:
            return -1
        return next(index for index, stage in enumerate(self.stages) if stage.stage_id == stage_id)

    def _failed_state(self, reason):
        self.failed = True
        self.state = StartupState(
            status="FAILED",
            stage_id=self.current_stage_id,
            stage_total=len(self.stages),
            error=reason,
            failed_checks=[reason],
        )
        return self.state
