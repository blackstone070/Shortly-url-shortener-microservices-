from sqlalchemy import Column, Integer, String, Text, DateTime
from datetime import datetime
from database import Base

class URLModel(Base):
    __tablename__ = "urls"

    id = Column(Integer, primary_key=True, index=True)
    short_code = Column(String, unique=True, index=True)
    original_url = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

class ClickStat(Base):
    __tablename__ = "click_stats"

    short_code = Column(String, primary_key=True)
    kind = Column(String, primary_key=True)  # total, devices, countries or states
    name = Column(String, primary_key=True)
    clicks = Column(Integer, nullable=False, default=0)
