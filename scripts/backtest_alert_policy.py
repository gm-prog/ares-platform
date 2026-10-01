"""Offline backtest of a model-agnostic alert lifecycle policy."""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime
from pathlib import Path
import sys
from typing import Any, Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.run_anomaly_experiment import _write_json  # noqa: E402
from scripts.run_independent_run_backtest import run_backtest as run_independent_backtest  # noqa: E402
from services.anomaly_service.detection_policy import (  # noqa: E402
    AlertEpisode, AlertPolicyConfig, AlertState, DecisionVerdict, DetectorDecision,
    evaluate_alert_policy,
)
from services.anomaly_service.schemas import FEATURE_ORDER  # noqa: E402


def _decision(row: dict[str, Any]) -> DetectorDecision:
    return DetectorDecision(
        timestamp=datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00")),
        method=row["method"],
        source=row["source"],
        verdict=DecisionVerdict(row["verdict"]),
        score=row.get("score"),
        threshold=row.get("threshold"),
    )


def _episode_dict(episode: AlertEpisode) -> dict[str, Any]:
    return {
        "method": episode.method,
        "source": episode.source,
        "start_timestamp": episode.start_timestamp.isoformat(),
        "end_timestamp": episode.end_timestamp.isoformat() if episode.end_timestamp else None,
        "duration_windows": episode.duration_windows,
        "trigger_observations": [value.isoformat() for value in episode.trigger_observations],
        "recovery_observations": [value.isoformat() for value in episode.recovery_observations],
    }


def _normal_result(rows: Sequence[dict[str, Any]], config: AlertPolicyConfig) -> dict[str, Any]:
    decisions = [_decision(row) for row in rows]
    result = evaluate_alert_policy(decisions, config)
    active_states = {AlertState.ALERTING, AlertState.RECOVERING}
    normal_alert_windows = sum(
        decision.verdict is DecisionVerdict.NORMAL
        and (
            state in active_states
            or (index > 0 and result.states[index - 1] in active_states)
        )
        for index, (decision, state) in enumerate(zip(decisions, result.states, strict=True))
    )
    false_episodes = len(result.episodes)
    recovered = sum(episode.end_timestamp is not None for episode in result.episodes)
    return {
        "validation_normal_windows": len(decisions),
        "false_alert_episodes": false_episodes,
        "normal_windows_inside_alerts": normal_alert_windows,
        "normal_alert_window_rate": normal_alert_windows / len(decisions) if decisions else None,
        "false_alert_episode_rate": false_episodes / len(decisions) if decisions else None,
        "recovered_alert_episodes": recovered,
        "unrecovered_alert_episodes": false_episodes - recovered,
        "episodes": [_episode_dict(episode) for episode in result.episodes],
        "states": [state.value for state in result.states],
    }


def group_degraded_contexts(rows: Sequence[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Keep each contiguous degraded block from one source as its own context."""
    by_source: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_source[row["source"]].append(row)
    contexts = []
    for source, source_rows in by_source.items():
        ordered = sorted(source_rows, key=lambda row: (row["line_number"], row["timestamp"]))
        context: list[dict[str, Any]] = []
        previous_line: int | None = None
        for row in ordered:
            if context and row["line_number"] != previous_line + 1:
                contexts.append(context)
                context = []
            context.append(row)
            previous_line = row["line_number"]
        if context:
            contexts.append(context)
    for context in contexts:
        context.sort(key=lambda row: (row["timestamp"], row["source"], row["line_number"]))
    return sorted(contexts, key=lambda context: (
        context[0]["timestamp"], context[0]["source"], context[0]["line_number"]
    ))


def _degraded_context_result(
    rows: Sequence[dict[str, Any]], config: AlertPolicyConfig, context_index: int
) -> dict[str, Any]:
    decisions = [_decision(row) for row in rows]
    result = evaluate_alert_policy(decisions, config)
    detection_index = next(
        (index for index, state in enumerate(result.states) if state is AlertState.ALERTING),
        None,
    )
    recovered_episodes = sum(episode.end_timestamp is not None for episode in result.episodes)
    return {
        "context": context_index,
        "source": rows[0]["source"],
        "first_line_number": rows[0]["line_number"],
        "last_line_number": rows[-1]["line_number"],
        "degraded_windows": len(decisions),
        "episode_detected": detection_index is not None,
        "episodes_detected": int(detection_index is not None),
        "episodes_missed": int(detection_index is None),
        "policy_trigger_delay_windows": detection_index + 1 if detection_index is not None else None,
        "recovered_alert_episodes": recovered_episodes,
        "episodes": [_episode_dict(episode) for episode in result.episodes],
        "states": [state.value for state in result.states],
    }


def _method_fold_result(
    fold: dict[str, Any], method: str, config: AlertPolicyConfig,
) -> dict[str, Any]:
    evidence = fold[method]
    degraded_contexts = group_degraded_contexts(evidence["degraded_decisions"])
    return {
        "method": method,
        "validation_source": fold["validation_source"],
        "validation_decisions": evidence["validation_decisions"],
        "degraded_decisions": evidence["degraded_decisions"],
        "normal": _normal_result(evidence["validation_decisions"], config),
        "degraded_contexts": [
            _degraded_context_result(context, config, index)
            for index, context in enumerate(degraded_contexts, 1)
        ],
    }


def _method_behavior(result: dict[str, Any], method: str) -> list[tuple[Any, ...]]:
    return [
        (
            fold["methods"][method]["normal"]["false_alert_episodes"],
            fold["methods"][method]["normal"]["normal_windows_inside_alerts"],
            tuple((context["episode_detected"], context["policy_trigger_delay_windows"],
                   context["recovered_alert_episodes"])
                  for context in fold["methods"][method]["degraded_contexts"]),
        )
        for fold in result["folds"]
    ]


def run_policy_backtest(
    candidate_path: Path,
    telemetry_paths: Sequence[Path],
    config: AlertPolicyConfig = AlertPolicyConfig(),
) -> dict[str, Any]:
    evidence = run_independent_backtest(candidate_path, telemetry_paths)
    fold_results = []
    for fold in evidence["folds"]:
        fold_results.append({
            "fold": fold["fold"],
            "training_sources": fold["training_sources"],
            "validation_source": fold["validation_source"],
            "methods": {
                method: _method_fold_result(fold, method, config)
                for method in ("mean_baseline", "autoencoder")
            },
        })
    result = {
        "experiment": "ARES Phase 0.14 offline alert-policy backtest",
        "candidate": evidence["candidate"],
        "source_telemetry": evidence["source_telemetry"],
        "feature_order": list(FEATURE_ORDER),
        "architecture": evidence["architecture"],
        "training": evidence["training"],
        "fold_boundaries": [
            {"fold": fold["fold"], "training_sources": fold["training_sources"],
             "validation_source": fold["validation_source"]}
            for fold in evidence["folds"]
        ],
        "policy": {
            "trigger_consecutive_windows": config.trigger_consecutive_windows,
            "recovery_consecutive_windows": config.recovery_consecutive_windows,
            "unknown_semantics": "cancel pending trigger; preserve active alert and clear recovery evidence",
        },
        "repeated_degraded_evaluations": True,
        "folds": fold_results,
    }
    baseline_behavior = _method_behavior(result, "mean_baseline")
    ae_behavior = _method_behavior(result, "autoencoder")
    result["operational_comparison"] = (
        "same behavior" if baseline_behavior == ae_behavior else "different operational behavior"
    )
    return result


def render_markdown(result: dict[str, Any]) -> str:
    lines = [
        "# ARES Phase 0.14 - Model-Agnostic Alert Policy Backtest", "",
        "> Offline policy evaluation only. The live detector remains not ready.", "",
        f"- Trigger: {result['policy']['trigger_consecutive_windows']} consecutive anomalous windows.",
        f"- Recovery: {result['policy']['recovery_consecutive_windows']} consecutive normal windows.",
        f"- Baseline vs AE: **{result['operational_comparison']}** under identical policy settings.", "",
        "## Unseen normal validation", "",
        "| Fold | Method | Source | Normal windows | False alert episodes | Normal windows inside alerts | Alert-window rate | Recovered episodes | Episode rate |",
        "|---:|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for fold in result["folds"]:
        for method in ("mean_baseline", "autoencoder"):
            item = fold["methods"][method]
            normal = item["normal"]
            lines.append(
                f"| {fold['fold']} | {method} | {Path(item['validation_source']['source']).name} | "
                f"{normal['validation_normal_windows']} | {normal['false_alert_episodes']} | "
                f"{normal['normal_windows_inside_alerts']} | {normal['normal_alert_window_rate']} | "
                f"{normal['recovered_alert_episodes']} | "
                f"{normal['false_alert_episode_rate'] if normal['false_alert_episode_rate'] is not None else 'undefined'} |"
            )
    lines.extend(["", "## Degraded contexts by fold", "",
                  "The same degraded telemetry is evaluated repeatedly under fold-specific detector fits. Results remain per fold/context and are not pooled as independent production episodes.", "",
                  "| Fold | Method | Source | Degraded windows | Detected | Missed | Policy trigger delay (windows) | Recovered alert episodes |",
                  "|---:|---|---|---:|---:|---:|---:|---:|"])
    for fold in result["folds"]:
        for method in ("mean_baseline", "autoencoder"):
            for context in fold["methods"][method]["degraded_contexts"]:
                latency = context["policy_trigger_delay_windows"]
                lines.append(
                    f"| {fold['fold']} | {method} | {Path(context['source']).name} lines "
                    f"{context['first_line_number']}-{context['last_line_number']} | "
                    f"{context['degraded_windows']} | {context['episodes_detected']} | "
                    f"{context['episodes_missed']} | {latency if latency is not None else 'n/a'} | "
                    f"{context['recovered_alert_episodes']} |"
                )
    lines.extend(["", "## Limitations", "",
                  "The data contains few independent normal source files and controlled degraded examples. Trigger and recovery defaults are ARES prototype settings, not universal production recommendations. Alert-policy behavior does not establish detector quality or production readiness.", ""])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, default=PROJECT_ROOT / "data/telemetry/training/normal-candidate.jsonl")
    parser.add_argument("--telemetry", type=Path, nargs="+", default=sorted((PROJECT_ROOT / "data/telemetry").glob("*.jsonl")))
    parser.add_argument("--trigger-consecutive", type=int, default=2)
    parser.add_argument("--recovery-consecutive", type=int, default=2)
    parser.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "data/telemetry/training/phase-0.14")
    args = parser.parse_args()
    config = AlertPolicyConfig(args.trigger_consecutive, args.recovery_consecutive)
    result = run_policy_backtest(args.candidate, args.telemetry, config)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    _write_json(args.output_dir / "alert-policy.json", result)
    (args.output_dir / "alert-policy.md").write_text(render_markdown(result), encoding="utf-8", newline="\n")
    print(render_markdown(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
