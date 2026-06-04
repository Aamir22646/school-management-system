from __future__ import annotations

import os
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.orm import Session, selectinload
from starlette.middleware.sessions import SessionMiddleware
from starlette.status import HTTP_403_FORBIDDEN

from passlib.context import CryptContext

from database import SessionLocal, engine, get_db
from models import (
    ActivityLog,
    AttendanceRecord,
    ExamSchedule,
    Notice,
    Result,
    SchoolClass,
    SchoolSettings,
    Student,
    Teacher,
    TimeTableFile,
    User,
    Base,
)


BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"

UPLOADS_DIR = BASE_DIR / "uploads"
TIMETABLE_DIR = UPLOADS_DIR / "timetable"
NOTICES_DIR = UPLOADS_DIR / "notices"

for _p in (TEMPLATES_DIR, STATIC_DIR, UPLOADS_DIR, TIMETABLE_DIR, NOTICES_DIR):
    # StaticFiles requires the directory to exist at mount time.
    _p.mkdir(parents=True, exist_ok=True)


templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

APP_SECRET_KEY = os.getenv("SESSION_SECRET_KEY", "dev-change-me")


app = FastAPI(title="School Management System")
app.add_middleware(SessionMiddleware, secret_key=APP_SECRET_KEY, https_only=False, same_site="lax")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/uploads", StaticFiles(directory=str(UPLOADS_DIR)), name="uploads")


def _hash_password(password: str) -> str:
    return pwd_context.hash(password)


def _verify_password(password: str, password_hash: str) -> bool:
    return pwd_context.verify(password, password_hash)


def _get_user_from_request(request: Request, db: Session) -> Optional[User]:
    user_id = request.session.get("user_id")
    if not user_id:
        return None
    return db.get(User, user_id)


def _set_flash(request: Request, message: str, category: str = "success") -> None:
    request.session["flash"] = {"message": message, "category": category}


def _redirect_with_flash(request: Request, url: str, message: str, category: str = "success") -> RedirectResponse:
    _set_flash(request, message, category)
    return RedirectResponse(url=url, status_code=303)


def _template_context(request: Request, db: Session, **kwargs: Any) -> dict[str, Any]:
    settings = db.get(SchoolSettings, 1) or SchoolSettings(id=1)
    user = _get_user_from_request(request, db)
    is_admin = bool(user and user.role == "admin")
    flash = request.session.pop("flash", None)
    return {
        "request": request,
        "school": settings,
        "user": user,
        "is_admin": is_admin,
        "flash": flash,
        **kwargs,
    }


def _require_admin(request: Request, db: Session) -> None:
    user = _get_user_from_request(request, db)
    if not user or user.role != "admin":
        raise HTTPException(status_code=HTTP_403_FORBIDDEN, detail="Admin access required")


def _parse_date(value: str) -> date:
    return datetime.strptime(value, "%Y-%m-%d").date()


def _grade_from_percentage(percentage: float) -> str:
    # Standard grading bands. Failure rule is explicitly required: < 33% => F.
    if percentage < 33:
        return "F"
    if percentage >= 85:
        return "A"
    if percentage >= 70:
        return "B"
    if percentage >= 55:
        return "C"
    return "D"


@app.on_event("startup")
def _startup() -> None:
    # Ensure upload folders exist.
    TIMETABLE_DIR.mkdir(parents=True, exist_ok=True)
    NOTICES_DIR.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

    Base.metadata.create_all(bind=engine)

    db = SessionLocal()
    try:
        # Seed school settings.
        if db.get(SchoolSettings, 1) is None:
            db.add(
                SchoolSettings(
                    id=1,
                    school_name=os.getenv("SCHOOL_NAME", "My School"),
                    school_code=os.getenv("SCHOOL_CODE", "SCH-001"),
                    address=os.getenv("SCHOOL_ADDRESS", ""),
                    contact_info=os.getenv("SCHOOL_CONTACT", ""),
                )
            )

        # Seed admin credentials.
        if db.scalar(select(User).where(User.username == "admin")) is None:
            db.add(
                User(
                    username="admin",
                    password_hash=_hash_password("admin123"),
                    role="admin",
                    created_at=datetime.utcnow(),
                )
            )

        # Seed classes 1..12 for filters.
        for i in range(1, 13):
            class_name = f"Class {i}"
            if db.scalar(select(SchoolClass).where(SchoolClass.name == class_name)) is None:
                db.add(SchoolClass(name=class_name))

        db.commit()
    finally:
        db.close()


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, db: Session = Depends(get_db)):
    user = _get_user_from_request(request, db)
    if user:
        return RedirectResponse(url="/dashboard", status_code=303)
    return templates.TemplateResponse(
        "login.html",
        _template_context(request, db, login_error=None),
    )


@app.post("/login", response_class=HTMLResponse)
async def login_post(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    user = db.scalar(select(User).where(User.username == username.strip()))
    if not user or not _verify_password(password, user.password_hash):
        return templates.TemplateResponse(
            "login.html",
            _template_context(request, db, login_error="Invalid username or password."),
        )

    request.session["user_id"] = user.id
    return RedirectResponse(url="/dashboard", status_code=303)


@app.get("/signup", response_class=HTMLResponse)
def signup_page(request: Request, db: Session = Depends(get_db)):
    # Self-signup creates a read-only "user" account.
    if _get_user_from_request(request, db):
        return RedirectResponse(url="/dashboard", status_code=303)
    return templates.TemplateResponse(
        "signup.html",
        _template_context(request, db, signup_error=None),
    )


@app.post("/signup", response_class=HTMLResponse)
async def signup_post(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    confirm_password: str = Form(...),
    db: Session = Depends(get_db),
):
    if _get_user_from_request(request, db):
        return RedirectResponse(url="/dashboard", status_code=303)

    u = username.strip()
    if len(u) < 3:
        return templates.TemplateResponse(
            "signup.html",
            _template_context(request, db, signup_error="Username must be at least 3 characters."),
        )
    if " " in u:
        return templates.TemplateResponse(
            "signup.html",
            _template_context(request, db, signup_error="Username cannot contain spaces."),
        )
    if password != confirm_password:
        return templates.TemplateResponse(
            "signup.html",
            _template_context(request, db, signup_error="Passwords do not match."),
        )
    if len(password) < 6:
        return templates.TemplateResponse(
            "signup.html",
            _template_context(request, db, signup_error="Password must be at least 6 characters."),
        )

    if db.scalar(select(User.id).where(User.username == u)) is not None:
        return templates.TemplateResponse(
            "signup.html",
            _template_context(request, db, signup_error="Username already exists."),
        )

    user = User(username=u, password_hash=_hash_password(password), role="user", created_at=datetime.utcnow())
    db.add(user)
    db.commit()

    _set_flash(request, "Account created. Please login.", "success")
    return RedirectResponse(url="/login", status_code=303)


@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse(url="/login", status_code=303)


@app.get("/", response_class=HTMLResponse)
def root_redirect(request: Request, db: Session = Depends(get_db)):
    if not _get_user_from_request(request, db):
        return RedirectResponse(url="/login", status_code=303)
    return RedirectResponse(url="/dashboard", status_code=303)


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request, db: Session = Depends(get_db)):
    user = _get_user_from_request(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=303)

    today = date.today()

    students_total = db.scalar(select(func.count()).select_from(Student))
    teachers_total = db.scalar(select(func.count()).select_from(Teacher))
    classes_total = db.scalar(select(func.count()).select_from(SchoolClass))

    total_today = db.scalar(
        select(func.count()).select_from(AttendanceRecord).where(AttendanceRecord.attendance_date == today)
    )
    present_today = db.scalar(
        select(func.count()).select_from(AttendanceRecord).where(
            and_(AttendanceRecord.attendance_date == today, AttendanceRecord.status == "present")
        )
    )
    attendance_pct = round((present_today / total_today) * 100, 2) if total_today else 0.0

    recent_activities = db.scalars(
        select(ActivityLog).order_by(ActivityLog.created_at.desc()).limit(8)
    ).all()

    return templates.TemplateResponse(
        "dashboard.html",
        _template_context(
            request,
            db,
            students_total=students_total,
            teachers_total=teachers_total,
            classes_total=classes_total,
            attendance_pct=attendance_pct,
            recent_activities=recent_activities,
            today=today,
        ),
    )

@app.get("/students", response_class=HTMLResponse)
def students_list(
    request: Request,
    db: Session = Depends(get_db),
    q: Optional[str] = None,
    class_id: Optional[str] = None,
    edit: Optional[int] = None,
    id: Optional[int] = None,
):
    if not _get_user_from_request(request, db):
        return RedirectResponse(url="/login", status_code=303)

    user = _get_user_from_request(request, db)
    is_admin = bool(user and user.role == "admin")

    classes = db.scalars(select(SchoolClass).order_by(SchoolClass.id)).all()

    selected_class_id: Optional[int] = None
    if class_id is not None:
        raw = str(class_id).strip()
        if raw:
            try:
                selected_class_id = int(raw)
            except ValueError:
                selected_class_id = None

    stmt = select(Student).options(selectinload(Student.school_class)).order_by(Student.name.asc())
    
    # FIX: Agar id parameter hai to edit ko ignore karo
    if id is not None:
        stmt = stmt.where(Student.id == id)
        edit = None  # Important: edit mode mat kholo
    elif selected_class_id:
        stmt = stmt.where(Student.class_id == selected_class_id)
    if q:
        qv = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Student.name.ilike(qv),
                Student.roll_number.ilike(qv),
                Student.father_name.ilike(qv),
            )
        )

    students = db.scalars(stmt).all()

    # FIX: Sirf tab edit_student show karo jab edit parameter explicitly diya ho
    edit_student = db.get(Student, edit) if (is_admin and edit is not None) else None

    return templates.TemplateResponse(
        "students.html",
        _template_context(
            request,
            db,
            classes=classes,
            students=students,
            class_id=selected_class_id,
            q=q or "",
            edit_student=edit_student,
        ),
    )


@app.post("/students/add", response_class=HTMLResponse)
def students_add(
    request: Request,
    db: Session = Depends(get_db),
    name: str = Form(...),
    roll_number: str = Form(...),
    father_name: str = Form(...),
    class_id: int = Form(...),
    section: str = Form(""),
    dob: str = Form(...),
    contact_info: str = Form(""),
):
    _require_admin(request, db)
    try:
        dob_parsed = _parse_date(dob)
        if not name.strip():
            raise ValueError("Student name is required")
    except ValueError as exc:
        return _redirect_with_flash(request, "/students", f"Invalid input: {exc}", "error")

    if db.get(SchoolClass, class_id) is None:
        return _redirect_with_flash(request, "/students", "Invalid class selection.", "error")

    exists = db.scalar(
        select(Student.id).where(and_(Student.class_id == class_id, Student.roll_number == roll_number.strip()))
    )
    if exists:
        return _redirect_with_flash(request, "/students", "Roll number already exists in this class.", "error")

    student = Student(
        name=name.strip(),
        roll_number=roll_number.strip(),
        father_name=father_name.strip(),
        class_id=class_id,
        section=section.strip(),
        dob=dob_parsed,
        contact_info=contact_info.strip(),
    )
    db.add(student)
    db.commit()

    db.add(
        ActivityLog(
            actor_user_id=_get_user_from_request(request, db).id,
            action="create",
            entity="student",
            entity_id=str(student.id),
            description=f"Added student {student.name} ({student.roll_number}).",
        )
    )
    db.commit()

    return _redirect_with_flash(request, "/students", "Student added successfully.")


@app.post("/students/edit/{student_id}", response_class=HTMLResponse)
def students_edit(
    request: Request,
    student_id: int,
    db: Session = Depends(get_db),
    name: str = Form(...),
    roll_number: str = Form(...),
    father_name: str = Form(...),
    class_id: int = Form(...),
    section: str = Form(""),
    dob: str = Form(...),
    contact_info: str = Form(""),
):
    _require_admin(request, db)
    student = db.get(Student, student_id)
    if not student:
        return _redirect_with_flash(request, "/students", "Student not found.", "error")

    try:
        dob_parsed = _parse_date(dob)
    except ValueError:
        return _redirect_with_flash(request, "/students?edit=" + str(student_id), "Invalid date.", "error")

    # Ensure uniqueness within class for the new roll number.
    dup_id = db.scalar(
        select(Student.id).where(
            and_(
                Student.class_id == class_id,
                Student.roll_number == roll_number.strip(),
                Student.id != student_id,
            )
        )
    )
    if dup_id:
        return _redirect_with_flash(request, "/students?edit=" + str(student_id), "Duplicate roll number.", "error")

    if db.get(SchoolClass, class_id) is None:
        return _redirect_with_flash(request, "/students?edit=" + str(student_id), "Invalid class.", "error")

    student.name = name.strip()
    student.roll_number = roll_number.strip()
    student.father_name = father_name.strip()
    student.class_id = class_id
    student.section = section.strip()
    student.dob = dob_parsed
    student.contact_info = contact_info.strip()
    db.commit()

    db.add(
        ActivityLog(
            actor_user_id=_get_user_from_request(request, db).id,
            action="update",
            entity="student",
            entity_id=str(student.id),
            description=f"Updated student {student.name}.",
        )
    )
    db.commit()

    return _redirect_with_flash(request, "/students", "Student updated successfully.")


@app.post("/students/delete/{student_id}", response_class=HTMLResponse)
def students_delete(request: Request, student_id: int, db: Session = Depends(get_db)):
    _require_admin(request, db)
    student = db.get(Student, student_id)
    if not student:
        return _redirect_with_flash(request, "/students", "Student not found.", "error")

    # === FIX: Pehle related records delete karo ===
    # Attendance records delete
    db.execute(
        delete(AttendanceRecord).where(AttendanceRecord.student_id == student_id)
    )
    
    # Results bhi delete (agar future mein result table bhi link ho)
    db.execute(
        delete(Result).where(Result.student_id == student_id)
    )
    
    # Ab student safely delete karo
    db.delete(student)
    db.commit()

    db.add(
        ActivityLog(
            actor_user_id=_get_user_from_request(request, db).id,
            action="delete",
            entity="student",
            entity_id=str(student_id),
            description=f"Deleted student {student.name}.",
        )
    )
    db.commit()

    return _redirect_with_flash(request, "/students", "Student deleted successfully.")
@app.get("/teachers", response_class=HTMLResponse)
def teachers_list(
    request: Request,
    db: Session = Depends(get_db),
    q: Optional[str] = None,
    edit: Optional[int] = None,
    id: Optional[int] = None,
):
    if not _get_user_from_request(request, db):
        return RedirectResponse(url="/login", status_code=303)

    user = _get_user_from_request(request, db)
    is_admin = bool(user and user.role == "admin")

    stmt = select(Teacher).order_by(Teacher.name.asc())
    
    # FIX: Agar id parameter hai to edit ko ignore karo
    if id is not None:
        stmt = stmt.where(Teacher.id == id)
        edit = None  # Important: edit mode mat kholo
    if q:
        qv = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Teacher.name.ilike(qv),
                Teacher.subject.ilike(qv),
                Teacher.qualification.ilike(qv),
                Teacher.phone.ilike(qv),
                Teacher.email.ilike(qv),
            )
        )

    teachers = db.scalars(stmt).all()
    
    # FIX: Sirf tab edit_teacher show karo jab edit parameter explicitly diya ho
    edit_teacher = db.get(Teacher, edit) if (is_admin and edit is not None) else None

    return templates.TemplateResponse(
        "teachers.html",
        _template_context(request, db, teachers=teachers, edit_teacher=edit_teacher, q=q or ""),
    )

@app.post("/teachers/add", response_class=HTMLResponse)
def teachers_add(
    request: Request,
    db: Session = Depends(get_db),
    name: str = Form(...),
    qualification: str = Form(""),
    subject: str = Form(""),
    phone: str = Form(""),
    email: str = Form(""),
):
    _require_admin(request, db)
    if not name.strip():
        return _redirect_with_flash(request, "/teachers", "Teacher name is required.", "error")

    teacher = Teacher(
        name=name.strip(),
        qualification=qualification.strip(),
        subject=subject.strip(),
        phone=phone.strip(),
        email=email.strip(),
    )
    db.add(teacher)
    db.commit()

    db.add(
        ActivityLog(
            actor_user_id=_get_user_from_request(request, db).id,
            action="create",
            entity="teacher",
            entity_id=str(teacher.id),
            description=f"Added teacher {teacher.name}.",
        )
    )
    db.commit()

    return _redirect_with_flash(request, "/teachers", "Teacher added successfully.")


@app.post("/teachers/edit/{teacher_id}", response_class=HTMLResponse)
def teachers_edit(
    request: Request,
    teacher_id: int,
    db: Session = Depends(get_db),
    name: str = Form(...),
    qualification: str = Form(""),
    subject: str = Form(""),
    phone: str = Form(""),
    email: str = Form(""),
):
    _require_admin(request, db)
    teacher = db.get(Teacher, teacher_id)
    if not teacher:
        return _redirect_with_flash(request, "/teachers", "Teacher not found.", "error")

    teacher.name = name.strip()
    teacher.qualification = qualification.strip()
    teacher.subject = subject.strip()
    teacher.phone = phone.strip()
    teacher.email = email.strip()
    db.commit()

    db.add(
        ActivityLog(
            actor_user_id=_get_user_from_request(request, db).id,
            action="update",
            entity="teacher",
            entity_id=str(teacher_id),
            description=f"Updated teacher {teacher.name}.",
        )
    )
    db.commit()

    return _redirect_with_flash(request, "/teachers", "Teacher updated successfully.")


@app.post("/teachers/delete/{teacher_id}", response_class=HTMLResponse)
def teachers_delete(request: Request, teacher_id: int, db: Session = Depends(get_db)):
    _require_admin(request, db)
    teacher = db.get(Teacher, teacher_id)
    if not teacher:
        return _redirect_with_flash(request, "/teachers", "Teacher not found.", "error")

    db.delete(teacher)
    db.commit()

    db.add(
        ActivityLog(
            actor_user_id=_get_user_from_request(request, db).id,
            action="delete",
            entity="teacher",
            entity_id=str(teacher_id),
            description=f"Deleted teacher {teacher.name}.",
        )
    )
    db.commit()

    return _redirect_with_flash(request, "/teachers", "Teacher deleted successfully.")


@app.get("/attendance", response_class=HTMLResponse)
def attendance_page(
    request: Request,
    db: Session = Depends(get_db),
    class_id: Optional[int] = None,
    date_str: Optional[str] = None,
    month: Optional[str] = None,
):
    if not _get_user_from_request(request, db):
        return RedirectResponse(url="/login", status_code=303)

    user = _get_user_from_request(request, db)
    is_admin = bool(user and user.role == "admin")

    classes = db.scalars(select(SchoolClass).order_by(SchoolClass.id)).all()

    selected_date = _parse_date(date_str) if date_str else date.today()
    if month:
        month_start = datetime.strptime(month, "%Y-%m").date().replace(day=1)
    else:
        now = date.today()
        month_start = now.replace(day=1)

    # Compute next month safely; we query records in [month_start, month_end_next).
    if month_start.month == 12:
        month_end_next = date(month_start.year + 1, 1, 1)
    else:
        month_end_next = date(month_start.year, month_start.month + 1, 1)

    if not class_id:
        return templates.TemplateResponse(
            "attendance.html",
            _template_context(
                request,
                db,
                classes=classes,
                class_id=None,
                selected_date=selected_date,
                attendance_students=[],
                is_admin=is_admin,
                daily_summary=None,
                month=month_start.strftime("%Y-%m"),
                monthly_rows=[],
            ),
        )

    students = db.scalars(
        select(Student)
        .where(Student.class_id == class_id)
        .order_by(Student.roll_number.asc())
    ).all()

    existing = db.scalars(
        select(AttendanceRecord).where(
            and_(
                AttendanceRecord.class_id == class_id,
                AttendanceRecord.attendance_date == selected_date,
            )
        )
    ).all()
    existing_map = {rec.student_id: rec.status for rec in existing}

    daily_present = sum(1 for sid in existing_map if existing_map[sid] == "present")
    daily_total = len(students)
    daily_pct = round((daily_present / daily_total) * 100, 2) if daily_total else 0.0

    # Monthly report
    records_month = db.scalars(
        select(AttendanceRecord).where(
            and_(
                AttendanceRecord.class_id == class_id,
                AttendanceRecord.attendance_date >= month_start,
                AttendanceRecord.attendance_date < month_end_next,
            )
        )
    ).all()
    present_by_student: dict[int, int] = {}
    total_by_student: dict[int, int] = {}
    for rec in records_month:
        total_by_student[rec.student_id] = total_by_student.get(rec.student_id, 0) + 1
        if rec.status == "present":
            present_by_student[rec.student_id] = present_by_student.get(rec.student_id, 0) + 1

    monthly_rows = []
    for s in students:
        total = total_by_student.get(s.id, 0)
        present = present_by_student.get(s.id, 0)
        pct = round((present / total) * 100, 2) if total else 0.0
        monthly_rows.append((s, pct, total))

    low_threshold = 75.0
    daily_summary = {"present": daily_present, "total": daily_total, "pct": daily_pct, "low_threshold": low_threshold}

    return templates.TemplateResponse(
        "attendance.html",
        _template_context(
            request,
            db,
            classes=classes,
            class_id=class_id,
            selected_date=selected_date,
            attendance_students=students,
            existing_map=existing_map,
            is_admin=is_admin,
            daily_summary=daily_summary,
            month=month_start.strftime("%Y-%m"),
            monthly_rows=monthly_rows,
        ),
    )


@app.post("/attendance/save", response_class=HTMLResponse)
async def attendance_save(
    request: Request,
    db: Session = Depends(get_db),
    class_id: int = Form(...),
    date_str: str = Form(...),
):
    _require_admin(request, db)

    if db.get(SchoolClass, class_id) is None:
        return _redirect_with_flash(request, "/attendance", "Invalid class.", "error")

    try:
        attendance_date = _parse_date(date_str)
    except ValueError:
        return _redirect_with_flash(request, "/attendance", "Invalid date.", "error")

    students = db.scalars(select(Student).where(Student.class_id == class_id)).all()
    form = await request.form()

    # Replace attendance for (class, date) in a single transaction.
    db.execute(
        delete(AttendanceRecord).where(
            and_(AttendanceRecord.class_id == class_id, AttendanceRecord.attendance_date == attendance_date)
        )
    )
    db.commit()

    valid_statuses = {"present", "absent"}
    for s in students:
        raw = form.get(f"attendance_{s.id}")
        status = str(raw).strip() if raw else "absent"
        if status not in valid_statuses:
            status = "absent"
        db.add(
            AttendanceRecord(
                class_id=class_id,
                attendance_date=attendance_date,
                student_id=s.id,
                status=status,
            )
        )

    db.add(
        ActivityLog(
            actor_user_id=_get_user_from_request(request, db).id,
            action="create",
            entity="attendance",
            entity_id=str(class_id),
            description=f"Saved attendance for class {class_id} on {attendance_date}.",
        )
    )
    db.commit()

    redirect_url = f"/attendance?class_id={class_id}&date_str={attendance_date.strftime('%Y-%m-%d')}"
    return RedirectResponse(url=redirect_url, status_code=303)

#Results#
# ... (all code from the original main.py remains exactly the same until the results_page function)

@app.get("/results", response_class=HTMLResponse)
def results_page(
    request: Request,
    db: Session = Depends(get_db),
    class_id: Optional[int] = None,
    class_filter: Optional[str] = None,
    edit_result: Optional[int] = None,
):
    if not _get_user_from_request(request, db):
        return RedirectResponse(url="/login", status_code=303)

    user = _get_user_from_request(request, db)
    is_admin = bool(user and user.role == "admin")

    classes = db.scalars(select(SchoolClass).order_by(SchoolClass.id)).all()

    # Handle "all classes" view
    if class_filter == "all" or (not class_id and class_filter == "all"):
        # Get all students with their latest results across all classes
        all_students = db.scalars(select(Student).options(selectinload(Student.school_class))).all()
        
        # Get latest result for each student
        latest_results = []
        for student in all_students:
            latest_result = db.scalar(
                select(Result)
                .where(Result.student_id == student.id)
                .order_by(Result.created_at.desc())
                .limit(1)
            )
            if latest_result:
                pct = float(latest_result.percentage)
                if pct >= 33:
                    latest_results.append((student, latest_result.id, latest_result.total_marks, pct, latest_result.grade, latest_result.subject_marks))
        
        # Sort by percentage for top 3 across all classes
        sortable = [(s, r_total, pct, grade) for (s, _, r_total, pct, grade, _sm) in latest_results if pct is not None and pct >= 33]
        sortable.sort(key=lambda x: x[2], reverse=True)
        top3_all = sortable[:3]
        
        return templates.TemplateResponse(
            "results.html",
            _template_context(
                request,
                db,
                classes=classes,
                class_id=None,
                class_filter="all",
                students=[],
                top3=top3_all,
                results_rows=latest_results,
                is_admin=is_admin,
                edit_result=None,
                edit_result_obj=None,
            ),
        )

    if not class_id:
        # Get top 3 across all classes for the default view
        all_students = db.scalars(select(Student).options(selectinload(Student.school_class))).all()
        latest_results_all = []
        for student in all_students:
            latest_result = db.scalar(
                select(Result)
                .where(Result.student_id == student.id)
                .order_by(Result.created_at.desc())
                .limit(1)
            )
            if latest_result:
                pct = float(latest_result.percentage)
                if pct >= 33:
                    latest_results_all.append((student, latest_result.total_marks, pct, latest_result.grade))
        
        sortable_all = [(s, r_total, pct, grade) for (s, r_total, pct, grade) in latest_results_all if pct is not None and pct >= 33]
        sortable_all.sort(key=lambda x: x[2], reverse=True)
        top3_all_classes = sortable_all[:3]
        
        return templates.TemplateResponse(
            "results.html",
            _template_context(
                request,
                db,
                classes=classes,
                class_id=None,
                class_filter=None,
                students=[],
                top3=top3_all_classes,
                results_rows=[],
                is_admin=is_admin,
                edit_result=None,
                edit_result_obj=None,
            ),
        )

    students = db.scalars(
        select(Student).where(Student.class_id == class_id).order_by(Student.roll_number.asc())
    ).all()

    # Latest result per student for this class
    latest = (
        select(Result.student_id, func.max(Result.created_at).label("max_created_at"))
        .where(Result.class_id == class_id)
        .group_by(Result.student_id)
        .subquery()
    )
    latest_results_stmt = (
        select(Result)
        .join(
            latest,
            and_(Result.student_id == latest.c.student_id, Result.created_at == latest.c.max_created_at),
        )
        .options(selectinload(Result.student))
        .order_by(Result.percentage.desc())
    )
    latest_results = db.scalars(latest_results_stmt).all()
    result_map = {r.student_id: r for r in latest_results}

    rows = []
    for s in students:
        r = result_map.get(s.id)
        if r:
            rows.append((s, r.id, r.total_marks, float(r.percentage), r.grade, r.subject_marks))
        else:
            rows.append((s, None, None, None, None, None))

    # Top 3 condition: include only percentage >= 33 for this class
    sortable = [(s, r_total, pct, grade) for (s, _, r_total, pct, grade, _sm) in rows if pct is not None and pct >= 33]
    sortable.sort(key=lambda x: x[2], reverse=True)
    top3 = sortable[:3]

    edit_result_obj = None
    if is_admin and edit_result:
        edit_result_obj = db.get(Result, edit_result)
        if not edit_result_obj or edit_result_obj.class_id != class_id:
            edit_result_obj = None

    return templates.TemplateResponse(
        "results.html",
        _template_context(
            request,
            db,
            classes=classes,
            class_id=class_id,
            class_filter=None,
            students=students,
            top3=top3,
            results_rows=rows,
            is_admin=is_admin,
            edit_result=edit_result,
            edit_result_obj=edit_result_obj,
        ),
    )


@app.post("/results/add", response_class=HTMLResponse)
async def results_add(
    request: Request,
    db: Session = Depends(get_db),
    class_id: int = Form(...),
    student_id: int = Form(...),
    total_marks: str = Form(""),
    num_subjects: int = Form(0),
):
    _require_admin(request, db)

    if db.get(SchoolClass, class_id) is None:
        return _redirect_with_flash(request, "/results", "Invalid class.", "error")

    student = db.get(Student, student_id)
    if not student or student.class_id != class_id:
        return _redirect_with_flash(request, f"/results?class_id={class_id}", "Invalid student for selected class.", "error")

    form = await request.form()
    result_mode = form.get("result_mode", "total")

    if result_mode == "total":
        total_marks_str = str(total_marks or "").strip()
        if not total_marks_str:
            return _redirect_with_flash(request, f"/results?class_id={class_id}", "Total marks are required.", "error")

        try:
            total_int = int(total_marks_str)
        except ValueError:
            return _redirect_with_flash(request, f"/results?class_id={class_id}", "Total marks must be an integer.", "error")

        if total_int < 100 or total_int > 1200:
            return _redirect_with_flash(
                request, f"/results?class_id={class_id}", "Total marks must be between 100 and 1200.", "error"
            )

        obtained_str = form.get("obtained_marks", "")
        if not obtained_str:
            return _redirect_with_flash(request, f"/results?class_id={class_id}", "Obtained marks are required.", "error")

        try:
            obtained_int = int(obtained_str)
        except ValueError:
            return _redirect_with_flash(request, f"/results?class_id={class_id}", "Obtained marks must be an integer.", "error")

        if obtained_int < 0 or obtained_int > total_int:
            return _redirect_with_flash(request, f"/results?class_id={class_id}", f"Obtained marks must be between 0 and {total_int}.", "error")

        percentage = round((obtained_int / total_int) * 100, 2) if total_int else 0.0
        percentage = min(max(percentage, 0.0), 100.0)
        grade = _grade_from_percentage(percentage)
        result_total = obtained_int
        subject_marks_list = None
    else:
        num_subjects = int(num_subjects) if 3 <= num_subjects <= 9 else 3
        total_obtained = 0
        subject_marks_list: list[dict[str, Any]] = []

        for i in range(1, num_subjects + 1):
            subject_name = str(form.get(f"subject_name_{i}", "") or "").strip()
            obtained_str = str(form.get(f"subject_marks_{i}", "") or "").strip()

            if not subject_name:
                return _redirect_with_flash(request, f"/results?class_id={class_id}", f"Subject {i} name is required.", "error")
            if not obtained_str:
                return _redirect_with_flash(request, f"/results?class_id={class_id}", f"Marks for subject {i} are required.", "error")

            try:
                obtained_int = int(obtained_str)
            except ValueError:
                return _redirect_with_flash(request, f"/results?class_id={class_id}", f"Invalid marks for subject {i}.", "error")

            if obtained_int < 0 or obtained_int > 100:
                return _redirect_with_flash(request, f"/results?class_id={class_id}", f"Marks for subject {i} must be between 0 and 100.", "error")

            total_obtained += obtained_int
            subject_marks_list.append({"subject": subject_name, "marks": obtained_int})

        max_total = num_subjects * 100
        percentage = round((total_obtained / max_total) * 100, 2) if max_total else 0.0
        percentage = min(max(percentage, 0.0), 100.0)
        grade = _grade_from_percentage(percentage)
        result_total = total_obtained

    result = Result(
        class_id=class_id,
        student_id=student_id,
        created_at=datetime.utcnow(),
        total_marks=result_total,
        percentage=percentage,
        grade=grade,
        subject_marks=subject_marks_list if result_mode != "total" else None,
    )
    db.add(result)
    db.add(
        ActivityLog(
            actor_user_id=_get_user_from_request(request, db).id,
            action="create",
            entity="result",
            entity_id=str(student_id),
            description=f"Added result for student ID {student_id}.",
        )
    )
    db.commit()

    return RedirectResponse(url=f"/results?class_id={class_id}", status_code=303)


@app.post("/results/edit/{result_id}", response_class=HTMLResponse)
async def results_edit(
    request: Request,
    result_id: int,
    db: Session = Depends(get_db),
    class_id: int = Form(...),
    student_id: int = Form(...),
    total_marks: str = Form(""),
    num_subjects: int = Form(0),
):
    _require_admin(request, db)

    result = db.get(Result, result_id)
    if not result:
        return _redirect_with_flash(request, f"/results?class_id={class_id}", "Result not found.", "error")

    form = await request.form()
    result_mode = form.get("result_mode", "total")
    
    if result_mode == "total":
        total_marks_str = str(total_marks or "").strip()
        if not total_marks_str:
            return _redirect_with_flash(request, f"/results?class_id={class_id}", "Total marks are required.", "error")
        
        try:
            total_int = int(total_marks_str)
        except ValueError:
            return _redirect_with_flash(request, f"/results?class_id={class_id}", "Total marks must be an integer.", "error")
        
        if total_int < 100 or total_int > 1200:
            return _redirect_with_flash(
                request, f"/results?class_id={class_id}", "Total marks must be between 100 and 1200.", "error"
            )
        
        obtained_str = form.get("obtained_marks", "")
        if not obtained_str:
            return _redirect_with_flash(request, f"/results?class_id={class_id}", "Obtained marks are required.", "error")
        
        try:
            obtained_int = int(obtained_str)
        except ValueError:
            return _redirect_with_flash(request, f"/results?class_id={class_id}", "Obtained marks must be an integer.", "error")
        
        if obtained_int < 0 or obtained_int > total_int:
            return _redirect_with_flash(request, f"/results?class_id={class_id}", f"Obtained marks must be between 0 and {total_int}.", "error")
        
        percentage = round((obtained_int / total_int) * 100, 2) if total_int else 0.0
        percentage = min(max(percentage, 0.0), 100.0)
        grade = _grade_from_percentage(percentage)
        
        result.total_marks = obtained_int
        result.percentage = percentage
        result.grade = grade
        result.subject_marks = None
        
    else:
        num_subjects = int(num_subjects) if num_subjects >= 3 and num_subjects <= 9 else 3
        
        total_obtained = 0
        max_total = num_subjects * 100
        
        subject_marks_list = []
        for i in range(1, num_subjects + 1):
            subject_name = form.get(f"subject_name_{i}", "").strip()
            obtained_str = form.get(f"subject_marks_{i}", "").strip()
            
            if not subject_name:
                return _redirect_with_flash(request, f"/results?class_id={class_id}", f"Subject {i} name is required.", "error")
            if not obtained_str:
                return _redirect_with_flash(request, f"/results?class_id={class_id}", f"Marks for subject {i} are required.", "error")
            
            try:
                obtained_int = int(obtained_str)
            except ValueError:
                return _redirect_with_flash(request, f"/results?class_id={class_id}", f"Invalid marks for subject {i}.", "error")
            
            if obtained_int < 0 or obtained_int > 100:
                return _redirect_with_flash(request, f"/results?class_id={class_id}", f"Marks for subject {i} must be between 0 and 100.", "error")
            
            total_obtained += obtained_int
            subject_marks_list.append({"subject": subject_name, "marks": obtained_int})
        
        percentage = round((total_obtained / max_total) * 100, 2) if max_total else 0.0
        percentage = min(max(percentage, 0.0), 100.0)
        grade = _grade_from_percentage(percentage)
        
        result.total_marks = total_obtained
        result.percentage = percentage
        result.grade = grade
        result.subject_marks = subject_marks_list or None
    
    result.created_at = datetime.utcnow()
    db.commit()

    db.add(
        ActivityLog(
            actor_user_id=_get_user_from_request(request, db).id,
            action="update",
            entity="result",
            entity_id=str(result_id),
            description=f"Updated result for student ID {student_id}.",
        )
    )
    db.commit()

    return RedirectResponse(url=f"/results?class_id={class_id}", status_code=303)


@app.post("/results/delete/{result_id}", response_class=HTMLResponse)
def results_delete(request: Request, result_id: int, db: Session = Depends(get_db)):
    _require_admin(request, db)
    result = db.get(Result, result_id)
    if not result:
        return _redirect_with_flash(request, "/results", "Result not found.", "error")

    class_id = result.class_id
    db.delete(result)
    db.commit()

    db.add(
        ActivityLog(
            actor_user_id=_get_user_from_request(request, db).id,
            action="delete",
            entity="result",
            entity_id=str(result_id),
            description=f"Deleted result for student ID {result.student_id}.",
        )
    )
    db.commit()

    return _redirect_with_flash(request, f"/results?class_id={class_id}", "Result deleted successfully.")


# ... (all remaining code after this point is 100% unchanged from your original main.py)


@app.get("/timetable", response_class=HTMLResponse)
def timetable_page(request: Request, db: Session = Depends(get_db)):
    if not _get_user_from_request(request, db):
        return RedirectResponse(url="/login", status_code=303)

    latest = db.scalar(select(TimeTableFile).order_by(TimeTableFile.uploaded_at.desc()))
    return templates.TemplateResponse(
        "timetable.html",
        _template_context(
            request,
            db,
            latest_timetable=latest,
        ),
    )


@app.post("/timetable/upload", response_class=HTMLResponse)
async def timetable_upload(
    request: Request,
    db: Session = Depends(get_db),
    file: UploadFile = File(...),
):
    _require_admin(request, db)

    if not file.filename:
        return _redirect_with_flash(request, "/timetable", "No file selected.", "error")

    filename = file.filename
    ext = filename.lower().split(".")[-1]
    image_exts = {"png", "jpg", "jpeg", "gif", "webp"}
    if ext == "pdf":
        file_kind = "pdf"
    elif ext in image_exts:
        file_kind = "image"
    else:
        return _redirect_with_flash(request, "/timetable", "Upload a PDF or an image.", "error")

    new_name = f"{uuid.uuid4().hex}.{ext}"
    target_path = TIMETABLE_DIR / new_name

    content = await file.read()
    target_path.write_bytes(content)

    db.add(TimeTableFile(filename=new_name, file_kind=file_kind))
    db.commit()

    db.add(
        ActivityLog(
            actor_user_id=_get_user_from_request(request, db).id,
            action="update",
            entity="timetable",
            entity_id=str(new_name),
            description="Uploaded a new timetable file.",
        )
    )
    db.commit()

    return _redirect_with_flash(request, "/timetable", "Time Table uploaded successfully.")


@app.get("/exams", response_class=HTMLResponse)
def exams_page(
    request: Request,
    db: Session = Depends(get_db),
    class_id: Optional[int] = None,
    edit: Optional[int] = None,
):
    if not _get_user_from_request(request, db):
        return RedirectResponse(url="/login", status_code=303)

    user = _get_user_from_request(request, db)
    is_admin = bool(user and user.role == "admin")

    classes = db.scalars(select(SchoolClass).order_by(SchoolClass.id)).all()

    schedules = []
    edit_schedule = None
    if class_id:
        schedules = db.scalars(
            select(ExamSchedule)
            .where(ExamSchedule.class_id == class_id)
            .order_by(ExamSchedule.exam_date.asc(), ExamSchedule.exam_time.asc())
        ).all()
        edit_schedule = db.get(ExamSchedule, edit) if (is_admin and edit) else None

    return templates.TemplateResponse(
        "exams.html",
        _template_context(
            request,
            db,
            classes=classes,
            class_id=class_id,
            schedules=schedules,
            edit_schedule=edit_schedule,
        ),
    )


@app.post("/exams/add", response_class=HTMLResponse)
def exams_add(
    request: Request,
    db: Session = Depends(get_db),
    class_id: int = Form(...),
    subject: str = Form(...),
    exam_date: str = Form(...),
    exam_time: str = Form("09:00"),
    term: str = Form("Mid Term"),
    time_range: str = Form("09:00 AM - 12:00 PM"),
):
    _require_admin(request, db)
    if db.get(SchoolClass, class_id) is None:
        return _redirect_with_flash(request, "/exams", "Invalid class.", "error")
    try:
        d = _parse_date(exam_date)
    except ValueError:
        return _redirect_with_flash(request, f"/exams?class_id={class_id}", "Invalid date.", "error")

    if not subject.strip():
        return _redirect_with_flash(request, f"/exams?class_id={class_id}", "Subject is required.", "error")

    schedule = ExamSchedule(
        class_id=class_id,
        subject=subject.strip(),
        exam_date=d,
        exam_time=exam_time.strip(),
        term=term.strip(),
        time_range=time_range.strip(),
    )
    db.add(schedule)
    db.commit()

    db.add(
        ActivityLog(
            actor_user_id=_get_user_from_request(request, db).id,
            action="create",
            entity="exam_schedule",
            entity_id=str(schedule.id),
            description=f"Added exam schedule for class {class_id}.",
        )
    )
    db.commit()

    return _redirect_with_flash(request, f"/exams?class_id={class_id}", "Exam schedule added successfully.")


@app.post("/exams/edit/{schedule_id}", response_class=HTMLResponse)
def exams_edit(
    request: Request,
    schedule_id: int,
    db: Session = Depends(get_db),
    class_id: int = Form(...),
    subject: str = Form(...),
    exam_date: str = Form(...),
    exam_time: str = Form("09:00"),
    term: str = Form("Mid Term"),
    time_range: str = Form("09:00 AM - 12:00 PM"),
):
    _require_admin(request, db)
    schedule = db.get(ExamSchedule, schedule_id)
    if not schedule:
        return _redirect_with_flash(request, "/exams", "Schedule not found.", "error")

    if db.get(SchoolClass, class_id) is None:
        return _redirect_with_flash(request, "/exams", "Invalid class.", "error")

    try:
        d = _parse_date(exam_date)
    except ValueError:
        return _redirect_with_flash(request, f"/exams?class_id={class_id}&edit={schedule_id}", "Invalid date.", "error")

    schedule.class_id = class_id
    schedule.subject = subject.strip()
    schedule.exam_date = d
    schedule.exam_time = exam_time.strip()
    schedule.term = term.strip()
    schedule.time_range = time_range.strip()
    db.commit()

    db.add(
        ActivityLog(
            actor_user_id=_get_user_from_request(request, db).id,
            action="update",
            entity="exam_schedule",
            entity_id=str(schedule_id),
            description=f"Updated exam schedule {schedule_id}.",
        )
    )
    db.commit()

    return _redirect_with_flash(request, f"/exams?class_id={class_id}", "Exam schedule updated successfully.")


@app.post("/exams/delete/{schedule_id}", response_class=HTMLResponse)
def exams_delete(request: Request, schedule_id: int, db: Session = Depends(get_db)):
    _require_admin(request, db)
    schedule = db.get(ExamSchedule, schedule_id)
    if not schedule:
        return _redirect_with_flash(request, "/exams", "Schedule not found.", "error")

    class_id = schedule.class_id
    db.delete(schedule)
    db.commit()

    db.add(
        ActivityLog(
            actor_user_id=_get_user_from_request(request, db).id,
            action="delete",
            entity="exam_schedule",
            entity_id=str(schedule_id),
            description=f"Deleted exam schedule {schedule_id}.",
        )
    )
    db.commit()

    return _redirect_with_flash(request, f"/exams?class_id={class_id}", "Exam schedule deleted successfully.")


@app.get("/notices", response_class=HTMLResponse)
def notices_page(request: Request, db: Session = Depends(get_db), edit: Optional[int] = None):
    if not _get_user_from_request(request, db):
        return RedirectResponse(url="/login", status_code=303)

    user = _get_user_from_request(request, db)
    is_admin = bool(user and user.role == "admin")

    notices = db.scalars(select(Notice).order_by(Notice.created_at.desc())).all()
    edit_notice = db.get(Notice, edit) if (is_admin and edit) else None

    return templates.TemplateResponse(
        "notices.html",
        _template_context(request, db, notices=notices, edit_notice=edit_notice),
    )


@app.get("/notices/{notice_id}", response_class=HTMLResponse)
def notice_detail(request: Request, db: Session = Depends(get_db), notice_id: int = 0):
    if not _get_user_from_request(request, db):
        return RedirectResponse(url="/login", status_code=303)

    notice = db.get(Notice, notice_id)
    if not notice:
        raise HTTPException(status_code=404, detail="Notice not found")

    return templates.TemplateResponse(
        "notice_detail.html",
        _template_context(request, db, notice=notice),
    )


def _safe_upload_filename(filename: str) -> str:
    # Keep only filename portion; remove path traversal attempts.
    return os.path.basename(filename)


@app.post("/notices/add", response_class=HTMLResponse)
async def notices_add(
    request: Request,
    db: Session = Depends(get_db),
    title: str = Form(...),
    body: str = Form(...),
    link_url: str = Form(""),
    image: Optional[UploadFile] = File(None),
    document: Optional[UploadFile] = File(None),
):
    _require_admin(request, db)

    image_filename = None
    if image and image.filename:
        ext = image.filename.lower().split(".")[-1]
        image_filename = f"{uuid.uuid4().hex}.{ext}"
        (NOTICES_DIR / image_filename).write_bytes(await image.read())

    document_filename = None
    if document and document.filename:
        ext = document.filename.lower().split(".")[-1]
        document_filename = f"{uuid.uuid4().hex}.{ext}"
        (NOTICES_DIR / document_filename).write_bytes(await document.read())

    notice = Notice(
        title=title.strip(),
        body=body,
        link_url=link_url.strip() or None,
        image_filename=image_filename,
        document_filename=document_filename,
    )
    db.add(notice)
    db.commit()

    db.add(
        ActivityLog(
            actor_user_id=_get_user_from_request(request, db).id,
            action="create",
            entity="notice",
            entity_id=str(notice.id),
            description=f"Added notice: {notice.title}",
        )
    )
    db.commit()

    return _redirect_with_flash(request, "/notices", "Notice created successfully.")


@app.post("/notices/edit/{notice_id}", response_class=HTMLResponse)
async def notices_edit(
    request: Request,
    notice_id: int,
    db: Session = Depends(get_db),
    title: str = Form(...),
    body: str = Form(...),
    link_url: str = Form(""),
    image: Optional[UploadFile] = File(None),
    document: Optional[UploadFile] = File(None),
):
    _require_admin(request, db)
    notice = db.get(Notice, notice_id)
    if not notice:
        return _redirect_with_flash(request, "/notices", "Notice not found.", "error")

    if image and image.filename:
        ext = image.filename.lower().split(".")[-1]
        notice.image_filename = f"{uuid.uuid4().hex}.{ext}"
        (NOTICES_DIR / notice.image_filename).write_bytes(await image.read())

    if document and document.filename:
        ext = document.filename.lower().split(".")[-1]
        notice.document_filename = f"{uuid.uuid4().hex}.{ext}"
        (NOTICES_DIR / notice.document_filename).write_bytes(await document.read())

    notice.title = title.strip()
    notice.body = body
    notice.link_url = link_url.strip() or None
    db.commit()

    db.add(
        ActivityLog(
            actor_user_id=_get_user_from_request(request, db).id,
            action="update",
            entity="notice",
            entity_id=str(notice_id),
            description=f"Updated notice: {notice.title}",
        )
    )
    db.commit()

    return _redirect_with_flash(request, "/notices", "Notice updated successfully.")


@app.post("/notices/delete/{notice_id}", response_class=HTMLResponse)
def notices_delete(request: Request, notice_id: int, db: Session = Depends(get_db)):
    _require_admin(request, db)
    notice = db.get(Notice, notice_id)
    if not notice:
        return _redirect_with_flash(request, "/notices", "Notice not found.", "error")

    db.delete(notice)
    db.commit()

    db.add(
        ActivityLog(
            actor_user_id=_get_user_from_request(request, db).id,
            action="delete",
            entity="notice",
            entity_id=str(notice_id),
            description=f"Deleted notice: {notice.title}",
        )
    )
    db.commit()

    return _redirect_with_flash(request, "/notices", "Notice deleted successfully.")


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, db: Session = Depends(get_db)):
    if not _get_user_from_request(request, db):
        return RedirectResponse(url="/login", status_code=303)

    settings = db.get(SchoolSettings, 1)
    if settings is None:
        settings = SchoolSettings(id=1)
    return templates.TemplateResponse(
        "settings.html",
        _template_context(request, db, settings=settings),
    )


@app.post("/settings/update", response_class=HTMLResponse)
def settings_update(
    request: Request,
    db: Session = Depends(get_db),
    school_name: str = Form(...),
    school_code: str = Form(...),
    address: str = Form(""),
    contact_info: str = Form(""),
):
    _require_admin(request, db)
    settings = db.get(SchoolSettings, 1)
    if settings is None:
        settings = SchoolSettings(id=1)
        db.add(settings)

    settings.school_name = school_name.strip()
    settings.school_code = school_code.strip()
    settings.address = address.strip()
    settings.contact_info = contact_info.strip()
    db.commit()

    db.add(
        ActivityLog(
            actor_user_id=_get_user_from_request(request, db).id,
            action="update",
            entity="settings",
            entity_id="1",
            description="Updated school settings.",
        )
    )
    db.commit()

    return _redirect_with_flash(request, "/settings", "Settings updated successfully.")



@app.get("/api/students/suggest")
def students_suggest(
    request: Request,
    db: Session = Depends(get_db),
    q: Optional[str] = None,
    class_id: Optional[str] = None,
):
    # Viewer/admin both can use search suggestions; CRUD remains protected by UI and POST handlers.
    user = _get_user_from_request(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Unauthorized")

    if not q or not q.strip():
        return {"results": []}

    qv = f"%{q.strip()}%"
    stmt = select(Student).options(selectinload(Student.school_class)).where(
        or_(
            Student.name.ilike(qv),
            Student.roll_number.ilike(qv),
            Student.father_name.ilike(qv),
        )
    )

    if class_id is not None:
        raw = str(class_id).strip()
        if raw:
            try:
                selected_class_id = int(raw)
                stmt = stmt.where(Student.class_id == selected_class_id)
            except ValueError:
                pass

    stmt = stmt.order_by(Student.name.asc()).limit(8)
    results = []
    for s in db.scalars(stmt).all():
        results.append(
            {
                "id": s.id,
                "name": s.name,
                "roll_number": s.roll_number,
                "father_name": s.father_name,
                "class_name": s.school_class.name if s.school_class else None,
            }
        )
    return {"results": results}


@app.get("/api/teachers/suggest")
def teachers_suggest(
    request: Request,
    db: Session = Depends(get_db),
    q: Optional[str] = None,
):
    user = _get_user_from_request(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Unauthorized")

    if not q or not q.strip():
        return {"results": []}

    qv = f"%{q.strip()}%"
    stmt = (
        select(Teacher)
        .where(
            or_(
                Teacher.name.ilike(qv),
                Teacher.subject.ilike(qv),
                Teacher.qualification.ilike(qv),
                Teacher.phone.ilike(qv),
                Teacher.email.ilike(qv),
            )
        )
        .order_by(Teacher.name.asc())
        .limit(8)
    )

    results = []
    for t in db.scalars(stmt).all():
        results.append(
            {
                "id": t.id,
                "name": t.name,
                "subject": t.subject,
                "qualification": t.qualification,
                "phone": t.phone,
                "email": t.email,
            }
        )
    return {"results": results}

