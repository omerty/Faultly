from sqlalchemy import create_engine, Column, String, Float, JSON, DateTime, Integer, Text
from sqlalchemy.orm import declarative_base, sessionmaker 
from datetime import datetime
import uuid

Base = declarative_base()
engine = create_engine("sqlite:///traces.db")


class AgentRun(Base):
    __tablename__ = "agent_run"
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    started_at = Column(DateTime, default=datetime.utcnow)
    input = Column(String)
    summary = Column(String, nullable=True)
    status = Column(String)
    failure_type = Column(String, nullable=True)
    error_message = Column(String, nullable=True)
    steps = Column(JSON)
    duration_ms = Column(Float)
    
    rca = Column(Text, nullable=True)
    sandbox_result = Column(Text, nullable=True)


class SourceFile(Base):
    __tablename__ = "source_files"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    source_id = Column(String, nullable=False)
    relative_path = Column(String, nullable=False)
    source_code = Column(Text, nullable=False)
    file_size = Column(Integer)
    indexed_at = Column(DateTime, default=datetime.utcnow)


class IndexedFunction(Base):
    __tablename__ = "indexed_functions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    source_id = Column(String, nullable=False)
    source_file_id = Column(String, nullable=False)
    name = Column(String, nullable=False)
    relative_path = Column(String, nullable=False)
    line_start = Column(Integer)
    line_end = Column(Integer)
    function_source = Column(Text)
    patterns = Column(JSON)
    inferred_role = Column(String)
    calls = Column(JSON)
    indexed_at = Column(DateTime, default=datetime.utcnow)

def _ensure_schema():
    Base.metadata.create_all(engine)
    # Lightweight migration for existing local SQLite DBs.
    with engine.begin() as conn:
        cols = [row[1] for row in conn.exec_driver_sql("PRAGMA table_info(agent_run)").fetchall()]
        if "summary" not in cols:
            conn.exec_driver_sql("ALTER TABLE agent_run ADD COLUMN summary VARCHAR")


_ensure_schema()
Session = sessionmaker(bind=engine, expire_on_commit=False)

