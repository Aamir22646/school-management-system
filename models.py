from __future__ import annotations

from datetime import date, datetime
from typing import Any, Optional

from sqlalchemy import (
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Float,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class SchoolSettings(Base):
    __tablename__ = "school_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    school_name: Mapped[str] = mapped_column(String(120), default="My School")
    school_code: Mapped[str] = mapped_column(String(50), default="SCH-001")
    address: Mapped[str] = mapped_column(String(250), default="")
    contact_info: Mapped[str] = mapped_column(String(120), default="")


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default="user")  # "admin" | "user"
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class SchoolClass(Base):
    __tablename__ = "school_classes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True, index=True)

    students: Mapped[list["Student"]] = relationship(back_populates="school_class")
    attendance_records: Mapped[list["AttendanceRecord"]] = relationship(back_populates="school_class")
    results: Mapped[list["Result"]] = relationship(back_populates="school_class")
    exam_schedules: Mapped[list["ExamSchedule"]] = relationship(back_populates="school_class")


class Student(Base):
    __tablename__ = "students"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), index=True)
    roll_number: Mapped[str] = mapped_column(String(40), index=True)
    father_name: Mapped[str] = mapped_column(String(120))
    class_id: Mapped[int] = mapped_column(ForeignKey("school_classes.id"), index=True)
    section: Mapped[str] = mapped_column(String(20), default="")
    dob: Mapped[date] = mapped_column(Date)
    contact_info: Mapped[str] = mapped_column(String(120), default="")

    school_class: Mapped["SchoolClass"] = relationship(back_populates="students")

    attendance_records: Mapped[list["AttendanceRecord"]] = relationship(back_populates="student")
    results: Mapped[list["Result"]] = relationship(back_populates="student")

    __table_args__ = (
        UniqueConstraint("class_id", "roll_number", name="uq_student_class_roll"),
    )


class Teacher(Base):
    __tablename__ = "teachers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), index=True)
    qualification: Mapped[str] = mapped_column(String(180), default="")
    subject: Mapped[str] = mapped_column(String(120), default="")
    phone: Mapped[str] = mapped_column(String(40), default="")
    email: Mapped[str] = mapped_column(String(120), default="")


class AttendanceRecord(Base):
    __tablename__ = "attendance_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    class_id: Mapped[int] = mapped_column(ForeignKey("school_classes.id"), index=True)
    attendance_date: Mapped[date] = mapped_column(Date, index=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"), index=True)
    status: Mapped[str] = mapped_column(String(10))  # "present" | "absent"

    school_class: Mapped["SchoolClass"] = relationship(back_populates="attendance_records")
    student: Mapped["Student"] = relationship(back_populates="attendance_records")

    __table_args__ = (
        UniqueConstraint("class_id", "attendance_date", "student_id", name="uq_attendance_class_date_student"),
    )


class Result(Base):
    __tablename__ = "results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    class_id: Mapped[int] = mapped_column(ForeignKey("school_classes.id"), index=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)

    # Marks are stored as integers (subject-wise total or admin-provided total).
    total_marks: Mapped[int] = mapped_column(Integer)
    percentage: Mapped[float] = mapped_column(Float)
    grade: Mapped[str] = mapped_column(String(2))

    # Optional subject breakdown: [{"subject": "...", "marks": 95}, ...]
    subject_marks: Mapped[Optional[list[dict[str, Any]]]] = mapped_column(JSON, nullable=True)

    school_class: Mapped["SchoolClass"] = relationship(back_populates="results")
    student: Mapped["Student"] = relationship(back_populates="results")


class ExamSchedule(Base):
    __tablename__ = "exam_schedules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    class_id: Mapped[int] = mapped_column(ForeignKey("school_classes.id"), index=True)
    subject: Mapped[str] = mapped_column(String(120))
    exam_date: Mapped[date] = mapped_column(Date, index=True)
    exam_time: Mapped[str] = mapped_column(String(10), default="09:00")  # "HH:MM"
    term: Mapped[str] = mapped_column(String(50), default="Mid Term")  # "Mid Term" or "Final Term"
    time_range: Mapped[str] = mapped_column(String(50), default="09:00 AM - 12:00 PM")  # e.g., "9:00 AM - 12:00 PM"

    school_class: Mapped["SchoolClass"] = relationship(back_populates="exam_schedules")
class TimeTableFile(Base):
    __tablename__ = "timetable_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    filename: Mapped[str] = mapped_column(String(255))
    file_kind: Mapped[str] = mapped_column(String(10))  # "pdf" | "image"
    uploaded_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class Notice(Base):
    __tablename__ = "notices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(140), index=True)
    body: Mapped[str] = mapped_column(Text)
    image_filename: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    document_filename: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    link_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class ActivityLog(Base):
    __tablename__ = "activity_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    actor_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(30))  # create/update/delete
    entity: Mapped[str] = mapped_column(String(50))
    entity_id: Mapped[Optional[str]] = mapped_column(String(80), nullable=True, index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)

