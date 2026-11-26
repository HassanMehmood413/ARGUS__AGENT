"""Application settings loaded from environment variables.

All settings have safe defaults so the app runs with no environment
configuration (DRY_RUN=true, FakeLLM, SQLite in the working directory).
"""

from __future__ import annotations

import json
import re
from typing import Annotated, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

VALID_RISK_LEVELS: frozenset[str] = frozenset({"low", "medium", "high"})
"""Risk levels an action may carry."""

AUTO_APPROVABLE_RISK_LEVELS: frozenset[str] = frozenset({"low"})
"""Risk levels that configuration is allowed to auto-approve.

Steering safety rule: any action with risk "medium" or "high" must require
human approval.  This set is deliberately not configurable.
"""

VALID_LLM_PROVIDERS: frozenset[str] = frozenset({"fake", "openai"})
"""LLM backends that `get_llm_provider` knows how to build."""

VALID_KUBERNETES_MODES: frozenset[str] = frozenset({"fake", "real"})
"""Where cluster data comes from: built-in demo data, or a real cluster."""

# Bounds on what one fix may change.  The pattern rules use the same defaults
# when they are called without settings.
DEFAULT_MAX_MEMORY_LIMIT = "1Gi"
DEFAULT_MIN_REPLICAS = 1
DEFAULT_MAX_REPLICAS = 5

# The forms app.integrations.kubernetes.parse_memory_quantity reads (that
# module imports this one, so the pattern is repeated here; a test keeps the
# two in step).
_MEMORY_QUANTITY_RE = re.compile(r"(?P<number>\d+(?:\.\d+)?)(?P<unit>|k|M|G|T|Ki|Mi|Gi|Ti)")

# A Kubernetes namespace name: a DNS label (RFC 1123), at most 63 characters.
NAMESPACE_NAME = re.compile(r"[a-z0-9](?:[-a-z0-9]{0,61}[a-z0-9])?")


class Settings(BaseSettings):
    """Central configuration for Argus Agent.

    Every value can be overridden via environment variable (case-insensitive)
    or a `.env` file in the working directory.

    List settings accept a comma-separated string (``WATCHED_NAMESPACES=default,prod``)
    or a JSON array (``WATCHED_NAMESPACES=["default","prod"]``).
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        # Allow extras so future env vars don't break startup
        extra="ignore",
    )

    # ── Safety ────────────────────────────────────────────────────────────────

    dry_run: bool = True
    """When True no Kubernetes write API is ever called."""

    # NoDecode: pydantic-settings would otherwise JSON-decode list fields before
    # our validator runs, which rejects plain comma-separated values.
    watched_namespaces: Annotated[list[str], NoDecode] = ["default"]
    """Argus only reads and acts on pods in these namespaces."""

    # ── LLM ───────────────────────────────────────────────────────────────────

    llm_provider: str = "fake"
    """Which LLM backend to use: 'fake' or 'openai'."""

    openai_api_key: SecretStr = SecretStr("")
    """Selected provider's API key. Required only when llm_provider='openai'.

    Stored as SecretStr so it is masked in repr(), logs and serialised output.
    """

    openai_model: str = "gpt-4o-mini"
    """Model name, used only when llm_provider='openai'.

    With OpenRouter the name carries the vendor, for example 'openai/gpt-4o-mini'.
    """

    openai_base_url: str = ""
    """Base URL of the OpenAI-compatible API the key is sent to.

    Empty (the default) means OpenAI's own API.  For OpenRouter:
    'https://openrouter.ai/api/v1'.  The key is sent to this endpoint and to no
    other, and only over https. Anthropic, Gemini and xAI use their documented
    compatibility endpoints through this same transport.
    """

    anthropic_workspace_id: str = Field(default="", max_length=128)
    """Optional Claude workspace ID for an unscoped personal or service key.

    Sent only to api.anthropic.com as the anthropic-workspace-id header.
    Workspace-scoped keys can leave it empty.
    """

    llm_timeout_seconds: int = Field(default=30, ge=1, le=120)
    """Longest a single LLM call may take."""

    llm_max_output_tokens: int = Field(default=1200, ge=100, le=4000)
    """Most tokens the LLM may write in one answer: enough for a structured
    diagnosis, small enough to bound the cost of a call."""

    max_llm_calls_per_incident: int = Field(default=2, ge=1, le=5)
    """Most LLM calls for one incident, retries included.  Argus retries a
    failed call at most once, so 2 means one call and one retry."""

    llm_daily_token_budget: int = Field(default=0, ge=0)
    """Most tokens (sent and received) the LLM may use per day, counted from
    midnight UTC.  0 means no limit.  Once reached, the built-in rules diagnose
    until midnight, and any fix they propose waits for a person: the bill
    stays bounded and the agent keeps working (a public demo needs this)."""

    # ── Agent routing ─────────────────────────────────────────────────────────

    confidence_threshold: float = 0.8
    """Minimum LLM confidence score to allow auto-approval."""

    auto_approve_risk_levels: Annotated[list[str], NoDecode] = ["low"]
    """Risk levels that may be auto-approved when confidence is sufficient.

    Only ``["low"]`` (the default) or ``[]`` (every fix needs approval) are
    accepted.  Settings fail to load if "medium" or "high" is present, so the
    human-approval safety rule can never be switched off by configuration.
    """

    # ── Fix bounds ────────────────────────────────────────────────────────────
    # Applied to every proposed fix, whoever proposed it (app.agents.guardrails).

    max_memory_limit: str = DEFAULT_MAX_MEMORY_LIMIT
    """Highest memory limit a fix may set, as a Kubernetes quantity.

    One fix also never more than doubles the current limit, so a container
    with a memory leak cannot take ever more memory, one fix at a time.
    """

    min_replicas: int = Field(default=DEFAULT_MIN_REPLICAS, ge=1)
    """Fewest replicas a scaling fix may leave."""

    max_replicas: int = Field(default=DEFAULT_MAX_REPLICAS, ge=1, le=50)
    """Most replicas a scaling fix may set.  One fix also at most doubles them."""

    # ── Verification ──────────────────────────────────────────────────────────
    # After an applied fix Argus watches the app (app.agents.nodes.verify).

    verify_timeout_seconds: int = Field(default=120, ge=30, le=600)
    """How long Argus watches the app after a fix before it hands the incident
    to a human."""

    verify_stable_seconds: int = Field(default=20, ge=0, le=120)
    """How long the app must stay healthy, without a restart, to count as
    recovered.  Below VERIFY_TIMEOUT_SECONDS."""

    # ── Cooldown ──────────────────────────────────────────────────────────────

    fix_cooldown_minutes: int = Field(default=30, ge=0, le=1440)
    """For this long after a fix was applied to a Deployment, a new fix of the
    same Deployment is never applied automatically: a human decides.  0 turns
    the cooldown off."""

    # ── Integrations ──────────────────────────────────────────────────────────

    kubernetes_mode: str = "fake"
    """Where cluster data comes from: 'fake' or 'real'.

    'fake' (the default) uses built-in data for the five demo apps and their
    metrics, so tests and the offline demo need no cluster.  'real' reads the
    cluster and Prometheus.  Either way nothing is written while DRY_RUN is true.
    """

    kubernetes_context: str = ""
    """kubeconfig context to use when kubernetes_mode='real'.

    Empty means the kubeconfig's current context.  Set it (for the local
    cluster: 'kind-argus') so Argus can never read a cluster you did not mean.
    Ignored when Argus runs inside a cluster.
    """

    kubernetes_timeout_seconds: int = Field(default=10, ge=1, le=120)
    """Longest a single Kubernetes API call may take."""

    prometheus_url: str = "http://localhost:9090"
    """Base URL of the Prometheus / kube-prometheus-stack instance."""

    prometheus_timeout_seconds: int = Field(default=10, ge=1, le=120)
    """Longest a single Prometheus query may take."""

    webhook_token: SecretStr = SecretStr("")
    """Shared secret for the Alertmanager webhook.

    When set, the webhook only accepts requests that carry it as a bearer
    token.  Empty (the default) means the webhook accepts any caller, which is
    acceptable only on a developer machine.  Required when DEMO_MODE is true.
    """

    # ── Access ────────────────────────────────────────────────────────────────

    dashboard_auth_required: bool = False
    """Require Clerk sign-in to read or change the installed dashboard."""
    clerk_publishable_key: str = ""
    clerk_organization_id: str = ""

    access_code: SecretStr = SecretStr("")
    """Shared secret that approving a fix or starting an investigation by hand
    requires, when fixes are live (DRY_RUN=false) or the app is a public demo
    (DEMO_MODE=true).  At least 12 characters then; the app does not start
    without it.  Sent by the dashboard in the header X-Access-Code."""

    demo_mode: bool = False
    """True for the public demo.  Requires ACCESS_CODE and WEBHOOK_TOKEN."""

    # ── Notifications ─────────────────────────────────────────────────────────
    # A message in plain words goes out whenever a run stops or pauses
    # (app.integrations.notify, app.integrations.messages).  The URLs and the
    # bot token are secrets: anyone who has one can post to the channel.

    notify_slack_webhook_url: SecretStr = SecretStr("")
    """A Slack incoming webhook (https://hooks.slack.com/...).  Empty: no
    Slack messages."""

    notify_webhook_url: SecretStr = SecretStr("")
    """Any endpoint that takes a JSON POST: https://, or http:// to this
    machine only.  Empty: none."""

    public_base_url: str = "http://localhost:5173"
    """Where people open the dashboard; a notification links to
    PUBLIC_BASE_URL/incidents/<id>. Empty: omit case file links."""

    alertmanager_base_url: str = ""
    """Where Alertmanager reaches Argus, for the configuration the Summoning
    Circle offers to copy.  Empty: PUBLIC_BASE_URL.  Inside a cluster it is the
    Service address, for example http://argus.argus.svc.cluster.local:8000."""

    telegram_bot_token: SecretStr = SecretStr("")
    """The token @BotFather gives a bot.  Empty: no Telegram.  A secret: it is
    part of every Bot API address."""

    telegram_chat_id: str = ""
    """The chat Argus writes to: a whole number, positive for a person's
    private chat with the bot, negative for a group.  Required with the token;
    ``make telegram-check`` lists the chats that wrote to the bot."""

    telegram_approver_ids: Annotated[list[int], NoDecode] = []
    """Telegram user ids that may press Approve or Reject.  Empty: only the
    owner of the private chat TELEGRAM_CHAT_ID."""

    # ── Persistence ───────────────────────────────────────────────────────────

    database_url: str = "sqlite:///argus.db"
    """SQLModel / SQLite connection string."""

    hosted_sync_url: str = ""
    hosted_sync_token: SecretStr = SecretStr("")

    # ── Runtime ───────────────────────────────────────────────────────────────

    max_concurrent_runs: int = Field(default=4, ge=1, le=64)
    """How many agent runs may execute at once.  Further incidents stay pending
    until a slot is free, so an alert storm cannot start hundreds of runs."""

    watch_interval_seconds: int = Field(default=15, ge=0, le=300)
    """How often Argus looks at the pods of the watched namespaces by itself
    (``app.watcher``), with KUBERNETES_MODE=real: no Prometheus, alert rules or
    Alertmanager are needed. 0 turns it off, so only Alertmanager's alerts start
    investigations."""

    cors_origins: Annotated[list[str], NoDecode] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]
    """Browser origins allowed to call the API.  A wildcard is not accepted:
    this API can approve changes to a cluster."""

    static_dir: str = ""
    """Folder of the built dashboard (the output of ``npm run build``).  Empty:
    the backend serves only the API, and in development Vite serves the pages.
    The container image sets it, so one port serves the pages and the API."""

    # ── Validators ────────────────────────────────────────────────────────────

    @field_validator(
        "watched_namespaces",
        "auto_approve_risk_levels",
        "cors_origins",
        "telegram_approver_ids",
        mode="before",
    )
    @classmethod
    def _parse_list(cls, v: object) -> object:
        """Accept a comma-separated string or a JSON array from env vars."""
        if isinstance(v, str):
            text = v.strip()
            if text.startswith("["):
                return json.loads(text)
            return [item.strip() for item in text.split(",") if item.strip()]
        return v

    @field_validator("watched_namespaces")
    @classmethod
    def _namespaces_valid(cls, v: list[str]) -> list[str]:
        """Each one a Kubernetes namespace name (lowercase letters, digits and
        dashes, at most 63): the names go into the alert rules and the
        Alertmanager configuration that Argus offers to copy."""
        names = [name.strip() for name in v]
        wrong = [name for name in names if not NAMESPACE_NAME.fullmatch(name)]
        if wrong:
            raise ValueError(
                f"watched_namespaces must hold Kubernetes namespace names (lowercase "
                f"letters, digits and '-', at most 63 characters); not valid: {wrong}"
            )
        return list(dict.fromkeys(names))

    @field_validator("auto_approve_risk_levels")
    @classmethod
    def _risk_levels_valid(cls, v: list[str]) -> list[str]:
        levels = [level.strip().lower() for level in v]
        unknown = sorted(set(levels) - VALID_RISK_LEVELS)
        if unknown:
            raise ValueError(
                f"auto_approve_risk_levels contains unknown risk levels {unknown}; "
                f"known risk levels: {sorted(VALID_RISK_LEVELS)}"
            )
        forbidden = sorted(set(levels) - AUTO_APPROVABLE_RISK_LEVELS)
        if forbidden:
            raise ValueError(
                f"auto_approve_risk_levels must not contain {forbidden}: actions with "
                "medium or high risk always require human approval. "
                f"Allowed values: {sorted(AUTO_APPROVABLE_RISK_LEVELS)} or an empty list."
            )
        # Drop duplicates while keeping order.
        return list(dict.fromkeys(levels))

    @field_validator("cors_origins")
    @classmethod
    def _cors_origins_explicit(cls, v: list[str]) -> list[str]:
        origins = [origin.strip().rstrip("/") for origin in v]
        if "*" in origins:
            raise ValueError(
                "cors_origins must list each allowed origin; the wildcard '*' is not accepted"
            )
        for origin in origins:
            if not origin.startswith(("http://", "https://")):
                raise ValueError(
                    f"cors_origins entry '{origin}' must start with http:// or https://"
                )
        return origins

    @field_validator("confidence_threshold")
    @classmethod
    def _confidence_range(cls, v: float) -> float:
        if not 0.0 <= v <= 1.0:
            raise ValueError("confidence_threshold must be between 0.0 and 1.0")
        return v

    @field_validator("llm_provider")
    @classmethod
    def _llm_provider_valid(cls, v: str) -> str:
        provider = v.strip().lower()
        if provider not in VALID_LLM_PROVIDERS:
            raise ValueError(
                f"llm_provider must be one of {sorted(VALID_LLM_PROVIDERS)}, got '{v}'"
            )
        return provider

    @field_validator("openai_base_url")
    @classmethod
    def _openai_base_url_valid(cls, v: str) -> str:
        url = v.strip().rstrip("/")
        if url and not url.startswith("https://"):
            raise ValueError(
                "openai_base_url must be empty (OpenAI's own API) or start with https://; "
                "an API key is never sent over an unencrypted connection"
            )
        return url

    @field_validator("anthropic_workspace_id")
    @classmethod
    def _anthropic_workspace_valid(cls, v: str) -> str:
        workspace = v.strip()
        if not workspace.isascii() or not all(c.isalnum() or c in "_-" for c in workspace):
            raise ValueError("anthropic_workspace_id must contain only letters, digits, '_' or '-'")
        return workspace

    @field_validator("notify_slack_webhook_url")
    @classmethod
    def _slack_webhook_valid(cls, v: SecretStr) -> SecretStr:
        url = v.get_secret_value().strip()
        if url and not url.startswith("https://hooks.slack.com/"):
            # The value is a secret: the message names the setting, never the value.
            raise ValueError(
                "notify_slack_webhook_url must be a Slack incoming webhook "
                "(https://hooks.slack.com/...) or empty"
            )
        return SecretStr(url)

    @field_validator("notify_webhook_url")
    @classmethod
    def _notify_webhook_valid(cls, v: SecretStr) -> SecretStr:
        url = v.get_secret_value().strip()
        if not url:
            return SecretStr("")
        parts = urlsplit(url)
        local = parts.hostname in {"localhost", "127.0.0.1", "::1"}
        if not parts.hostname or not (
            parts.scheme == "https" or (parts.scheme == "http" and local)
        ):
            raise ValueError(
                "notify_webhook_url must start with https://, or with http:// only for "
                "this machine (localhost), or be empty"
            )
        return SecretStr(url)

    @field_validator("telegram_bot_token")
    @classmethod
    def _telegram_token_valid(cls, v: SecretStr) -> SecretStr:
        token = v.get_secret_value().strip()
        if token and not _TELEGRAM_TOKEN.fullmatch(token):
            # The value is a secret: the message names the setting, never the value.
            raise ValueError(
                "telegram_bot_token must be the token @BotFather gives "
                "(digits, a colon, then letters, digits, '_' or '-'), or empty"
            )
        return SecretStr(token)

    @field_validator("telegram_chat_id")
    @classmethod
    def _telegram_chat_valid(cls, v: str) -> str:
        chat = v.strip()
        if chat and not re.fullmatch(r"-?[1-9][0-9]{0,19}", chat):
            raise ValueError(
                f"telegram_chat_id must be a whole number (negative for a group), got '{v}'"
            )
        return chat

    @field_validator("telegram_approver_ids")
    @classmethod
    def _telegram_approvers_valid(cls, v: list[int]) -> list[int]:
        wrong = [user for user in v if user <= 0]
        if wrong:
            raise ValueError(
                f"telegram_approver_ids must be Telegram user ids (positive numbers), got {wrong}"
            )
        return v

    @field_validator("public_base_url", "alertmanager_base_url")
    @classmethod
    def _base_url_valid(cls, v: str, info: ValidationInfo) -> str:
        url = v.strip().rstrip("/")
        if not url:
            return ""
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError(f"{info.field_name} must start with http:// or https://, got '{v}'")
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError(
                f"{info.field_name} must be a plain address: no user, password, query or fragment"
            )
        return url

    @field_validator("kubernetes_mode")
    @classmethod
    def _kubernetes_mode_valid(cls, v: str) -> str:
        mode = v.strip().lower()
        if mode not in VALID_KUBERNETES_MODES:
            raise ValueError(
                f"kubernetes_mode must be one of {sorted(VALID_KUBERNETES_MODES)}, got '{v}'"
            )
        return mode

    @field_validator("kubernetes_context")
    @classmethod
    def _kubernetes_context_trimmed(cls, v: str) -> str:
        return v.strip()

    @field_validator("prometheus_url")
    @classmethod
    def _prometheus_url_valid(cls, v: str) -> str:
        url = v.strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            raise ValueError("prometheus_url must start with http:// or https://")
        return url

    @field_validator("max_memory_limit")
    @classmethod
    def _max_memory_limit_valid(cls, v: str) -> str:
        quantity = v.strip()
        match = _MEMORY_QUANTITY_RE.fullmatch(quantity)
        if match is None or float(match.group("number")) <= 0:
            raise ValueError(
                f"max_memory_limit must be a Kubernetes memory quantity above zero, "
                f"such as 1Gi or 512Mi; got '{v}'"
            )
        return quantity

    @model_validator(mode="after")
    def _replica_bounds_ordered(self) -> Self:
        if self.min_replicas > self.max_replicas:
            raise ValueError(
                f"min_replicas ({self.min_replicas}) must not be above "
                f"max_replicas ({self.max_replicas})"
            )
        return self

    @model_validator(mode="after")
    def _stability_window_inside_the_timeout(self) -> Self:
        if self.verify_stable_seconds >= self.verify_timeout_seconds:
            raise ValueError(
                f"verify_stable_seconds ({self.verify_stable_seconds}) must be below "
                f"verify_timeout_seconds ({self.verify_timeout_seconds})"
            )
        return self


MIN_ACCESS_CODE_LENGTH = 12

_TELEGRAM_TOKEN = re.compile(r"[0-9]{5,16}:[A-Za-z0-9_-]{30,64}")
"""The shape of a bot token: the bot's id, a colon, and the secret part."""


def access_code_required(settings: Settings) -> bool:
    """True when changes to the cluster need the access code."""
    return not settings.dry_run or settings.demo_mode


def validate_safety_settings(settings: Settings) -> list[str]:
    """Refuse settings that would make live fixes or a public demo unsafe.

    Called once at startup, before the app serves a request.  Raises
    ValueError; the message names settings, never a value.  Returns the
    warnings to log for settings that are allowed but risky.
    """
    if not settings.dry_run and settings.kubernetes_mode != "real":
        raise ValueError(
            "DRY_RUN=false needs KUBERNETES_MODE=real: the built-in demo data cannot be "
            "changed, and a live fix on it would only pretend."
        )
    if settings.hosted_sync_url or settings.hosted_sync_token.get_secret_value():
        endpoint = urlsplit(settings.hosted_sync_url)
        local = endpoint.scheme == "http" and endpoint.hostname in {
            "localhost", "127.0.0.1", "host.docker.internal",
        }
        if (not (endpoint.scheme == "https" or local) or not endpoint.hostname
            or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment
            or endpoint.path != "/api/v1/cluster-sync"
            or len(settings.hosted_sync_token.get_secret_value()) != 43):
            raise ValueError("Set a valid HOSTED_SYNC_URL and HOSTED_SYNC_TOKEN together.")
        if settings.kubernetes_mode != "real" or not settings.webhook_token.get_secret_value():
            raise ValueError("Hosted sync needs KUBERNETES_MODE=real and WEBHOOK_TOKEN.")
    if settings.dashboard_auth_required:
        from app.integrations.clerk import ORGANIZATION_ID, clerk_issuer

        clerk_issuer(settings.clerk_publishable_key)
        if not ORGANIZATION_ID.fullmatch(settings.clerk_organization_id):
            raise ValueError("Set CLERK_ORGANIZATION_ID to this installation's Clerk organization.")
    elif access_code_required(settings):
        code = settings.access_code.get_secret_value()
        if len(code) < MIN_ACCESS_CODE_LENGTH:
            mode = "DRY_RUN=false" if not settings.dry_run else "DEMO_MODE=true"
            raise ValueError(
                f"{mode} needs ACCESS_CODE of at least {MIN_ACCESS_CODE_LENGTH} characters: "
                "without it anyone who can reach the dashboard could approve a change "
                "to the cluster."
            )
    warnings: list[str] = []
    if not settings.webhook_token.get_secret_value():
        if settings.dashboard_auth_required:
            raise ValueError(
                "DASHBOARD_AUTH_REQUIRED=true needs WEBHOOK_TOKEN to protect Alertmanager ingress."
            )
        if settings.demo_mode:
            raise ValueError(
                "DEMO_MODE=true needs WEBHOOK_TOKEN: a public demo must not accept alerts "
                "from anyone."
            )
        if not settings.dry_run:
            warnings.append(
                "DRY_RUN=false without WEBHOOK_TOKEN: anyone who can reach this port can "
                "send alerts. Acceptable only on a developer machine."
            )
    return warnings


def validate_telegram_settings(settings: Settings) -> list[str]:
    """Refuse a Telegram setup Argus could not use; return the warnings to log.

    Called once at startup.  A token without a chat would leave Argus with no
    one to write to.  The message names settings, never a value.
    """
    token = bool(settings.telegram_bot_token.get_secret_value())
    chat = settings.telegram_chat_id
    if token and not chat:
        raise ValueError(
            "TELEGRAM_BOT_TOKEN is set but TELEGRAM_CHAT_ID is not: Argus would not know "
            "where to write. Run make telegram-check to see the chats that wrote to the bot."
        )
    warnings: list[str] = []
    if chat and not token:
        warnings.append("TELEGRAM_CHAT_ID is set without TELEGRAM_BOT_TOKEN: no Telegram messages.")
    if token and chat.startswith("-") and not settings.telegram_approver_ids:
        warnings.append(
            "TELEGRAM_CHAT_ID is a group and TELEGRAM_APPROVER_IDS is empty: nobody can "
            "approve in Telegram, so messages there carry no buttons."
        )
    return warnings


def get_settings() -> Settings:
    """Return a Settings instance (reads env / .env on each call)."""
    return Settings()
