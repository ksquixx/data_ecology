"""Persistent application models; existing inventory remains in files."""
from datetime import datetime
from sqlalchemy import Column, Integer, String, Text, DateTime
from database.db import Base

class User(Base):
    __tablename__ = 'users'
    id = Column(Integer, primary_key=True)
    username = Column(String, unique=True, nullable=False)
    password = Column(String, nullable=False)
    role = Column(String, nullable=False, default='owner')
    deleted_at = Column(DateTime)

class Setting(Base):
    __tablename__ = 'settings'
    key = Column(String, primary_key=True)
    value = Column(Text, nullable=False)

class Audit(Base):
    __tablename__ = 'audit'
    id = Column(Integer, primary_key=True)
    created = Column(DateTime, default=datetime.now)
    actor = Column(String, nullable=False)
    action = Column(String, nullable=False)
    detail = Column(Text)

class Analysis(Base):
    __tablename__ = 'analyses'
    id = Column(Integer, primary_key=True)
    created = Column(DateTime, default=datetime.now)
    payload = Column(Text, nullable=False)
    mongo_status = Column(String, default='pending')
