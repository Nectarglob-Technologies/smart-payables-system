"""Base class for all table classes. Every table lives in schema "pay"."""

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    metadata = MetaData(schema="pay")
