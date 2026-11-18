"""Transport-independent monitor orchestration core."""

from .health import ComponentSnapshot, HealthEvaluator
from .startup import ComponentState, StageDefinition, StartupController


class MonitorCore:
    def __init__(self, config):
        self.config = config or {}
        stages = [
            StageDefinition(
                stage_id=stage["id"],
                name=stage.get("name", stage["id"]),
                timeout_sec=float(stage.get("timeout_sec", 60.0)),
                components=list(stage.get("components", [])),
            )
            for stage in self.config.get("stages", [])
        ]
        self.evaluator = HealthEvaluator(self.config.get("components", {}))
        self.controller = StartupController(stages)
        self.component_results = {}

    def begin_stage(self, stage_id, now):
        return self.controller.begin_stage(stage_id, now)

    def wait_snapshot(self, snapshots, now):
        self.component_results = {
            name: self.evaluator.evaluate(name, snapshot, now)
            for name, snapshot in snapshots.items()
        }
        component_states = {
            name: ComponentState(
                name=name,
                status=result.status,
                critical=result.critical,
                failed_checks=result.failed_checks,
            )
            for name, result in self.component_results.items()
        }
        state = self.controller.evaluate_stage(component_states, now)
        return state, state.status in ("READY", "HEALTHY"), list(state.failed_checks)

    def evaluate_all(self, snapshots, now):
        self.component_results = {
            name: self.evaluator.evaluate(name, snapshot, now)
            for name, snapshot in snapshots.items()
        }
        return self.component_results

    @property
    def startup_state(self):
        return self.controller.state
