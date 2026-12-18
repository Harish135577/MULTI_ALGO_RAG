"""Run validated pipeline transitions in stage order."""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from time import perf_counter
from typing import Any, Protocol

from pydantic import ValidationError

from core.inference import InferenceBudget, current_budget
from core.compatibility import (
    AlgorithmDescriptor, _DEFAULT_SELECTIONS, configured_toggles, evaluate_compatibility,
)
from core.contracts import (
    AnswerObject,
    AuthorizationBoundaryError,
    CompatibilityIssue,
    CompatibilityLevel,
    CompatibilityReport,
    ContractError,
    ContractViolationError,
    ErrorCategory,
    ErrorRecord,
    PipelineState,
    ResultReason,
    StageId,
    StageOutcome,
    commit_transition,
    record_bypass_transition,
)


STAGE_ORDER = tuple(StageId)
_REQUIRED = {StageId.RETRIEVAL, StageId.SYNTHESIS}
_TIMEOUTS = {
    StageId.QUERY: 10.0,
    StageId.ROUTING: 10.0,
    StageId.RETRIEVAL: 30.0,
    StageId.RERANKING: 15.0,
    StageId.SYNTHESIS: 120.0,
}


class RunStatus(StrEnum):
    FAILED = "failed"
    EVIDENCE_ONLY = "evidence_only"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    DEGRADED_COMPLETED = "degraded_completed"
    COMPLETED = "completed"


@dataclass(frozen=True, slots=True)
class StageExecutionResult:
    updates: dict[str, Any] = field(default_factory=dict)
    result_reason: ResultReason = ResultReason.SUCCESS
    message: str = ""
    insufficient_evidence: bool = False
    degraded: bool = False


@dataclass(frozen=True, slots=True)
class EmptyResult(StageExecutionResult):
    """A successful search with no matches."""

    result_reason: ResultReason = field(default=ResultReason.NO_RESULTS, init=False)


class StageHandler(Protocol):
    async def __call__(
        self,
        state: PipelineState,
        active_algorithms: tuple[str, ...],
        required_adapters: tuple[str, ...],
    ) -> StageExecutionResult: ...


@dataclass(frozen=True, slots=True)
class StageExecution:
    stage_id: StageId
    duration_ms: float
    message: str = ""
    recovered: bool = False
    insufficient_evidence: bool = False


@dataclass(frozen=True, slots=True)
class PipelineRun:
    state: PipelineState
    completion_status: RunStatus
    executions: tuple[StageExecution, ...] = ()


class _MissingHandler(ContractViolationError):
    pass


def _category(error: Exception) -> ErrorCategory:
    if isinstance(error, AuthorizationBoundaryError):
        return ErrorCategory.AUTHORIZATION
    if isinstance(error, TimeoutError):
        return ErrorCategory.TIMEOUT
    if isinstance(error, (ContractError, ValidationError)):
        return ErrorCategory.VALIDATION
    return ErrorCategory.INTERNAL


def _commit_result(
    state: PipelineState, stage: StageId, result: StageExecutionResult
) -> PipelineState:
    if not isinstance(result, StageExecutionResult) or not isinstance(result.updates, dict):
        raise ContractViolationError("Expected a stage result with a dictionary of updates")
    if result.updates.keys() & {"errors", "compatibility", "toggles"}:
        raise ContractViolationError("Handlers cannot change errors or execution configuration")
    if result.result_reason not in (ResultReason.SUCCESS, ResultReason.NO_RESULTS):
        raise ContractViolationError("Only the orchestrator may record stage failures or bypasses")
    if result.insufficient_evidence:
        if stage != StageId.SYNTHESIS or result.updates.get("answer") is None:
            raise ContractViolationError("Insufficient evidence requires a synthesis answer")
    answer = result.updates.get("answer")
    degraded = result.degraded or (
        stage == StageId.SYNTHESIS and isinstance(answer, AnswerObject) and answer.fallback_used
    )
    return commit_transition(
        state,
        stage,
        expected_version=state.state_version,
        updates=result.updates,
        outcome=StageOutcome.DEGRADED if degraded else StageOutcome.COMMITTED,
        reason=ResultReason.FALLBACK if degraded else result.result_reason,
    )


def _completion(state: PipelineState, executions: list[StageExecution]) -> RunStatus:
    if state.stage_records[-1].outcome == StageOutcome.BYPASSED and state.evidence_ledger:
        return RunStatus.EVIDENCE_ONLY
    if executions[-1].insufficient_evidence:
        return RunStatus.INSUFFICIENT_EVIDENCE
    if any(execution.recovered for execution in executions):
        return RunStatus.DEGRADED_COMPLETED
    return RunStatus.COMPLETED


_BRIDGE_STAGES = {
    "original_query_routing_guard": StageId.ROUTING,
    "evidence_ledger_claim_verifier": StageId.SYNTHESIS,
    "rank_or_calibrated_fusion": StageId.RETRIEVAL,
    "coverage_preserving_evidence_guard": StageId.RERANKING,
}


class PipelineOrchestrator:
    def __init__(
        self,
        handlers: Mapping[StageId, StageHandler],
        registry: Mapping[str, AlgorithmDescriptor] | None = None,
        stage_timeouts: Mapping[StageId, float] | None = None,
        active_adapters: Mapping[str, StageId] | None = None,
        local_provider: bool = False,
    ) -> None:
        self.active_adapters = dict(_BRIDGE_STAGES if active_adapters is None else active_adapters)
        self.local_provider = local_provider
        self.handlers = dict(handlers)
        self.registry = dict(registry) if registry is not None else None
        self.transform_timeout = (stage_timeouts or {}).get(StageId.QUERY, 25.0)
        self.timeouts = dict(_TIMEOUTS)
        if stage_timeouts is not None:
            self.timeouts.update(stage_timeouts)

    def _check_bridges(self, report: CompatibilityReport) -> CompatibilityReport:
        required_by = {issue.required_adapter: issue.stage_id for issue in report.issues}
        missing = []
        for bridge in report.required_adapters:
            stage = required_by[bridge]
            if self.active_adapters.get(bridge) != stage or not callable(self.handlers.get(stage)):
                missing.append(CompatibilityIssue(
                    stage_id=stage, level=CompatibilityLevel.BLOCKED,
                    message=f"Missing or inactive required adapter: {bridge}",
                ))
        if not missing:
            return report
        return report.model_copy(update={
            "level": CompatibilityLevel.BLOCKED, "issues": report.issues + tuple(missing),
        })

    async def run(self, state: PipelineState) -> PipelineRun:
        snapshot = state.model_dump()
        toggles = state.toggles
        if state.pipeline_config is not None:
            toggles = configured_toggles(state.pipeline_config)
            snapshot["toggles"] = toggles
        report = evaluate_compatibility(toggles, self.registry)
        report = self._check_bridges(report)
        snapshot["compatibility"] = report
        if report.level == CompatibilityLevel.BLOCKED:
            errors = list(state.errors)
            for issue in report.issues:
                if issue.level == CompatibilityLevel.BLOCKED:
                    errors.append(ErrorRecord(
                        stage_id=issue.stage_id,
                        category=ErrorCategory.VALIDATION,
                        message=f"CONFIGURATION: {issue.message}",
                    ))
            snapshot["errors"] = tuple(errors)
            return PipelineRun(PipelineState.model_validate(snapshot), RunStatus.FAILED)

        state = PipelineState.model_validate(snapshot)
        budget = None
        if state.pipeline_config is not None or toggles.selected_algorithms:
            budget = InferenceBudget.for_request(state.online and not self.local_provider)
        token = current_budget.set(budget)
        try:
            return await self._run_stages(state)
        finally:
            current_budget.reset(token)

    async def _run_stages(self, state: PipelineState) -> PipelineRun:
        executions = []
        for stage in STAGE_ORDER:
            if not getattr(state.toggles, stage.value):
                state = record_bypass_transition(state, stage, expected_version=state.state_version)
                executions.append(StageExecution(stage, 0.0))
                continue

            state, execution = await self._execute(state, stage)
            executions.append(execution)
            if state.stage_records[-1].outcome == StageOutcome.FAILED:
                return PipelineRun(state, RunStatus.FAILED, tuple(executions))

        return PipelineRun(state, _completion(state, executions), tuple(executions))

    async def _execute(
        self, state: PipelineState, stage: StageId
    ) -> tuple[PipelineState, StageExecution]:
        defaults = _DEFAULT_SELECTIONS.get(stage, ())
        selected = state.toggles.selected_algorithms.get(stage, defaults)
        algorithms = tuple(dict.fromkeys(selected))
        started = perf_counter()
        try:
            handler = self.handlers.get(stage)
            if handler is None:
                raise _MissingHandler(f"No handler for {stage.value}")

            # Frozen models still contain a mutable algorithm selection dictionary.
            isolated = PipelineState.model_validate(state)
            timeout = self.timeouts[stage]
            if stage == StageId.QUERY and {"hyde", "multi_query"}.intersection(algorithms):
                timeout = self.transform_timeout
            result = await asyncio.wait_for(
                handler(isolated, algorithms, state.compatibility.required_adapters),
                timeout=timeout,
            )
            committed = _commit_result(state, stage, result)
        except Exception as exc:
            elapsed = (perf_counter() - started) * 1000
            recovered = stage not in _REQUIRED and not isinstance(exc, AuthorizationBoundaryError)
            if stage in (StageId.QUERY, StageId.SYNTHESIS):
                message = f"{stage.value} failed"
            else:
                message = str(exc) or type(exc).__name__
            error = ErrorRecord(stage_id=stage, category=_category(exc), message=message)
            failed = commit_transition(
                state,
                stage,
                expected_version=state.state_version,
                updates={"errors": state.errors + (error,)},
                outcome=StageOutcome.DEGRADED if recovered else StageOutcome.FAILED,
                reason=ResultReason.FALLBACK if recovered else ResultReason.ERROR,
            )
            return failed, StageExecution(stage, elapsed, message, recovered=recovered)

        elapsed = (perf_counter() - started) * 1000
        return committed, StageExecution(
            stage, elapsed, result.message, insufficient_evidence=result.insufficient_evidence,
            recovered=committed.stage_records[-1].outcome == StageOutcome.DEGRADED,
        )
