"""Reproducible multi-seed robustness benchmark for compatible 19D policies.

All intervention effects are hypothetical and come from ``adaptive.synthetic``.
This script must never be described as evidence from real learners.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from tuteur.adaptive.policy import LinUCBPolicy
from tuteur.adaptive.synthetic import generate_contexts, recovery_probabilities, rule_actions


# Two-sided 95 % Student-t critical values by degrees of freedom (n_seeds - 1): with only a few
# seeds, the normal 1.96 would understate the uncertainty.
T_CRITICAL_95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365,
                 8: 2.306, 9: 2.262, 10: 2.228, 14: 2.145, 19: 2.093, 29: 2.045}


def t_critical(df: int) -> float:
    usable = [k for k in T_CRITICAL_95 if k <= df]
    return T_CRITICAL_95[max(usable)] if df < 30 and usable else 1.96


def interval(values: np.ndarray) -> dict:
    half_width = t_critical(len(values) - 1) * values.std(ddof=1) / np.sqrt(len(values))
    return {
        "mean": float(values.mean()),
        "ci95_student_t_across_seeds": [
            float(values.mean() - half_width),
            float(values.mean() + half_width),
        ],
    }


def evaluate(actions: np.ndarray, probabilities: np.ndarray, costs: np.ndarray, seed: int) -> dict:
    rows = np.arange(len(actions))
    expected = probabilities[rows, actions] - costs[actions]
    oracle = np.max(probabilities - costs[None, :], axis=1)
    recovered = np.random.default_rng(seed).binomial(1, probabilities[rows, actions])
    return {
        "expected_reward": float(expected.mean()),
        "observed_synthetic_recovery_rate": float(recovered.mean()),
        "mean_regret": float((oracle - expected).mean()),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--checkpoint", type=Path, default=Path("models/linucb_demo_v1.json"))
    parser.add_argument("--output", type=Path, default=Path("results/rl_19d_multiseed.json"))
    parser.add_argument("--contexts", type=int, default=2_000)
    parser.add_argument("--seeds", type=int, nargs="+", default=[3101, 3102, 3103, 3104, 3105])
    args = parser.parse_args()

    policy = LinUCBPolicy.load(args.checkpoint)
    costs = policy.model.action_costs
    runs: list[dict] = []
    for seed in args.seeds:
        contexts = generate_contexts(args.contexts, seed)
        probabilities = recovery_probabilities(contexts)
        scaled = (contexts - policy.scaler.mean) / policy.scaler.scale
        started = time.perf_counter()
        linucb = np.asarray([policy.model.select(row, explore=False) for row in scaled])
        latency_us = (time.perf_counter() - started) * 1_000_000 / args.contexts
        rng = np.random.default_rng(seed + 10_000)
        actions = {
            "linucb": linucb,
            "rule_based": rule_actions(contexts),
            "random": rng.integers(0, len(costs), args.contexts),
        }
        for name, selected in actions.items():
            metrics = evaluate(selected, probabilities, costs, seed + 20_000)
            runs.append(
                {
                    "seed": seed,
                    "policy": name,
                    **metrics,
                    "inference_latency_us_per_context": latency_us if name == "linucb" else None,
                }
            )

    summary = {}
    for name in ("linucb", "rule_based", "random"):
        subset = [run for run in runs if run["policy"] == name]
        summary[name] = {
            metric: interval(np.asarray([run[metric] for run in subset]))
            for metric in ("expected_reward", "observed_synthetic_recovery_rate", "mean_regret")
        }
    by_policy = {
        name: {run["seed"]: run for run in runs if run["policy"] == name}
        for name in ("linucb", "rule_based", "random")
    }
    paired = {}
    for baseline in ("rule_based", "random"):
        diffs = np.asarray(
            [
                by_policy["linucb"][seed]["expected_reward"]
                - by_policy[baseline][seed]["expected_reward"]
                for seed in args.seeds
            ]
        )
        paired[f"linucb_minus_{baseline}_expected_reward"] = interval(diffs)

    report = {
        "synthetic": True,
        "notice": "Hypothetical simulator only; no EdNet or real-student intervention effects.",
        "checkpoint": str(args.checkpoint),
        "contexts_per_seed": args.contexts,
        "seeds_fixed_before_execution": args.seeds,
        "policies_excluded": {
            "epsilon_greedy": "No validated 19D platform checkpoint/implementation.",
            "neural_linucb": "Historical 118D research contract is incompatible.",
            "fug": "Historical 118D research contract is incompatible.",
        },
        "protocol": {
            "linucb_selection": "greedy (explore=False) on the frozen checkpoint",
            "training_seeds": [20261120, 20261220],
            "evaluation_seeds_disjoint_from_training": True,
            "same_contexts_for_all_policies_within_a_seed": True,
            "limitation": "Same hypothetical simulator family as the checkpoint training: "
            "in-distribution, optimistic, and not evidence on real learners.",
        },
        "runs": runs,
        "summary": summary,
        "paired_differences_across_seeds": paired,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
