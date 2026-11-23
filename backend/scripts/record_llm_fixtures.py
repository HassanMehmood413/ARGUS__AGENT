"""Record real LLM answers for the Phase 3 tests.  Run by hand; never by CI.

For each broken victim of the recorded kind cluster (``tests/kube_fixtures.py``)
this collects the evidence the way a real incident does, sends the prompt to
the real API through ``OpenAIProvider`` (the same code the application runs),
and stores the response body in ``tests/fixtures/llm/<victim>.json``.  The
tests replay those bodies on a mock transport (``tests/test_phase3_integration.py``).

The API key is read by this process only: from its environment
(``OPENAI_API_KEY``, ``OPENAI_BASE_URL``, ``OPENAI_MODEL``) or from the file
given with ``--env-file``.  It is never printed, and the script prints nothing
but the names of the files it writes.  A stored body keeps the model's answer,
the model name, the finish reason and the token counts; the response id, the
time and the name of the provider behind the endpoint are removed.  A body
that contains anything shaped like a key is not written.

Usage (from backend/):
    uv run python scripts/record_llm_fixtures.py --env-file <path to a .env>
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

import httpx2
from pydantic import SecretStr

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))  # the app and the recorded cluster

from app.agents.diagnosis import IncidentContext  # noqa: E402
from app.agents.evidence import Evidence  # noqa: E402
from app.agents.nodes.collect_evidence import collect_evidence  # noqa: E402
from app.agents.patterns import diagnose_from_patterns  # noqa: E402
from app.agents.state import AgentState  # noqa: E402
from app.config import Settings  # noqa: E402
from app.integrations.clients import Clients  # noqa: E402
from app.integrations.kubernetes_real import RealKubernetesClient  # noqa: E402
from app.integrations.llm import LLMUnavailableError, OpenAIProvider  # noqa: E402
from app.integrations.prometheus import FakeMetricsClient  # noqa: E402
from tests import kube_fixtures as kf  # noqa: E402

FIXTURES = BACKEND / "tests" / "fixtures" / "llm"

# Victim → the pod its alert names, as on the kind cluster.
VICTIMS: dict[str, str] = {
    "memory-zombie": kf.ZOMBIE_POD,
    "cursed-release": kf.CURSED_BROKEN_POD,
    "crash-wraith": kf.WRAITH_POD,
    "frozen-specter": kf.SPECTER_POD,
}

_SETTING_NAMES = ("OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_MODEL")
_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")
_KEY_SHAPES = re.compile(r"sk-[A-Za-z0-9_-]{16,}|Bearer\s+\S{16,}", re.IGNORECASE)
_DROPPED_FIELDS = ("id", "created", "provider", "system_fingerprint", "service_tier")


def read_settings(env_file: Path | None) -> dict[str, str]:
    """The three settings, from the file if one is given, else the environment."""
    if env_file is None:
        return {name: os.environ.get(name, "") for name in _SETTING_NAMES}
    values = {name: "" for name in _SETTING_NAMES}
    for line in env_file.read_text(encoding="utf-8-sig").splitlines():
        match = _LINE.match(line)
        if match and match.group(1).upper() in values:
            values[match.group(1).upper()] = match.group(2).strip().strip("\"'")
    return values


def scrub(body: dict[str, Any]) -> dict[str, Any]:
    """The response body without identifiers.  Refuses one that holds a key."""
    clean = {name: value for name, value in body.items() if name not in _DROPPED_FIELDS}
    clean["id"] = "gen-recorded"
    clean["created"] = 0
    if _KEY_SHAPES.search(json.dumps(clean)):
        raise ValueError("the response contains something shaped like a key; not written")
    return clean


async def evidence_for(pod: str, settings: Settings) -> AgentState:
    clients = Clients(
        kubernetes=RealKubernetesClient(
            settings, core_api=kf.FakeCoreApi(), apps_api=kf.FakeAppsApi()
        ),
        metrics=FakeMetricsClient(settings),
    )
    state = AgentState(incident_id="recording", pod_name=pod, namespace=kf.NAMESPACE)
    state.update(await collect_evidence(state, settings, clients))
    return state


async def record(values: dict[str, str]) -> int:
    settings = Settings(
        kubernetes_mode="real",
        watched_namespaces=[kf.NAMESPACE],
        llm_provider="openai",
        openai_api_key=SecretStr(values["OPENAI_API_KEY"]),
        openai_base_url=values["OPENAI_BASE_URL"],
        openai_model=values["OPENAI_MODEL"] or "gpt-4o-mini",
    )
    bodies: list[dict[str, Any]] = []

    async def keep(response: httpx2.Response) -> None:
        await response.aread()
        if response.status_code == 200:
            bodies.append(response.json())

    provider = OpenAIProvider(
        settings, http_client=httpx2.AsyncClient(event_hooks={"response": [keep]})
    )
    FIXTURES.mkdir(parents=True, exist_ok=True)
    failures = 0
    for victim, pod in VICTIMS.items():
        state = await evidence_for(pod, settings)
        context = IncidentContext(
            pod_name=pod,
            deployment_name=state.get("deployment_name") or victim,
            namespace=kf.NAMESPACE,
            evidence=Evidence.model_validate(state.get("evidence") or {}),
        )
        bodies.clear()
        try:
            await provider.diagnose(context, diagnose_from_patterns(context, settings))
        except LLMUnavailableError as exc:
            print(f"{victim}: no usable answer ({exc.kind}); nothing written")
            failures += 1
            continue
        path = FIXTURES / f"{victim}.json"
        path.write_text(json.dumps(scrub(bodies[-1]), indent=2, sort_keys=True) + "\n")
        print(f"wrote {path.relative_to(BACKEND).as_posix()}")
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--env-file", type=Path, help="read the three settings from this file")
    args = parser.parse_args()
    values = read_settings(args.env_file)
    if not values["OPENAI_API_KEY"]:
        print("no OPENAI_API_KEY: nothing recorded")
        return 2
    return asyncio.run(record(values))


if __name__ == "__main__":
    raise SystemExit(main())
