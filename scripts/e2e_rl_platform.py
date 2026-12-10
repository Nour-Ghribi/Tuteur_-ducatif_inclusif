"""Live end-to-end check: agentic service -> HTTP -> real RL service (uvicorn) -> reward -> update.

GenAI/RAG are the explicit offline mocks of the agentic layer (results flagged ``simulated``);
the RL service is the REAL FastAPI app, run as a separate process in ``experimental_online``
mode with a throw-away ledger and checkpoint directory. Synthetic student, no real data.

Usage: python scripts/e2e_rl_platform.py [--output results/rl_e2e_evidence.json]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def get_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=5) as response:  # noqa: S310 (localhost)
        return json.loads(response.read())


async def run(base: str) -> dict:
    from tutor_agentic.auth import Principal
    from tutor_agentic.config import Settings
    from tutor_agentic.schemas.common import PresentationFormat
    from tutor_agentic.schemas.requests import AnswerSubmission, ExperienceRequest, StudentAnswer
    from tutor_agentic.service import TutorService

    from tutor_agentic.integrations import build_adapters
    from tutor_agentic.telemetry import Telemetry

    settings = Settings(
        _env_file=None, environment="development", rl_service_url=base, adapter_timeout_s=5
    )
    telemetry = Telemetry()
    service = TutorService(
        settings=settings, adapters=build_adapters(settings, telemetry), telemetry=telemetry
    )
    student = Principal(subject_ref="synthetic-student-e2e", role="student", auth_mode="dev_stub")
    trace = []
    ready_before = get_json(f"{base}/ready")
    for attempt in range(1, 4):
        quiz = await service.create_experience(
            student,
            ExperienceRequest(
                message="Quiz me",
                course_id="demo-bio-101",
                topic="photosynthèse",
                requested_format=PresentationFormat.QUIZ,
            ),
        )
        question = quiz.ui.blocks[0].questions[0]
        wrong = await service.submit_answer(
            student,
            AnswerSubmission(
                question_id=question.question_id,
                answer=StudentAnswer(selected_option_id="b"),
                time_spent_s=10 + attempt,
            ),
        )
        card = wrong.ui.blocks[-1]
        retry = next(b for b in wrong.ui.blocks if b.type == "quiz").questions[0]
        remediation_text = next(
            (getattr(b, "body", None) or getattr(b, "text", None) for b in wrong.ui.blocks
             if b.type in {"explanation", "text"}),
            None,
        )
        before = get_json(f"{base}/ready")["ledger"]
        graded = await service.submit_answer(
            student,
            AnswerSubmission(
                question_id=retry.question_id,
                # attempt 2 fails the retry on purpose: r = 0 is a valid observation
                answer=StudentAnswer(selected_option_id="b" if attempt == 2 else "a"),
            ),
        )
        after = get_json(f"{base}/ready")
        trace.append(
            {
                "attempt": attempt,
                "block_types": [b.type for b in wrong.ui.blocks],
                "recommendation_id": card.recommendation_id,
                "strategy_id": card.strategy_id,
                "policy_type": card.policy_type,
                "policy_version_at_decision": card.policy_version,
                "action_scores": card.action_scores,
                "retry_item_type": retry.item_type,
                "retry_correct": graded.ui.blocks[0].is_correct,
                "policy_updates_before": before["policy_updates"],
                "policy_updates_after": after["ledger"]["policy_updates"],
                "policy_version_after": after["policy_version"],
                "remediation_excerpt": (remediation_text or "")[:120],
            }
        )
    await service.aclose()
    return {"ready_before": ready_before, "trace": trace, "ready_after": get_json(f"{base}/ready")}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "results" / "rl_e2e_evidence.json")
    args = parser.parse_args()
    port = free_port()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        env = {
            **os.environ,
            "PYTHONPATH": str(ROOT),
            "RL_LEARNING_MODE": "experimental_online",
            "RL_POLICY_CHECKPOINT": str(ROOT / "models" / "linucb_demo_v1.json"),
            "RL_STATE_DB_PATH": str(Path(tmp) / "ledger.sqlite3"),
            "RL_ONLINE_CHECKPOINT_PATH": str(Path(tmp) / "linucb_online.json"),
        }
        server = subprocess.Popen(  # noqa: S603
            [sys.executable, "-m", "uvicorn", "backend.rl.main:app", "--port", str(port),
             "--log-level", "warning"],
            cwd=ROOT,
            env=env,
        )
        base = f"http://127.0.0.1:{port}"
        try:
            for _ in range(60):
                try:
                    get_json(f"{base}/health")
                    break
                except OSError:
                    time.sleep(0.5)
            else:
                raise SystemExit("RL service did not start")
            evidence = asyncio.run(run(base))
            private_paths = [str(ROOT), tmp]
        finally:
            server.terminate()
            server.wait(timeout=10)
    evidence["notice"] = (
        "Offline validation: GenAI/RAG are mocks (simulated=true); RL service and LinUCB are real. "
        "Synthetic student; the checkpoint is simulation-trained."
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(evidence, indent=2)
    for path in private_paths:  # never publish local absolute paths
        for variant in (path, path.replace("\\", "/"), json.dumps(path)[1:-1]):
            text = text.replace(variant, "<local>")
    args.output.write_text(text, encoding="utf-8")
    print(json.dumps(evidence["trace"], indent=2))


if __name__ == "__main__":
    main()
