from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.core import now


class Base(DeclarativeBase):
    type_annotation_map = {datetime: TIMESTAMP(timezone=True)}


class Identified(Base):
    __abstract__ = True

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)


class User(Identified):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(String(512))


class Session(Base):
    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    csrf_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(index=True)


class Workflow(Identified):
    __tablename__ = "workflows"
    __table_args__ = (Index("ix_workflows_owner_updated", "owner_id", "updated_at"),)

    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(120))
    draft: Mapped[dict[str, object]] = mapped_column(JSONB)
    revision: Mapped[int] = mapped_column(default=1)
    updated_at: Mapped[datetime] = mapped_column(default=now)
    deleted_at: Mapped[datetime | None]


class Version(Identified):
    __tablename__ = "workflow_versions"
    __table_args__ = (UniqueConstraint("workflow_id", "number"),)

    workflow_id: Mapped[UUID] = mapped_column(ForeignKey("workflows.id"))
    number: Mapped[int]
    graph: Mapped[dict[str, object]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(default=now)


class Webhook(Identified):
    __tablename__ = "webhook_triggers"

    workflow_id: Mapped[UUID] = mapped_column(ForeignKey("workflows.id"), unique=True)
    token_hash: Mapped[str] = mapped_column(String(64))
    active: Mapped[bool] = mapped_column(default=True)


class Execution(Identified):
    __tablename__ = "executions"
    __table_args__ = (
        UniqueConstraint("webhook_id", "idempotency_key"),
        CheckConstraint("status IN ('pending','running','succeeded','failed')"),
        Index("ix_executions_workflow_created", "workflow_id", "created_at"),
    )

    workflow_id: Mapped[UUID] = mapped_column(ForeignKey("workflows.id"))
    version_id: Mapped[UUID] = mapped_column(ForeignKey("workflow_versions.id"))
    webhook_id: Mapped[UUID | None] = mapped_column(ForeignKey("webhook_triggers.id"))
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    input: Mapped[object] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    created_at: Mapped[datetime] = mapped_column(default=now)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]


class NodeExecution(Identified):
    __tablename__ = "node_executions"
    __table_args__ = (
        UniqueConstraint("execution_id", "node_id"),
        CheckConstraint(
            "status IN ('pending','queued','running','retry_scheduled','succeeded','failed','skipped')"
        ),
        Index("ix_node_executions_retry", "status", "next_attempt_at"),
        Index("ix_node_executions_lease", "status", "lease_until"),
    )

    execution_id: Mapped[UUID] = mapped_column(ForeignKey("executions.id"))
    node_id: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="pending")
    attempts: Mapped[int] = mapped_column(default=0)
    input: Mapped[object | None] = mapped_column(JSONB)
    output: Mapped[object | None] = mapped_column(JSONB)
    output_port: Mapped[str | None] = mapped_column(String(24))
    error: Mapped[str | None] = mapped_column(String(512))
    lease_until: Mapped[datetime | None]
    next_attempt_at: Mapped[datetime | None]


class Attempt(Identified):
    __tablename__ = "node_attempts"
    __table_args__ = (UniqueConstraint("node_execution_id", "number"),)

    node_execution_id: Mapped[UUID] = mapped_column(ForeignKey("node_executions.id"))
    number: Mapped[int]
    worker_id: Mapped[str] = mapped_column(String(64))
    started_at: Mapped[datetime] = mapped_column(default=now)
    finished_at: Mapped[datetime | None]
    error: Mapped[str | None] = mapped_column(String(512))


class Credential(Identified):
    __tablename__ = "credentials"

    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(20))
    encrypted: Mapped[bytes] = mapped_column(LargeBinary)


class Event(Base):
    __tablename__ = "execution_events"
    __table_args__ = (Index("ix_execution_events_cursor", "execution_id", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    execution_id: Mapped[UUID] = mapped_column(ForeignKey("executions.id"))
    kind: Mapped[str] = mapped_column(String(32))
    data: Mapped[dict[str, object]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(default=now)


class Outbox(Identified):
    __tablename__ = "outbox_events"
    __table_args__ = (
        UniqueConstraint("node_execution_id", "attempt"),
        Index("ix_outbox_dispatch", "published_at", "created_at"),
    )

    node_execution_id: Mapped[UUID] = mapped_column(ForeignKey("node_executions.id"))
    attempt: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(default=now)
    published_at: Mapped[datetime | None]
