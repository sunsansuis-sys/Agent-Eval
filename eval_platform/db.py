from __future__ import annotations
import os
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy import JSON, Boolean, Column, ForeignKey, Integer, String, Text, UniqueConstraint, create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get('EVAL_PLATFORM_DATA', ROOT / '.eval-platform')).resolve()
Base = declarative_base()

def uid(): return uuid.uuid4().hex
def now(): return datetime.now(timezone.utc).isoformat()

class User(Base):
    __tablename__ = 'users'
    id = Column(String, primary_key=True, default=uid)
    name = Column(String, unique=True, nullable=False)
    password = Column(Text, nullable=False)
    role = Column(String, default='user', nullable=False)

class UserAccess(Base):
    __tablename__ = 'user_access'
    user_id = Column(String, ForeignKey('users.id'), primary_key=True)
    enabled = Column(Integer, default=1, nullable=False)

class LabDocument(Base):
    __tablename__ = 'lab_documents'
    id = Column(String, primary_key=True, default=uid)
    owner = Column(String, ForeignKey('users.id'), nullable=False, index=True)
    kind = Column(String, nullable=False)
    body = Column(JSON, nullable=False)
    revision = Column(Integer, nullable=False, default=1)
    published = Column(Boolean, nullable=False, default=False)
    shared = Column(Boolean, nullable=False, default=False)
    updated = Column(String, nullable=False, default=now)

class ExternalResource(Base):
    """Immutable endpoint, rubric or private text set version."""
    __tablename__ = 'external_resources'
    id = Column(String, primary_key=True, default=uid)
    owner = Column(String, ForeignKey('users.id'), nullable=False)
    kind = Column(String, nullable=False)
    name = Column(String, nullable=False)
    version = Column(Integer, nullable=False)
    body = Column(JSON, nullable=False)
    created = Column(String, default=now, nullable=False)
    __table_args__ = (UniqueConstraint('owner','kind','name','version'),)


class RubricBinding(Base):
    __tablename__ = 'external_rubric_bindings'
    scope = Column(String, primary_key=True)
    task_id = Column(String, ForeignKey('task_versions.id'), primary_key=True)
    rubric_id = Column(String, ForeignKey('external_resources.id'), nullable=False)
    expected = Column(Text, nullable=False, default='')


class TaskDraft(Base):
    __tablename__ = 'task_drafts'
    id = Column(String, primary_key=True, default=uid)
    body = Column(JSON, nullable=False)
    revision = Column(Integer, default=1, nullable=False)
    published_id = Column(String)
    updated = Column(String, default=now, nullable=False)

class Session(Base):
    __tablename__ = 'sessions'
    id = Column(String, primary_key=True)
    user_id = Column(String, ForeignKey('users.id'), nullable=False)
    csrf = Column(String, nullable=False)
    expires = Column(String, nullable=False)

class Model(Base):
    __tablename__ = 'model_configs'
    id = Column(String, primary_key=True, default=uid)
    name = Column(String, nullable=False)
    config = Column(JSON, nullable=False)  # immutable; credentials are ENV references only
    created = Column(String, default=now)

class Task(Base):
    __tablename__ = 'task_versions'
    id = Column(String, primary_key=True, default=uid)
    task_key = Column(String, nullable=False, index=True)
    digest = Column(String, nullable=False)
    name = Column(String, nullable=False)
    category = Column(String)
    definition = Column(JSON, nullable=False)
    missing = Column(JSON, nullable=False, default=list)
    bundle = Column(String, nullable=False)
    created = Column(String, default=now)
    __table_args__ = (UniqueConstraint('task_key', 'digest'),)

class TaskSet(Base):
    __tablename__ = 'task_set_versions'
    id = Column(String, primary_key=True, default=uid)
    name = Column(String, nullable=False)
    task_ids = Column(JSON, nullable=False)
    status = Column(String, default='draft', nullable=False)
    created = Column(String, default=now)

HIDDEN_CATEGORY = '__sealed_procurement__'
PROBE_CATEGORY = '__agent_probe__'


class Generation(Base):
    __tablename__ = 'generated_suites'
    id = Column(String, primary_key=True)
    config = Column(JSON, nullable=False)
    development = Column(String, ForeignKey('task_set_versions.id'), nullable=False)
    holdout = Column(String, ForeignKey('task_set_versions.id'), nullable=False, unique=True)
    private_seed = Column(String, nullable=False)
    commitment = Column(String, nullable=False)
    experiment = Column(String)
    created = Column(String, default=now, nullable=False)


class Experiment(Base):
    __tablename__ = 'harness_experiments'
    id = Column(String, primary_key=True, default=uid)
    owner = Column(String, ForeignKey('users.id'), nullable=False, index=True)
    name = Column(String, nullable=False)
    plan = Column(JSON, nullable=False)
    batch_ids = Column(JSON, nullable=False)
    created = Column(String, default=now)
    request_hash = Column(String, nullable=False)
    idempotency_key = Column(String, nullable=False)
    __table_args__ = (UniqueConstraint('owner', 'idempotency_key'),)

class Batch(Base):
    __tablename__ = 'evaluation_batches'
    id = Column(String, primary_key=True, default=uid)
    owner = Column(String, ForeignKey('users.id'), nullable=False)
    name = Column(String, nullable=False)
    snapshot = Column(JSON, nullable=False)
    request_hash = Column(String, nullable=False)
    idempotency_key = Column(String, nullable=False)
    cancel = Column(Integer, default=0, nullable=False)
    created = Column(String, default=now)
    __table_args__ = (UniqueConstraint('owner', 'idempotency_key'),)

class Run(Base):
    __tablename__ = 'evaluation_runs'
    id = Column(String, primary_key=True, default=uid)
    batch_id = Column(String, ForeignKey('evaluation_batches.id'), nullable=False, index=True)
    task_id = Column(String, ForeignKey('task_versions.id'), nullable=False)
    trial = Column(Integer, nullable=False)
    status = Column(String, default='queued', nullable=False)
    execution_id = Column(String)
    grading_id = Column(String)
    result = Column(JSON)
    __table_args__ = (UniqueConstraint('batch_id', 'task_id', 'trial'),)

class Attempt(Base):
    __tablename__ = 'run_attempts'
    id = Column(String, primary_key=True, default=uid)
    run_id = Column(String, ForeignKey('evaluation_runs.id'), nullable=False, index=True)
    kind = Column(String, nullable=False)  # execution or grading
    source_id = Column(String)
    number = Column(Integer, nullable=False)
    status = Column(String, default='running', nullable=False)
    token = Column(String, default=uid, nullable=False)
    pid = Column(Integer)
    process_started = Column(String)
    folder = Column(String, nullable=False)
    started = Column(String, default=now)
    heartbeat = Column(String, default=now)
    finished = Column(String)
    error = Column(Text)
    __table_args__ = (UniqueConstraint('run_id', 'kind', 'number'),)

class Slot(Base):
    __tablename__ = 'worker_slots'
    id = Column(Integer, primary_key=True)
    state = Column(String, default='free', nullable=False)
    attempt_id = Column(String)
    token = Column(String)
    error = Column(Text)

class Review(Base):
    """Append-only human judgements, separate from the worker's grade."""
    __tablename__ = 'experiment_reviews'
    id = Column(String, primary_key=True, default=uid)
    reviewer = Column(String, ForeignKey('users.id'), nullable=False)
    scope = Column(String, nullable=False)
    item = Column(String, nullable=False)
    revision = Column(Integer, nullable=False)
    verdict = Column(String, nullable=False)
    reason = Column(Text, nullable=False)
    created = Column(String, default=now, nullable=False)
    __table_args__ = (UniqueConstraint('reviewer', 'scope', 'item', 'revision'),)

class ReviewEvent(Base):
    """Append-only diagnosis of one attempt or quality review of one task version."""
    __tablename__ = 'evaluation_review_events'
    id = Column(String, primary_key=True, default=uid)
    subject = Column(String, nullable=False)
    task_id = Column(String, ForeignKey('task_versions.id'), nullable=False, index=True)
    run_id = Column(String, ForeignKey('evaluation_runs.id'))
    actor = Column(String, ForeignKey('users.id'))
    revision = Column(Integer, nullable=False)
    body = Column(JSON, nullable=False)
    created = Column(String, default=now, nullable=False)
    __table_args__ = (UniqueConstraint('subject', 'revision'),)


class Audit(Base):
    __tablename__ = 'audit_events'
    id = Column(String, primary_key=True, default=uid)
    actor = Column(String)
    action = Column(String)
    target = Column(String)
    created = Column(String, default=now)

_engine = None
_factory = None

def configure(url=None):
    global _engine, _factory
    url = url or os.environ.get('EVAL_DATABASE_URL')
    if not url:
        raise RuntimeError('Set EVAL_DATABASE_URL to postgresql+psycopg://... (SQLite is supported for tests only).')
    if _engine is not None: _engine.dispose()
    kw = {'connect_args': {'check_same_thread': False, 'timeout': 30}} if url.startswith('sqlite') else {}
    _engine = create_engine(url, pool_pre_ping=True, **kw)
    _factory = sessionmaker(_engine, expire_on_commit=False)
    return _engine

@contextmanager
def transaction():
    if _factory is None: configure()
    with _factory.begin() as session:
        yield session

def initialize():
    if _engine is None: configure()
    DATA.mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(_engine)
    with transaction() as s:
        for i in range(int(os.environ.get('EVAL_SLOTS', '4'))):
            if s.get(Slot, i) is None: s.add(Slot(id=i))
