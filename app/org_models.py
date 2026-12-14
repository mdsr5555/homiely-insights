"""The business's departments and its accountants: lists kept in HR Management (Departments and
Accountants tabs) and used elsewhere (Expenses, employees' department). Not confidential, so they
live in the public schema, not in HR's own."""
import datetime as dt

from sqlalchemy import Boolean, DateTime, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base

DEFAULT_DEPARTMENTS = ("Advertising", "Sourcing & product hunting", "Graphic design", "General & operations")


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


class Department(Base):
    __tablename__ = "departments"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class Accountant(Base):
    __tablename__ = "accountants"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    firm: Mapped[str | None] = mapped_column(String(200))
    email: Mapped[str | None] = mapped_column(String(320))
    phone: Mapped[str | None] = mapped_column(String(50))
    notes: Mapped[str | None] = mapped_column(Text)
    archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now, server_default=func.now())
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now, server_default=func.now())

    @property
    def label(self) -> str:
        return f"{self.name} ({self.firm})" if self.firm else self.name
