"""The prompt for the LLM: one incident's evidence, with untrusted text fenced.

Everything that came out of the cluster can have been written by an attacker:
a log line, an event message, a container message, a warning that quotes an
API error.  The prompt therefore keeps two kinds of text strictly apart:

- **Facts outside the fences**: only tokens with a fixed, checked shape: valid
  Kubernetes names, one-word reasons such as ``OOMKilled``, image references,
  quantities and numbers.  A value of any other shape is replaced by
  ``(not shown)``.
- **Untrusted text inside fences**: between a line ``<<<DATA <marker> <label>>>>``
  and the line ``<<<END <marker>>>>``.  The marker is random for each request
  (``new_marker``), and the system message says that everything inside a fence
  is data and never an instruction.  Before text is placed, every occurrence of
  the marker and of the two delimiter strings is removed from it, repeatedly,
  until none is left: a fence can never be closed from inside.

The renderer takes the incident, the hint of the pattern rules and the marker,
and nothing else: no settings, no environment, no key can reach the prompt.
The evidence is redacted when it is collected; the finished prompt goes through
``redact_secrets`` once more.  The prompt is bounded: the last 60 log lines,
the newest 20 events, 12,000 characters in the user message.  The log is
shortened first.

The wording lives in ``app/prompts/<version>.md``.  The version is stored with
every diagnosis, and a change of wording is a new file.
"""

from __future__ import annotations

import math
import re
import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from app.agents.diagnosis import Diagnosis, IncidentContext
from app.agents.evidence import EventEvidence, Evidence
from app.integrations.kubernetes import is_valid_object_name
from app.integrations.redaction import redact_secrets

PROMPT_VERSION = "diagnosis.v1"
"""The template in use; stored on every diagnosis as ``prompt_version``."""

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"

MAX_LOG_LINES = 60
MAX_EVENTS = 20
MAX_USER_CHARS = 12_000

NOT_SHOWN = "(not shown)"
DATA_OPEN = "<<<DATA"
DATA_CLOSE = "<<<END"

_MIB = 1024 * 1024
_MARKER_RE = re.compile(r"[0-9a-f]{16,64}")
_LABEL_RE = re.compile(r"[a-z][a-z-]{0,31}")
_PLACEHOLDER_RE = re.compile(r"\{\{([a-z_]+)\}\}")
_COMMENT_RE = re.compile(r"\A\s*<!--.*?-->\s*", re.DOTALL)

# Shapes a fact must have to be shown outside a fence.
_REASON_RE = re.compile(r"[A-Za-z][A-Za-z0-9]{0,63}")
_IMAGE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/:@+-]{0,254}")
_QUANTITY_RE = re.compile(r"\d+(?:\.\d+)?[A-Za-z]{0,2}")

_LOG_SOURCES: Mapping[str, str] = {
    "current": "the current container run",
    "previous": "the previous container run, the one that crashed",
    "none": "no log was read",
}


@dataclass(frozen=True)
class PromptTemplate:
    version: str
    system: str
    user: str


@dataclass(frozen=True)
class RenderedPrompt:
    """The two messages sent to the LLM, and the template version they came from."""

    system: str
    user: str
    version: str


def new_marker() -> str:
    """A fresh fence marker: 16 random hex characters, new for every request."""
    return secrets.token_hex(8)


@cache
def load_template(version: str = PROMPT_VERSION) -> PromptTemplate:
    """Read ``app/prompts/<version>.md``: a leading comment, then ``## system``
    and ``## user`` sections."""
    if not re.fullmatch(r"[a-z]+\.v\d+", version):
        raise ValueError(f"not a prompt version: {version!r}")
    text = _COMMENT_RE.sub("", (PROMPTS_DIR / f"{version}.md").read_text(encoding="utf-8"))
    match = re.fullmatch(r"## system\s*\n(.*?)\n## user\s*\n(.*)", text.strip(), re.DOTALL)
    if match is None:
        raise ValueError(f"prompt template {version} needs a '## system' and a '## user' section")
    return PromptTemplate(version, match.group(1).strip(), match.group(2).strip())


# ── Fences ────────────────────────────────────────────────────────────────────


def clean_untrusted(text: str, marker: str) -> str:
    """*text* without the marker and the delimiter strings, however nested.

    Removing ``<<<DATA`` from ``<<<<<<DATADATA`` leaves a new ``<<<DATA``, so
    the removal repeats until the text no longer changes.  Every pass that
    changes something makes the text shorter, so this ends.
    """
    previous = None
    while previous != text:
        previous = text
        for token in (marker, DATA_OPEN, DATA_CLOSE):
            text = text.replace(token, "")
    return text


def fence(text: str, marker: str, label: str) -> str:
    """*text* as untrusted data between two delimiter lines."""
    _check_marker(marker)
    if not _LABEL_RE.fullmatch(label):
        raise ValueError(f"not a fence label: {label!r}")
    body = clean_untrusted(text, marker).strip("\n") or "(none)"
    return f"{DATA_OPEN} {marker} {label}>>>\n{body}\n{DATA_CLOSE} {marker}>>>"


def _check_marker(marker: str) -> None:
    if not _MARKER_RE.fullmatch(marker):
        raise ValueError("the fence marker must be 16 to 64 lowercase hex characters")


# ── Facts outside the fences ──────────────────────────────────────────────────


def _name(value: str | None) -> str:
    return value if value and is_valid_object_name(value) else NOT_SHOWN


def _token(value: str | None, shape: re.Pattern[str], missing: str = NOT_SHOWN) -> str:
    if not value:
        return missing
    return value if shape.fullmatch(value) else NOT_SHOWN


def _pod_line(evidence: Evidence) -> str:
    pod = evidence.pod
    if pod is None:
        return "no pod matched the alert; its state is not known."
    parts = [
        _name(pod.name),
        f"status {_token(pod.status or pod.phase, _REASON_RE)}",
        f"phase {_token(pod.phase, _REASON_RE)}",
        f"ready {'yes' if pod.ready else 'no'}",
        f"{pod.restart_count} restart(s)",
    ]
    if pod.last_termination_reason or pod.last_exit_code is not None:
        code = "not known" if pod.last_exit_code is None else str(pod.last_exit_code)
        reason = _token(pod.last_termination_reason, _REASON_RE, "not known")
        parts.append(f"last termination {reason} (exit code {code})")
    parts.append(f"container {_name(pod.container) if pod.container else 'not known'}")
    parts.append(f"image {_token(pod.image, _IMAGE_RE)}")
    return ", ".join(parts) + "."


def _deployment_line(evidence: Evidence) -> str:
    deployment = evidence.deployment
    if deployment is None:
        return "not known (it could not be read, or the target is not a Deployment)."
    containers = "; ".join(
        f"container {_name(spec.name)} (image {_token(spec.image, _IMAGE_RE)}, "
        f"memory limit {_token(spec.memory_limit, _QUANTITY_RE, 'none')}, "
        f"CPU limit {_token(spec.cpu_limit, _QUANTITY_RE, 'none')})"
        for spec in deployment.containers
    )
    return (
        f"revision {deployment.revision}, {deployment.ready_replicas} of "
        f"{deployment.replicas} replica(s) ready; {containers or 'no containers listed'}."
    )


def _revisions_line(evidence: Evidence) -> str:
    deployment = evidence.deployment
    if deployment is None or not deployment.revisions:
        return "not known."
    entries = []
    for revision in deployment.revisions:
        current = " (current)" if revision.revision == deployment.revision else ""
        images = ", ".join(_token(image, _IMAGE_RE) for image in revision.images) or "not known"
        entries.append(
            f"{revision.revision}{current}: image {images}, "
            f"{revision.ready_replicas} of {revision.replicas} ready"
        )
    return "; ".join(entries) + "."


def _finite(value: float | None) -> float | None:
    return value if value is not None and math.isfinite(value) else None


def _metrics_line(evidence: Evidence) -> str:
    metrics = evidence.metrics
    if metrics is None:
        return "none."
    parts: list[str] = []
    cpu = _finite(metrics.cpu_usage_millicores)
    if cpu is not None:
        parts.append(f"CPU {cpu:.0f}m")
    usage, limit = _finite(metrics.memory_usage_bytes), _finite(metrics.memory_limit_bytes)
    if usage is not None:
        of_limit = f" of {limit / _MIB:.0f}Mi limit" if limit else ""
        parts.append(f"memory {usage / _MIB:.0f}Mi{of_limit}")
    rate = _finite(metrics.restart_rate_per_minute)
    if rate is not None:
        parts.append(f"{rate:.1f} restart(s) per minute")
    return "; ".join(parts) + "." if parts else "none."


# ── Untrusted text ────────────────────────────────────────────────────────────


def _hint_text(hint: Diagnosis, signals: Sequence[str]) -> str:
    lines = [f"category: {hint.category}", f"confidence: {hint.confidence:.2f}"]
    for fix in hint.proposed_actions:
        params = ", ".join(f"{key} {value}" for key, value in fix.parameters.items())
        lines.append(f"proposed: {fix.type}" + (f" ({params})" if params else ""))
    if not hint.proposed_actions:
        lines.append("proposed: nothing")
    if hint.escalate:
        lines.append(f"asks for a human: {hint.escalation_reason}")
    lines.extend(f"signal: {signal}" for signal in signals)
    return "\n".join(lines)


def _event_text(events: Sequence[EventEvidence]) -> str:
    return "\n".join(
        f"[{event.type}] {event.reason} x{event.count}: {event.message}" for event in events
    )


def _fill(template: str, values: Mapping[str, str]) -> str:
    """Replace every ``{{name}}`` in one pass; inserted text is never re-read."""
    return _PLACEHOLDER_RE.sub(lambda match: values[match.group(1)], template)


def render_prompt(context: IncidentContext, hint: Diagnosis, marker: str) -> RenderedPrompt:
    """The system and user messages for one incident.

    *hint* is the diagnosis of the pattern rules; *marker* comes from
    ``new_marker`` (tests pass a fixed one).
    """
    _check_marker(marker)
    template = load_template(PROMPT_VERSION)
    evidence = context.evidence

    log_lines = evidence.logs.splitlines()[-MAX_LOG_LINES:]
    events = list(evidence.events[-MAX_EVENTS:])
    warnings = list(evidence.warnings)
    signals = list(hint.evidence_refs)
    waiting = (evidence.pod.waiting_message or "") if evidence.pod else ""

    facts = {
        "deployment": _name(context.deployment_name),
        "namespace": _name(context.namespace),
        "pod": _pod_line(evidence),
        "deployment_state": _deployment_line(evidence),
        "revisions": _revisions_line(evidence),
        "metrics": _metrics_line(evidence),
        "log_source": _LOG_SOURCES.get(evidence.log_source, NOT_SHOWN),
    }

    while True:
        user = redact_secrets(
            _fill(
                template.user,
                {
                    **facts,
                    "hint": fence(_hint_text(hint, signals), marker, "rule-hint"),
                    "warnings": fence("\n".join(f"- {w}" for w in warnings), marker, "warnings"),
                    "messages": fence(waiting, marker, "container-messages"),
                    "events": fence(_event_text(events), marker, "events"),
                    "log": fence("\n".join(log_lines), marker, "log"),
                },
            )
        )
        if len(user) <= MAX_USER_CHARS:
            break
        # Shorten the least important part that is left, oldest first.
        if log_lines:
            del log_lines[0]
        elif events:
            del events[0]
        elif warnings:
            del warnings[0]
        elif signals:
            del signals[0]
        elif waiting:
            waiting = ""
        else:  # pragma: no cover - the facts alone are far below the limit
            break

    system = redact_secrets(_fill(template.system, {"marker": marker}))
    return RenderedPrompt(system=system, user=user, version=template.version)
