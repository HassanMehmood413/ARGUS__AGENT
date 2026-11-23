"""Tests for operational hardening (task T19).

Covers:
- Schema version: a fresh database is stamped; a file from another schema
  version is refused with a message that says what to do; `reset_db` removes
  the file and its companions.
- Restart recovery: incidents left pending or investigating by a previous
  process are closed as failed with an explanation; incidents waiting for
  approval are untouched and can still be decided.
- Concurrent-run limit: an incident waits as `pending` while no slot is free,
  and never more than MAX_CONCURRENT_RUNS runs execute at once.
- CORS: only the configured origins are allowed; a wildcard is refused.

All database work happens in the per-test temporary directory.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import Engine
from sqlmodel import Session, create_engine, select

import app.db.session as db_session_module
from app.actions.intents import claim_intent, complete_intent
from app.actions.records import ActionRecord, now_iso
from app.api import agent as agent_module
from app.api.agent import recover_interrupted_incidents, run_agent
from app.config import Settings
from app.db.models import Incident, IncidentEvent, IncidentStatus
from app.db.session import (
    SCHEMA_VERSION,
    SchemaVersionError,
    create_schema,
    database_file,
    reset_db,
)
from app.main import create_app


def _engine_for(path: Path) -> Engine:
    return create_engine(
        f"sqlite:///{path.as_posix()}", connect_args={"check_same_thread": False}
    )


def _user_version(engine: Engine) -> int:
    with engine.connect() as connection:
        return int(connection.exec_driver_sql("PRAGMA user_version").scalar_one())


def _add(session: Session, **fields: object) -> str:
    inc = Incident(pod_name="frozen-specter", namespace="default", **fields)  # type: ignore[arg-type]
    session.add(inc)
    session.commit()
    return inc.id


def _record(status: str, message: str) -> ActionRecord:
    now = now_iso()
    return ActionRecord(
        name="set_memory_limit",
        params={},
        status=status,  # type: ignore[arg-type]
        message=message,
        started_at=now,
        finished_at=now,
    )


def _get(engine: Engine, incident_id: str) -> Incident:
    with Session(engine) as session:
        inc = session.get(Incident, incident_id)
        assert inc is not None
        return inc


# ── Schema version ────────────────────────────────────────────────────────────


class TestSchemaVersion:
    def test_fresh_database_is_created_and_stamped(self, tmp_path: Path) -> None:
        engine = _engine_for(tmp_path / "fresh.db")
        try:
            create_schema(engine)
            assert _user_version(engine) == SCHEMA_VERSION
            with Session(engine) as session:
                assert session.exec(select(Incident)).all() == []
        finally:
            engine.dispose()

    def test_current_database_can_be_opened_again_and_keeps_its_data(
        self, tmp_path: Path
    ) -> None:
        engine = _engine_for(tmp_path / "again.db")
        try:
            create_schema(engine)
            with Session(engine) as session:
                incident_id = _add(session)
            create_schema(engine)
            assert _get(engine, incident_id).pod_name == "frozen-specter"
        finally:
            engine.dispose()

    @pytest.mark.parametrize("old_version", [0, 1, SCHEMA_VERSION + 1])
    def test_database_from_another_version_is_refused(
        self, tmp_path: Path, old_version: int
    ) -> None:
        engine = _engine_for(tmp_path / "old.db")
        try:
            create_schema(engine)
            with engine.begin() as connection:
                connection.exec_driver_sql(f"PRAGMA user_version = {old_version}")

            with pytest.raises(SchemaVersionError) as exc_info:
                create_schema(engine)

            message = str(exc_info.value)
            assert f"schema version {old_version}" in message
            assert "make db-reset" in message
        finally:
            engine.dispose()

    def test_file_with_only_checkpoint_tables_counts_as_fresh(self, tmp_path: Path) -> None:
        """The checkpointer may create the file first; that must not block startup."""
        engine = _engine_for(tmp_path / "checkpoints-first.db")
        try:
            with engine.begin() as connection:
                connection.exec_driver_sql("CREATE TABLE checkpoints (thread_id TEXT)")
            create_schema(engine)
            assert _user_version(engine) == SCHEMA_VERSION
        finally:
            engine.dispose()

    def test_app_refuses_to_start_on_an_old_database(
        self, db_engine: Engine, tmp_settings: Settings
    ) -> None:
        with db_engine.begin() as connection:
            connection.exec_driver_sql("PRAGMA user_version = 1")

        with (
            pytest.raises(SchemaVersionError, match="make db-reset"),
            TestClient(create_app(tmp_settings)),
        ):
            pass


class TestResetDb:
    def test_deletes_the_database_and_its_companion_files(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        db = tmp_path / "argus.db"
        for name in ("argus.db", "argus.db-wal", "argus.db-shm"):
            (tmp_path / name).write_bytes(b"x")
        (tmp_path / "keep.txt").write_text("keep", encoding="utf-8")
        monkeypatch.setattr(db_session_module, "engine", db_session_module.engine)

        deleted = reset_db(Settings(database_url=f"sqlite:///{db.as_posix()}"))

        assert sorted(path.name for path in deleted) == [
            "argus.db",
            "argus.db-shm",
            "argus.db-wal",
        ]
        assert [path.name for path in tmp_path.iterdir()] == ["keep.txt"]

    def test_nothing_to_delete_is_not_an_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(db_session_module, "engine", db_session_module.engine)
        missing = tmp_path / "missing.db"
        assert reset_db(Settings(database_url=f"sqlite:///{missing.as_posix()}")) == []

    @pytest.mark.parametrize(
        ("url", "expected"),
        [
            ("sqlite:///argus.db", Path("argus.db")),
            ("sqlite:///C:/data/argus.db", Path("C:/data/argus.db")),
            ("sqlite:///:memory:", None),
            ("sqlite://", None),
            ("postgresql://db/argus", None),
        ],
    )
    def test_database_file(self, url: str, expected: Path | None) -> None:
        assert database_file(url) == expected


# ── Restart recovery ──────────────────────────────────────────────────────────


class TestRestartRecovery:
    def test_interrupted_incidents_are_closed_with_an_explanation(
        self, db_engine: Engine, db_session: Session
    ) -> None:
        pending = _add(db_session, status=IncidentStatus.pending)
        investigating = _add(db_session, status=IncidentStatus.investigating)

        recovered = recover_interrupted_incidents()

        assert sorted(recovered) == sorted([pending, investigating])
        for incident_id in (pending, investigating):
            inc = _get(db_engine, incident_id)
            assert inc.status is IncidentStatus.failed
            assert inc.report is not None
            assert "Argus was restarted" in inc.report
            assert "No fix was applied by that run." in inc.report

    def test_recovery_is_recorded_in_the_timeline(
        self, db_engine: Engine, db_session: Session
    ) -> None:
        incident_id = _add(db_session, status=IncidentStatus.investigating)
        recover_interrupted_incidents()

        with Session(db_engine) as session:
            events = session.exec(
                select(IncidentEvent).where(IncidentEvent.incident_id == incident_id)
            ).all()
        assert [event.type for event in events] == ["error"]
        assert "restarted" in json.loads(events[0].payload)["message"]

    def test_interrupted_after_approval_before_any_claim_changed_nothing(
        self, db_engine: Engine, db_session: Session
    ) -> None:
        """An action is claimed before it is written: no claim, no write."""
        incident_id = _add(
            db_session, status=IncidentStatus.investigating, decision="approved"
        )
        recover_interrupted_incidents()

        report = _get(db_engine, incident_id).report
        assert report is not None
        assert "A fix had been approved, but no change had been made yet." in report
        assert "may or may not" not in report

    @pytest.mark.parametrize("status", [IncidentStatus.fixing, IncidentStatus.verifying])
    def test_an_incident_in_the_middle_of_a_fix_is_closed(
        self, db_engine: Engine, db_session: Session, status: IncidentStatus
    ) -> None:
        incident_id = _add(db_session, status=status, decision="approved")
        target = {"deployment_name": "memory-zombie", "namespace": "crypt"}
        applied = claim_intent(incident_id, "set_memory_limit", target)
        complete_intent(applied.intent_id, _record("applied", "Raised the memory limit."))

        assert recover_interrupted_incidents() == [incident_id]

        inc = _get(db_engine, incident_id)
        assert inc.status is IncidentStatus.failed
        assert inc.report is not None
        assert "Applied before the restart: Raised the memory limit." in inc.report
        unfinished = "The verification of the fix did not finish."
        assert (unfinished in inc.report) == (status is IncidentStatus.verifying)

    def test_the_note_names_what_the_fix_had_done(
        self, db_engine: Engine, db_session: Session
    ) -> None:
        """Built from the intents: applied, unknown, and not made."""
        incident_id = _add(
            db_session, status=IncidentStatus.investigating, decision="approved"
        )
        target = {"deployment_name": "memory-zombie", "namespace": "crypt"}
        applied = claim_intent(incident_id, "set_memory_limit", target)
        complete_intent(applied.intent_id, _record("applied", "Raised the memory limit."))
        claim_intent(incident_id, "restart_deployment", target)  # stopped mid-write
        refused = claim_intent(incident_id, "scale_deployment", target)
        complete_intent(refused.intent_id, _record("refused", "Too many replicas."))

        recover_interrupted_incidents()

        report = _get(db_engine, incident_id).report
        assert report is not None
        assert "Applied before the restart: Raised the memory limit." in report
        assert (
            "restart_deployment may or may not have been applied: check memory-zombie in "
            "crypt before acting again."
        ) in report
        assert "Not applied: Too many replicas." in report
        assert "No fix was applied" not in report

    def test_existing_report_is_kept(self, db_engine: Engine, db_session: Session) -> None:
        incident_id = _add(
            db_session, status=IncidentStatus.investigating, report="# Earlier report"
        )
        recover_interrupted_incidents()
        assert _get(db_engine, incident_id).report == "# Earlier report"

    def test_other_incidents_are_left_alone(
        self, db_engine: Engine, db_session: Session
    ) -> None:
        untouched = {
            status: _add(db_session, status=status)
            for status in (
                IncidentStatus.awaiting_approval,
                IncidentStatus.resolved,
                IncidentStatus.rejected,
                IncidentStatus.failed,
            )
        }

        assert recover_interrupted_incidents() == []
        for status, incident_id in untouched.items():
            assert _get(db_engine, incident_id).status is status

    def test_startup_runs_recovery(
        self, db_engine: Engine, db_session: Session, tmp_settings: Settings
    ) -> None:
        stuck = _add(db_session, status=IncidentStatus.investigating)

        with TestClient(create_app(tmp_settings)) as client:
            body = client.get(f"/api/v1/incidents/{stuck}").json()

        assert body["status"] == "failed"
        assert "Argus was restarted" in body["report"]

    def test_incident_waiting_for_approval_survives_a_restart_and_can_be_decided(
        self, db_engine: Engine, tmp_settings: Settings
    ) -> None:
        """The whole point of checkpointing: a restart must not lose an approval."""
        with TestClient(create_app(tmp_settings)) as first_process:
            created = first_process.post("/api/v1/incidents", json={"scenario": "oom"}).json()
            assert (
                first_process.get(f"/api/v1/incidents/{created['id']}").json()["status"]
                == "awaiting_approval"
            )

        with TestClient(create_app(tmp_settings)) as second_process:
            url = f"/api/v1/incidents/{created['id']}"
            assert second_process.get(url).json()["status"] == "awaiting_approval"

            decided = second_process.post(
                f"{url}/decision", json={"approved": True, "approver": "Ada"}
            )
            assert decided.status_code == 200
            done = second_process.get(url).json()

        assert done["status"] == "resolved"
        assert "would set_memory_limit memory-zombie in default" in done["report"]


# ── Concurrent-run limit ──────────────────────────────────────────────────────


class TestConcurrentRunLimit:
    @pytest.mark.anyio
    async def test_incident_stays_pending_until_a_slot_is_free(
        self, db_engine: Engine, db_session: Session, tmp_settings: Settings
    ) -> None:
        incident_id = _add(db_session)
        slots = asyncio.Semaphore(1)
        await slots.acquire()  # every slot is taken

        task = asyncio.create_task(
            run_agent(incident_id, "frozen-specter", "default", tmp_settings, slots)
        )
        await asyncio.sleep(0.2)
        assert not task.done()
        assert _get(db_engine, incident_id).status is IncidentStatus.pending

        slots.release()
        await task
        assert _get(db_engine, incident_id).status is IncidentStatus.resolved

    @pytest.mark.anyio
    async def test_never_more_runs_at_once_than_slots(
        self,
        db_engine: Engine,
        db_session: Session,
        tmp_settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        running = 0
        peak = 0

        async def _slow_stream(*args: object, **kwargs: object) -> None:
            nonlocal running, peak
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.05)
            running -= 1

        monkeypatch.setattr(agent_module, "_stream_run", _slow_stream)
        ids = [_add(db_session) for _ in range(6)]
        slots = asyncio.Semaphore(2)

        await asyncio.gather(
            *(run_agent(i, "frozen-specter", "default", tmp_settings, slots) for i in ids)
        )

        assert peak == 2

    @pytest.mark.anyio
    async def test_slot_is_released_when_a_run_fails(
        self, db_engine: Engine, db_session: Session, tmp_settings: Settings
    ) -> None:
        slots = asyncio.Semaphore(1)
        live = tmp_settings.model_copy(update={"dry_run": False})

        await run_agent(_add(db_session), "frozen-specter", "default", live, slots)  # fails
        second = _add(db_session)
        await asyncio.wait_for(
            run_agent(second, "frozen-specter", "default", tmp_settings, slots), timeout=10
        )

        assert _get(db_engine, second).status is IncidentStatus.resolved

    def test_app_creates_the_limiter_from_settings(
        self, db_engine: Engine, tmp_settings: Settings
    ) -> None:
        settings = tmp_settings.model_copy(update={"max_concurrent_runs": 3})
        app = create_app(settings)
        with TestClient(app):
            slots = app.state.run_slots
            assert isinstance(slots, asyncio.Semaphore)
            assert slots._value == 3

    @pytest.mark.parametrize("value", [0, -1, 65])
    def test_limit_must_be_in_range(self, value: int) -> None:
        with pytest.raises(ValidationError):
            Settings(max_concurrent_runs=value)


# ── CORS ──────────────────────────────────────────────────────────────────────


class TestCors:
    def test_default_origins_are_the_vite_dev_server(self) -> None:
        assert Settings().cors_origins == ["http://localhost:5173", "http://127.0.0.1:5173"]

    def test_origins_from_env_as_csv(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CORS_ORIGINS", "https://argus.example.com/, http://localhost:5173")
        assert Settings().cors_origins == ["https://argus.example.com", "http://localhost:5173"]

    def test_wildcard_is_refused(self) -> None:
        """This API can approve changes to a cluster; origins must be named."""
        with pytest.raises(ValidationError, match="wildcard"):
            Settings(cors_origins=["*"])

    def test_origin_without_scheme_is_refused(self) -> None:
        with pytest.raises(ValidationError, match="http:// or https://"):
            Settings(cors_origins=["argus.example.com"])

    def test_configured_origin_is_allowed_and_others_are_not(
        self, db_engine: Engine, tmp_settings: Settings
    ) -> None:
        settings = tmp_settings.model_copy(update={"cors_origins": ["https://argus.example.com"]})
        with TestClient(create_app(settings)) as client:
            allowed = client.get(
                "/api/v1/health", headers={"Origin": "https://argus.example.com"}
            )
            other = client.get("/api/v1/health", headers={"Origin": "https://evil.example.com"})

        assert allowed.headers["access-control-allow-origin"] == "https://argus.example.com"
        assert "access-control-allow-origin" not in other.headers
