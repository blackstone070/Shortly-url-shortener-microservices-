from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, String, Text, func
from database import Base

class Owner(Base):
    """Someone who makes links. A guest has no email until they create an account."""
    __tablename__ = "owners"

    id = Column(Integer, primary_key=True)
    email = Column(String, unique=True)
    password_hash = Column(String)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class LoginSession(Base):
    __tablename__ = "sessions"

    token_hash = Column(String, primary_key=True)  # The cookie itself is never stored
    owner_id = Column(Integer, ForeignKey("owners.id", ondelete="CASCADE"), nullable=False, index=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)

class URLModel(Base):
    __tablename__ = "urls"

    id = Column(Integer, primary_key=True, index=True)
    short_code = Column(String, unique=True, index=True)
    original_url = Column(Text, nullable=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    owner_id = Column(Integer, index=True)

class Visit(Base):
    __tablename__ = "visits"
    __table_args__ = (Index("ix_visits_code_time", "short_code", "visited_at"),)

    id = Column(Integer, primary_key=True)
    short_code = Column(String, nullable=False)
    visited_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    ip = Column(String, index=True)  # Cleared after IP_DAYS
    visitor = Column(String)  # Keyed hash, used to count unique visitors
    is_bot = Column(Boolean, nullable=False, default=False)
    country = Column(String)
    region = Column(String)
    city = Column(String)
    timezone = Column(String)
    network = Column(String)
    network_type = Column(String)
    source = Column(String)
    campaign = Column(String)
    browser = Column(String)
    os = Column(String)
    device = Column(String)
    language = Column(String)
