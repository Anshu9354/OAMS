"""
app.py - Online Assignment Management System (Flask + SQLite)

Sections in this file:
  1. App setup            5. Admin routes
  2. Database helpers     6. Teacher routes
  3. General helpers      7. Student routes
  4. Authentication       8. File downloads, error pages, start-up
Run with:  python app.py
"""
import os
import re
import secrets
import sqlite3
import smtplib
import ssl
import uuid
from datetime import datetime
from email.message import EmailMessage
from functools import wraps

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   send_from_directory, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

import config
from database.init_db import init_db

# =====================================================================
# 1. APP SETUP
# =====================================================================
app = Flask(__name__)
app.config.from_object(config)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# =====================================================================
# 2. DATABASE HELPERS
# =====================================================================
def get_db():
    """Open one SQLite connection per request (stored in Flask's g object)."""
    if "db" not in g:
        g.db = sqlite3.connect(app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row               # rows behave like dictionaries
        g.db.execute("PRAGMA foreign_keys = ON")     # enforce foreign keys
    return g.db


@app.teardown_appcontext
def close_db(error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def query_db(sql, args=(), one=False):
    """Run a SELECT. Returns a list of rows, or one row (or None) if one=True."""
    cur = get_db().execute(sql, args)
    rows = cur.fetchall()
    cur.close()
    if one:
        return rows[0] if rows else None
    return rows


def execute_db(sql, args=()):
    """Run INSERT / UPDATE / DELETE, commit, and return the new row id."""
    db = get_db()
    cur = db.execute(sql, args)
    db.commit()
    return cur.lastrowid


# =====================================================================
# 3. GENERAL HELPERS
# =====================================================================
def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def send_email(recipients, subject, body):
    """Send plain-text notifications; return sent, unconfigured, or failed."""
    settings = ("SMTP_HOST", "SMTP_USERNAME", "SMTP_PASSWORD", "SMTP_FROM")
    if not all(app.config.get(key) for key in settings):
        app.logger.warning("Email notification skipped because SMTP is not fully configured.")
        return "unconfigured"

    try:
        with smtplib.SMTP(app.config["SMTP_HOST"], app.config["SMTP_PORT"], timeout=10) as smtp:
            if app.config["SMTP_USE_TLS"]:
                smtp.starttls(context=ssl.create_default_context())
            smtp.login(app.config["SMTP_USERNAME"], app.config["SMTP_PASSWORD"])
            for recipient in recipients:
                message = EmailMessage()
                message["Subject"] = subject
                message["From"] = app.config["SMTP_FROM"]
                message["To"] = recipient
                message.set_content(body)
                smtp.send_message(message)
    except (OSError, smtplib.SMTPException, ValueError):
        app.logger.exception("Email notification delivery failed.")
        return "failed"
    return "sent"


def report_email_status(status):
    if status == "unconfigured":
        flash("The action was saved, but email notifications are not configured. Set the SMTP environment variables to enable them.", "warning")
    elif status == "failed":
        flash("The action was saved, but email delivery failed. Check the SMTP settings and server logs.", "warning")


def parse_dt(text):
    """Convert a stored date/time string to a datetime object (None if invalid)."""
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except (ValueError, TypeError):
            continue
    return None


def deadline_passed(deadline_text):
    dt = parse_dt(deadline_text)
    return dt is not None and datetime.now() > dt


def compute_status(deadline_text, submission_status=None):
    """
    Automatic status of an assignment for a student:
      has a submission -> Submitted / Late / Graded (stored in the database)
      no submission    -> Pending (deadline not over) or Not Submitted (deadline over)
    """
    if submission_status:
        return submission_status
    return "Not Submitted" if deadline_passed(deadline_text) else "Pending"


@app.template_filter("fmt_dt")
def fmt_dt(value):
    dt = parse_dt(value)
    return dt.strftime("%d %b %Y, %I:%M %p") if dt else "-"


@app.template_filter("fmt_date")
def fmt_date(value):
    dt = parse_dt(value)
    return dt.strftime("%d %b %Y") if dt else "-"


@app.template_filter("input_dt")
def input_dt(value):
    """Format a stored deadline for an <input type="datetime-local">."""
    dt = parse_dt(value)
    return dt.strftime("%Y-%m-%dT%H:%M") if dt else ""


# ---- CSRF protection (a hidden token in every POST form) -------------
def csrf_token():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(16)
    return session["csrf_token"]


app.jinja_env.globals["csrf_token"] = csrf_token


@app.before_request
def load_user_and_check_csrf():
    """Runs before every request: load the logged-in user and verify CSRF token."""
    g.user = None
    user_id = session.get("user_id")
    if user_id:
        g.user = query_db("SELECT * FROM users WHERE id = ?", (user_id,), one=True)
        if g.user is None:          # account was deleted while logged in
            session.clear()
    if request.method == "POST":
        token = session.get("csrf_token")
        if not token or token != request.form.get("csrf_token"):
            abort(400)


@app.context_processor
def inject_globals():
    """Variables available in every template."""
    return {"user": g.get("user"), "max_upload_mb": app.config["MAX_UPLOAD_MB"],
            "allowed_ext": ", ".join(sorted(e.upper() for e in app.config["ALLOWED_EXTENSIONS"]))}


# ---- File helpers ----------------------------------------------------
def check_upload(file, required=True):
    """Validate an uploaded file. Returns an error message or None."""
    if file is None or file.filename == "":
        return "Please choose a file to upload." if required else None
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in app.config["ALLOWED_EXTENSIONS"]:
        return "File type not allowed. Allowed types: " + ", ".join(sorted(app.config["ALLOWED_EXTENSIONS"])) + "."
    return None


def save_upload(file, folder):
    """Save a file with a safe, unique name. Returns (stored_name, original_name)."""
    ext = file.filename.rsplit(".", 1)[-1].lower()
    original = secure_filename(file.filename)
    if not original or "." not in original:       # e.g. a name with only non-English letters
        original = "file." + ext
    stored = uuid.uuid4().hex + "_" + original
    file.save(os.path.join(folder, stored))
    return stored, original


def remove_file(folder, stored_name):
    """Delete a file from disk, ignoring errors if it is already gone."""
    if stored_name:
        try:
            os.remove(os.path.join(folder, stored_name))
        except OSError:
            pass


# ---- Role helpers ----------------------------------------------------
def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            flash("Please log in to continue.", "warning")
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


def role_required(*roles):
    """Allow only users with one of the given roles (else 403 Forbidden)."""
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if g.user is None:
                flash("Please log in to continue.", "warning")
                return redirect(url_for("login"))
            if g.user["role"] not in roles:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


def dashboard_url(role):
    return url_for(role + "_dashboard")


def current_teacher():
    return query_db("SELECT * FROM teachers WHERE user_id = ?", (g.user["id"],), one=True)


def current_student():
    return query_db("SELECT * FROM students WHERE user_id = ?", (g.user["id"],), one=True)


# ---- User form helpers (used by register + admin pages) --------------
def validate_user_form(form, role, user_id=None, require_password=True):
    """Server-side validation for student/teacher forms. Returns list of errors."""
    errors = []
    name = form.get("name", "").strip()
    email = form.get("email", "").strip().lower()
    password = form.get("password", "")

    if len(name) < 3:
        errors.append("Name must be at least 3 characters long.")
    if not EMAIL_RE.match(email):
        errors.append("Enter a valid email address.")
    else:
        existing = query_db("SELECT id FROM users WHERE email = ?", (email,), one=True)
        if existing and existing["id"] != user_id:
            errors.append("This email address is already registered.")

    if require_password or password:
        if len(password) < 6:
            errors.append("Password must be at least 6 characters long.")
        if "confirm_password" in form and password != form.get("confirm_password", ""):
            errors.append("Passwords do not match.")

    if role == "student":
        roll_no = form.get("roll_no", "").strip()
        semester = form.get("semester", "").strip()
        if not roll_no:
            errors.append("Roll number is required.")
        else:
            row = query_db("SELECT user_id FROM students WHERE roll_no = ?", (roll_no,), one=True)
            if row and row["user_id"] != user_id:
                errors.append("This roll number already exists.")
        if not form.get("course", "").strip():
            errors.append("Course is required.")
        if not (semester.isdigit() and 1 <= int(semester) <= 12):
            errors.append("Semester must be a number between 1 and 12.")
    else:
        employee_id = form.get("employee_id", "").strip()
        if not employee_id:
            errors.append("Employee ID is required.")
        else:
            row = query_db("SELECT user_id FROM teachers WHERE employee_id = ?", (employee_id,), one=True)
            if row and row["user_id"] != user_id:
                errors.append("This employee ID already exists.")
        if not form.get("department", "").strip():
            errors.append("Department is required.")
    return errors


def create_user(role, form):
    """Insert into users + students/teachers. Returns True on success."""
    db = get_db()
    try:
        cur = db.execute(
            "INSERT INTO users (name, email, password_hash, role) VALUES (?, ?, ?, ?)",
            (form["name"].strip(), form["email"].strip().lower(),
             generate_password_hash(form["password"]), role))
        uid = cur.lastrowid
        if role == "student":
            db.execute("INSERT INTO students (user_id, roll_no, course, semester) VALUES (?, ?, ?, ?)",
                       (uid, form["roll_no"].strip(), form["course"].strip(), int(form["semester"])))
        else:
            db.execute("INSERT INTO teachers (user_id, employee_id, department) VALUES (?, ?, ?)",
                       (uid, form["employee_id"].strip(), form["department"].strip()))
        db.commit()
        return True
    except sqlite3.IntegrityError:
        db.rollback()
        return False


def update_user(user_id, role, form):
    """Update an existing student/teacher. Password changes only if one is typed."""
    db = get_db()
    try:
        db.execute("UPDATE users SET name = ?, email = ? WHERE id = ?",
                   (form["name"].strip(), form["email"].strip().lower(), user_id))
        if form.get("password"):
            db.execute("UPDATE users SET password_hash = ? WHERE id = ?",
                       (generate_password_hash(form["password"]), user_id))
        if role == "student":
            db.execute("UPDATE students SET roll_no = ?, course = ?, semester = ? WHERE user_id = ?",
                       (form["roll_no"].strip(), form["course"].strip(), int(form["semester"]), user_id))
        else:
            db.execute("UPDATE teachers SET employee_id = ?, department = ? WHERE user_id = ?",
                       (form["employee_id"].strip(), form["department"].strip(), user_id))
        db.commit()
        return True
    except sqlite3.IntegrityError:
        db.rollback()
        return False


# =====================================================================
# 4. AUTHENTICATION
# =====================================================================
@app.route("/")
def index():
    if g.user:
        return redirect(dashboard_url(g.user["role"]))
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(dashboard_url(g.user["role"]))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not email or not password:
            flash("Please enter both email and password.", "danger")
        else:
            row = query_db("SELECT * FROM users WHERE email = ?", (email,), one=True)
            if row and check_password_hash(row["password_hash"], password):
                session.clear()
                session["user_id"] = row["id"]
                session.permanent = True
                flash("Welcome back, " + row["name"] + "!", "success")
                return redirect(dashboard_url(row["role"]))
            flash("Invalid email or password.", "danger")
    return render_template("login.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if g.user:
        return redirect(dashboard_url(g.user["role"]))
    form = {}
    if request.method == "POST":
        form = request.form.to_dict()
        role = form.get("role")
        if role not in ("student", "teacher"):          # nobody can self-register as admin
            flash("Please choose a valid role.", "danger")
        else:
            errors = validate_user_form(request.form, role)
            if errors:
                for e in errors:
                    flash(e, "danger")
            elif create_user(role, request.form):
                flash("Registration successful! Please log in.", "success")
                return redirect(url_for("login"))
            else:
                flash("Could not register. Email, roll number or employee ID may already exist.", "danger")
    return render_template("register.html", form=form)


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))


# =====================================================================
# 5. ADMIN ROUTES
# =====================================================================
@app.route("/admin/dashboard")
@role_required("admin")
def admin_dashboard():
    def count(table):
        return query_db("SELECT COUNT(*) AS c FROM " + table, one=True)["c"]   # table names are fixed

    stats = {"students": count("students"), "teachers": count("teachers"),
             "subjects": count("subjects"), "assignments": count("assignments"),
             "submissions": count("submissions")}
    recent = query_db(
        """SELECT s.id, s.submitted_at, s.status, a.title, u.name AS student_name
           FROM submissions s JOIN assignments a ON a.id = s.assignment_id
           JOIN students st ON st.id = s.student_id JOIN users u ON u.id = st.user_id
           ORDER BY s.submitted_at DESC LIMIT 5""")
    return render_template("admin/dashboard.html", stats=stats, recent=recent)


# SQL used to list students / teachers (same shape, different columns)
USER_QUERIES = {
    "student": """SELECT u.id AS user_id, u.name, u.email, u.created_at,
                         x.roll_no, x.course, x.semester
                  FROM users u JOIN students x ON x.user_id = u.id
                  WHERE u.role = 'student' AND (u.name LIKE :q OR u.email LIKE :q OR x.roll_no LIKE :q)""",
    "teacher": """SELECT u.id AS user_id, u.name, u.email, u.created_at,
                         x.employee_id, x.department
                  FROM users u JOIN teachers x ON x.user_id = u.id
                  WHERE u.role = 'teacher' AND (u.name LIKE :q OR u.email LIKE :q OR x.employee_id LIKE :q)""",
}


def manage_users(role, template, endpoint):
    """Shared logic for the admin Students and Teachers pages (list + add + edit)."""
    q = request.args.get("q", "").strip()
    form, editing = {}, None

    if request.method == "POST":
        user_id = request.form.get("user_id", type=int)           # empty when adding
        if user_id and not query_db("SELECT id FROM users WHERE id = ? AND role = ?", (user_id, role), one=True):
            abort(404)
        errors = validate_user_form(request.form, role, user_id, require_password=user_id is None)
        if not errors:
            ok = update_user(user_id, role, request.form) if user_id else create_user(role, request.form)
            if ok:
                flash(role.capitalize() + (" updated." if user_id else " added."), "success")
                return redirect(url_for(endpoint))
            errors = ["Could not save: a unique value already exists."]
        for e in errors:
            flash(e, "danger")
        form, editing = request.form.to_dict(), user_id
    else:
        edit_id = request.args.get("edit", type=int)
        if edit_id:
            row = query_db(USER_QUERIES[role] + " AND u.id = :id", {"q": "%", "id": edit_id}, one=True)
            if row is None:
                abort(404)
            form, editing = dict(row), edit_id

    rows = query_db(USER_QUERIES[role] + " ORDER BY u.name", {"q": "%" + q + "%"})
    return render_template(template, rows=rows, form=form, editing=editing, q=q)


def delete_user(user_id, role):
    """Delete a student/teacher and remove all their uploaded files from disk."""
    if not query_db("SELECT id FROM users WHERE id = ? AND role = ?", (user_id, role), one=True):
        abort(404)
    sub_files, assign_files = [], []
    if role == "student":
        sub_files = query_db(
            """SELECT s.file_name FROM submissions s JOIN students st ON st.id = s.student_id
               WHERE st.user_id = ?""", (user_id,))
    else:
        assign_files = query_db(
            """SELECT a.file_name FROM assignments a JOIN teachers t ON t.id = a.teacher_id
               WHERE t.user_id = ?""", (user_id,))
        sub_files = query_db(
            """SELECT s.file_name FROM submissions s JOIN assignments a ON a.id = s.assignment_id
               JOIN teachers t ON t.id = a.teacher_id WHERE t.user_id = ?""", (user_id,))
    execute_db("DELETE FROM users WHERE id = ?", (user_id,))      # ON DELETE CASCADE removes related rows
    for r in sub_files:
        remove_file(app.config["SUBMISSION_FOLDER"], r["file_name"])
    for r in assign_files:
        remove_file(app.config["ASSIGNMENT_FOLDER"], r["file_name"])
    flash(role.capitalize() + " deleted.", "success")


@app.route("/admin/students", methods=["GET", "POST"])
@role_required("admin")
def admin_students():
    return manage_users("student", "admin/students.html", "admin_students")


@app.route("/admin/students/delete/<int:user_id>", methods=["POST"])
@role_required("admin")
def admin_delete_student(user_id):
    delete_user(user_id, "student")
    return redirect(url_for("admin_students"))


@app.route("/admin/teachers", methods=["GET", "POST"])
@role_required("admin")
def admin_teachers():
    return manage_users("teacher", "admin/teachers.html", "admin_teachers")


@app.route("/admin/teachers/delete/<int:user_id>", methods=["POST"])
@role_required("admin")
def admin_delete_teacher(user_id):
    delete_user(user_id, "teacher")
    return redirect(url_for("admin_teachers"))


@app.route("/admin/users")
@role_required("admin")
def admin_users():
    rows = query_db("SELECT id, name, email, role, created_at FROM users ORDER BY role, name")
    return render_template("admin/users.html", rows=rows)


@app.route("/admin/subjects", methods=["GET", "POST"])
@role_required("admin")
def admin_subjects():
    form, editing = {}, None
    if request.method == "POST":
        subject_id = request.form.get("subject_id", type=int)
        name = request.form.get("name", "").strip()
        code = request.form.get("code", "").strip().upper()
        errors = []
        if len(name) < 2:
            errors.append("Subject name must be at least 2 characters long.")
        if not code:
            errors.append("Subject code is required.")
        dup = query_db("SELECT id FROM subjects WHERE (name = ? OR code = ?)", (name, code))
        if any(d["id"] != subject_id for d in dup):
            errors.append("A subject with this name or code already exists.")
        if not errors:
            if subject_id:
                execute_db("UPDATE subjects SET name = ?, code = ? WHERE id = ?", (name, code, subject_id))
                flash("Subject updated.", "success")
            else:
                execute_db("INSERT INTO subjects (name, code) VALUES (?, ?)", (name, code))
                flash("Subject added.", "success")
            return redirect(url_for("admin_subjects"))
        for e in errors:
            flash(e, "danger")
        form, editing = {"name": name, "code": code}, subject_id
    else:
        edit_id = request.args.get("edit", type=int)
        if edit_id:
            row = query_db("SELECT * FROM subjects WHERE id = ?", (edit_id,), one=True)
            if row is None:
                abort(404)
            form, editing = dict(row), edit_id
    rows = query_db("""SELECT s.*, (SELECT COUNT(*) FROM assignments a WHERE a.subject_id = s.id) AS total_assignments
                       FROM subjects s ORDER BY s.name""")
    return render_template("admin/subjects.html", rows=rows, form=form, editing=editing)


@app.route("/admin/subjects/delete/<int:subject_id>", methods=["POST"])
@role_required("admin")
def admin_delete_subject(subject_id):
    used = query_db("SELECT COUNT(*) AS c FROM assignments WHERE subject_id = ?", (subject_id,), one=True)["c"]
    if used:
        flash("This subject has assignments and cannot be deleted.", "danger")
    else:
        execute_db("DELETE FROM subjects WHERE id = ?", (subject_id,))
        flash("Subject deleted.", "success")
    return redirect(url_for("admin_subjects"))


def delete_assignment_and_files(assignment_id):
    """Remove an assignment, its submissions and all related files."""
    a = query_db("SELECT file_name FROM assignments WHERE id = ?", (assignment_id,), one=True)
    if a is None:
        return False
    subs = query_db("SELECT file_name FROM submissions WHERE assignment_id = ?", (assignment_id,))
    execute_db("DELETE FROM assignments WHERE id = ?", (assignment_id,))
    remove_file(app.config["ASSIGNMENT_FOLDER"], a["file_name"])
    for s in subs:
        remove_file(app.config["SUBMISSION_FOLDER"], s["file_name"])
    return True


@app.route("/admin/assignments")
@role_required("admin")
def admin_assignments():
    q = request.args.get("q", "").strip()
    rows = query_db(
        """SELECT a.*, sub.name AS subject_name, u.name AS teacher_name,
                  (SELECT COUNT(*) FROM submissions s WHERE s.assignment_id = a.id) AS total_submissions
           FROM assignments a JOIN subjects sub ON sub.id = a.subject_id
           JOIN teachers t ON t.id = a.teacher_id JOIN users u ON u.id = t.user_id
           WHERE a.title LIKE ? ORDER BY a.created_at DESC""", ("%" + q + "%",))
    return render_template("admin/assignments.html", rows=rows, q=q)


@app.route("/admin/assignments/delete/<int:assignment_id>", methods=["POST"])
@role_required("admin")
def admin_delete_assignment(assignment_id):
    if delete_assignment_and_files(assignment_id):
        flash("Assignment and its submissions deleted.", "success")
    else:
        abort(404)
    return redirect(url_for("admin_assignments"))


@app.route("/admin/submissions")
@role_required("admin")
def admin_submissions():
    status = request.args.get("status", "").strip()
    sql = """SELECT s.*, a.title, a.max_marks, u.name AS student_name, st.roll_no, tu.name AS teacher_name
             FROM submissions s JOIN assignments a ON a.id = s.assignment_id
             JOIN students st ON st.id = s.student_id JOIN users u ON u.id = st.user_id
             JOIN teachers t ON t.id = a.teacher_id JOIN users tu ON tu.id = t.user_id"""
    args = ()
    if status in ("Submitted", "Late", "Graded"):
        sql += " WHERE s.status = ?"
        args = (status,)
    rows = query_db(sql + " ORDER BY s.submitted_at DESC", args)
    return render_template("admin/submissions.html", rows=rows, status=status)


@app.route("/admin/submissions/delete/<int:submission_id>", methods=["POST"])
@role_required("admin")
def admin_delete_submission(submission_id):
    s = query_db("SELECT file_name FROM submissions WHERE id = ?", (submission_id,), one=True)
    if s is None:
        abort(404)
    execute_db("DELETE FROM submissions WHERE id = ?", (submission_id,))
    remove_file(app.config["SUBMISSION_FOLDER"], s["file_name"])
    flash("Submission deleted.", "success")
    return redirect(url_for("admin_submissions"))


# =====================================================================
# 6. TEACHER ROUTES
# =====================================================================
@app.route("/teacher/dashboard")
@role_required("teacher")
def teacher_dashboard():
    t = current_teacher()
    row = query_db(
        """SELECT COUNT(*) AS total,
                  COALESCE(SUM(CASE WHEN s.status != 'Graded' THEN 1 ELSE 0 END), 0) AS pending,
                  COALESCE(SUM(CASE WHEN s.status = 'Graded' THEN 1 ELSE 0 END), 0) AS graded
           FROM submissions s JOIN assignments a ON a.id = s.assignment_id
           WHERE a.teacher_id = ?""", (t["id"],), one=True)
    stats = {"assignments": query_db("SELECT COUNT(*) AS c FROM assignments WHERE teacher_id = ?",
                                     (t["id"],), one=True)["c"],
             "submissions": row["total"], "pending": row["pending"], "graded": row["graded"]}
    recent = query_db(
        """SELECT s.id, s.submitted_at, s.status, a.title, u.name AS student_name
           FROM submissions s JOIN assignments a ON a.id = s.assignment_id
           JOIN students st ON st.id = s.student_id JOIN users u ON u.id = st.user_id
           WHERE a.teacher_id = ? ORDER BY s.submitted_at DESC LIMIT 5""", (t["id"],))
    return render_template("teacher/dashboard.html", stats=stats, recent=recent)


@app.route("/teacher/assignments")
@role_required("teacher")
def teacher_assignments():
    t = current_teacher()
    q = request.args.get("q", "").strip()
    subject_id = request.args.get("subject", type=int)
    sql = """SELECT a.*, sub.name AS subject_name,
                    (SELECT COUNT(*) FROM submissions s WHERE s.assignment_id = a.id) AS total_submissions,
                    (SELECT COUNT(*) FROM submissions s WHERE s.assignment_id = a.id AND s.status = 'Graded') AS graded_count
             FROM assignments a JOIN subjects sub ON sub.id = a.subject_id
             WHERE a.teacher_id = ? AND a.title LIKE ?"""
    args = [t["id"], "%" + q + "%"]
    if subject_id:
        sql += " AND a.subject_id = ?"
        args.append(subject_id)
    rows = query_db(sql + " ORDER BY a.deadline DESC", args)
    total_students = query_db("SELECT COUNT(*) AS c FROM students", one=True)["c"]
    subjects = query_db("SELECT * FROM subjects ORDER BY name")
    return render_template("teacher/assignments.html", rows=rows, subjects=subjects, q=q,
                           subject_id=subject_id, total_students=total_students,
                           deadline_passed=deadline_passed)


def validate_assignment_form(form):
    """Validate the create/edit assignment form. Returns (clean_data, errors)."""
    errors = []
    data = {
        "title": form.get("title", "").strip(),
        "description": form.get("description", "").strip(),
        "subject_id": form.get("subject_id", type=int),
        "issue_date": form.get("issue_date", "").strip(),
        "deadline": form.get("deadline", "").strip().replace("T", " "),
        "max_marks": form.get("max_marks", type=int),
        "allow_resubmit": 1 if form.get("allow_resubmit") else 0,
    }
    if len(data["title"]) < 3:
        errors.append("Title must be at least 3 characters long.")
    if len(data["description"]) < 10:
        errors.append("Description must be at least 10 characters long.")
    if not data["subject_id"] or not query_db("SELECT id FROM subjects WHERE id = ?", (data["subject_id"],), one=True):
        errors.append("Please select a valid subject.")
    issue = parse_dt(data["issue_date"])
    deadline = parse_dt(data["deadline"])
    if issue is None:
        errors.append("Enter a valid issue date.")
    if deadline is None:
        errors.append("Enter a valid submission deadline.")
    if issue and deadline and deadline <= issue:
        errors.append("The deadline must be after the issue date.")
    if not data["max_marks"] or not (1 <= data["max_marks"] <= 1000):
        errors.append("Maximum marks must be a number between 1 and 1000.")
    return data, errors


def get_own_assignment(assignment_id, teacher):
    """Fetch an assignment only if it belongs to this teacher (else 404/403)."""
    a = query_db("SELECT * FROM assignments WHERE id = ?", (assignment_id,), one=True)
    if a is None:
        abort(404)
    if a["teacher_id"] != teacher["id"]:
        abort(403)
    return a


@app.route("/teacher/assignments/create", methods=["GET", "POST"])
@role_required("teacher")
def create_assignment():
    t = current_teacher()
    form = {"issue_date": datetime.now().strftime("%Y-%m-%d"), "max_marks": 100, "allow_resubmit": 1}
    if request.method == "POST":
        data, errors = validate_assignment_form(request.form)
        file = request.files.get("file")
        file_error = check_upload(file, required=False)
        if file_error:
            errors.append(file_error)
        if not errors:
            stored = original = None
            if file and file.filename:
                stored, original = save_upload(file, app.config["ASSIGNMENT_FOLDER"])
            execute_db(
                """INSERT INTO assignments (title, description, subject_id, teacher_id, issue_date,
                   deadline, max_marks, file_name, original_name, allow_resubmit)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (data["title"], data["description"], data["subject_id"], t["id"], data["issue_date"],
                 data["deadline"], data["max_marks"], stored, original, data["allow_resubmit"]))
            recipients = query_db("SELECT email FROM users WHERE role = 'student' ORDER BY id")
            if recipients:
                status = send_email(
                    [row["email"] for row in recipients],
                    "New assignment: " + data["title"],
                    "A new assignment is available: " + data["title"] + "\n"
                    + "Deadline: " + data["deadline"] + "\n"
                    + "Maximum marks: " + str(data["max_marks"]) + "\n"
                    + "Log in to the Assignment Management System to view the instructions.")
                report_email_status(status)
            flash("Assignment created successfully.", "success")
            return redirect(url_for("teacher_assignments"))
        for e in errors:
            flash(e, "danger")
        form = dict(data, deadline=data["deadline"])
    subjects = query_db("SELECT * FROM subjects ORDER BY name")
    return render_template("teacher/create_assignment.html", form=form, subjects=subjects)


@app.route("/teacher/assignments/edit/<int:assignment_id>", methods=["GET", "POST"])
@role_required("teacher")
def edit_assignment(assignment_id):
    t = current_teacher()
    assignment = get_own_assignment(assignment_id, t)
    form = dict(assignment)
    if request.method == "POST":
        data, errors = validate_assignment_form(request.form)
        file = request.files.get("file")
        file_error = check_upload(file, required=False)
        if file_error:
            errors.append(file_error)
        if not errors:
            stored, original = assignment["file_name"], assignment["original_name"]
            if file and file.filename:                        # replace the old file
                new_stored, new_original = save_upload(file, app.config["ASSIGNMENT_FOLDER"])
                remove_file(app.config["ASSIGNMENT_FOLDER"], stored)
                stored, original = new_stored, new_original
            execute_db(
                """UPDATE assignments SET title = ?, description = ?, subject_id = ?, issue_date = ?,
                   deadline = ?, max_marks = ?, allow_resubmit = ?, file_name = ?, original_name = ?
                   WHERE id = ?""",
                (data["title"], data["description"], data["subject_id"], data["issue_date"],
                 data["deadline"], data["max_marks"], data["allow_resubmit"], stored, original, assignment_id))
            flash("Assignment updated successfully.", "success")
            return redirect(url_for("teacher_assignments"))
        for e in errors:
            flash(e, "danger")
        form = dict(assignment, **data)
    subjects = query_db("SELECT * FROM subjects ORDER BY name")
    return render_template("teacher/edit_assignment.html", form=form, assignment=assignment, subjects=subjects)


@app.route("/teacher/assignments/delete/<int:assignment_id>", methods=["POST"])
@role_required("teacher")
def delete_assignment(assignment_id):
    get_own_assignment(assignment_id, current_teacher())
    delete_assignment_and_files(assignment_id)
    flash("Assignment deleted.", "success")
    return redirect(url_for("teacher_assignments"))


@app.route("/teacher/submissions")
@role_required("teacher")
def teacher_submissions():
    t = current_teacher()
    assignment_id = request.args.get("assignment", type=int)
    status = request.args.get("status", "").strip()
    q = request.args.get("q", "").strip()
    sql = """SELECT s.*, a.title, a.max_marks, u.name AS student_name, st.roll_no
             FROM submissions s JOIN assignments a ON a.id = s.assignment_id
             JOIN students st ON st.id = s.student_id JOIN users u ON u.id = st.user_id
             WHERE a.teacher_id = ? AND (u.name LIKE ? OR st.roll_no LIKE ?)"""
    args = [t["id"], "%" + q + "%", "%" + q + "%"]
    if assignment_id:
        sql += " AND a.id = ?"
        args.append(assignment_id)
    if status in ("Submitted", "Late", "Graded"):
        sql += " AND s.status = ?"
        args.append(status)
    rows = query_db(sql + " ORDER BY s.submitted_at DESC", args)
    my_assignments = query_db("SELECT id, title FROM assignments WHERE teacher_id = ? ORDER BY title", (t["id"],))
    return render_template("teacher/submissions.html", rows=rows, my_assignments=my_assignments,
                           assignment_id=assignment_id, status=status, q=q)


@app.route("/teacher/submission/<int:submission_id>", methods=["GET", "POST"])
@role_required("teacher")
def teacher_submission(submission_id):
    t = current_teacher()
    sub = query_db(
        """SELECT s.*, a.title, a.max_marks, a.deadline, a.teacher_id, u.name AS student_name,
                  u.email AS student_email, st.roll_no
           FROM submissions s JOIN assignments a ON a.id = s.assignment_id
           JOIN students st ON st.id = s.student_id JOIN users u ON u.id = st.user_id
           WHERE s.id = ?""", (submission_id,), one=True)
    if sub is None:
        abort(404)
    if sub["teacher_id"] != t["id"]:
        abort(403)

    if request.method == "POST":
        marks_text = request.form.get("marks", "").strip()
        comment = request.form.get("feedback", "").strip()
        error = None
        if not marks_text.lstrip("-").isdigit():
            error = "Marks must be a whole number."
        elif not (0 <= int(marks_text) <= sub["max_marks"]):
            error = "Marks must be between 0 and " + str(sub["max_marks"]) + "."
        elif len(comment) > 1000:
            error = "Feedback must be 1000 characters or fewer."
        if error:
            flash(error, "danger")
        else:
            execute_db("UPDATE submissions SET marks = ?, status = 'Graded', graded_at = ? WHERE id = ?",
                       (int(marks_text), now_str(), submission_id))
            if comment:
                execute_db(
                    """INSERT INTO feedback (submission_id, teacher_id, comment) VALUES (?, ?, ?)
                       ON CONFLICT(submission_id) DO UPDATE SET comment = excluded.comment,
                       teacher_id = excluded.teacher_id, created_at = datetime('now', 'localtime')""",
                    (submission_id, t["id"], comment))
            else:
                execute_db("DELETE FROM feedback WHERE submission_id = ?", (submission_id,))
            status = send_email(
                [sub["student_email"]],
                "Assignment graded: " + sub["title"],
                "Your submission for \"" + sub["title"] + "\" has been graded.\n"
                + "Marks: " + marks_text + " / " + str(sub["max_marks"]) + "\n"
                + "Feedback: " + (comment or "No additional feedback was provided.") + "\n"
                + "Log in to the Assignment Management System to view your submission.")
            report_email_status(status)
            flash("Grade saved.", "success")
            return redirect(url_for("teacher_submission", submission_id=submission_id))

    feedback = query_db("SELECT * FROM feedback WHERE submission_id = ?", (submission_id,), one=True)
    return render_template("teacher/submission_detail.html", sub=sub, feedback=feedback)


# =====================================================================
# 7. STUDENT ROUTES
# =====================================================================
def fetch_student_assignments(student_id):
    """All issued assignments with this student's submission info and automatic status."""
    today = datetime.now().strftime("%Y-%m-%d")
    rows = query_db(
        """SELECT a.*, sub.name AS subject_name, u.name AS teacher_name,
                  s.id AS submission_id, s.status AS sub_status, s.marks
           FROM assignments a JOIN subjects sub ON sub.id = a.subject_id
           JOIN teachers t ON t.id = a.teacher_id JOIN users u ON u.id = t.user_id
           LEFT JOIN submissions s ON s.assignment_id = a.id AND s.student_id = ?
           WHERE a.issue_date <= ? ORDER BY a.deadline""", (student_id, today))
    return [dict(r, status=compute_status(r["deadline"], r["sub_status"])) for r in rows]


@app.route("/student/dashboard")
@role_required("student")
def student_dashboard():
    items = fetch_student_assignments(current_student()["id"])
    stats = {"total": len(items),
             "submitted": sum(1 for i in items if i["sub_status"]),
             "pending": sum(1 for i in items if i["status"] == "Pending"),
             "not_submitted": sum(1 for i in items if i["status"] == "Not Submitted"),
             "graded": sum(1 for i in items if i["status"] == "Graded")}
    recent = sorted(items, key=lambda i: (i["issue_date"], i["id"]), reverse=True)[:5]
    return render_template("student/dashboard.html", stats=stats, recent=recent)


@app.route("/student/assignments")
@role_required("student")
def student_assignments():
    q = request.args.get("q", "").strip().lower()
    subject_id = request.args.get("subject", type=int)
    status = request.args.get("status", "").strip()
    items = fetch_student_assignments(current_student()["id"])
    if q:
        items = [i for i in items if q in i["title"].lower()]
    if subject_id:
        items = [i for i in items if i["subject_id"] == subject_id]
    if status:
        items = [i for i in items if i["status"] == status]
    subjects = query_db("SELECT * FROM subjects ORDER BY name")
    return render_template("student/assignments.html", items=items, subjects=subjects,
                           q=request.args.get("q", ""), subject_id=subject_id, status=status)


def get_visible_assignment(assignment_id):
    """An assignment a student may see: it must exist and already be issued."""
    a = query_db(
        """SELECT a.*, sub.name AS subject_name, u.name AS teacher_name
           FROM assignments a JOIN subjects sub ON sub.id = a.subject_id
           JOIN teachers t ON t.id = a.teacher_id JOIN users u ON u.id = t.user_id
           WHERE a.id = ?""", (assignment_id,), one=True)
    if a is None or a["issue_date"] > datetime.now().strftime("%Y-%m-%d"):
        abort(404)
    return a


def submission_block_reason(assignment, submission):
    """Return a text reason why the student cannot submit now, or None if allowed."""
    if submission is not None:
        if submission["status"] == "Graded":
            return "This assignment is already graded, so it cannot be changed."
        if not assignment["allow_resubmit"]:
            return "Resubmission is not allowed for this assignment."
    if deadline_passed(assignment["deadline"]) and not app.config["ALLOW_LATE_SUBMISSION"]:
        return "The deadline has passed. Submissions are closed."
    return None


@app.route("/student/assignment/<int:assignment_id>")
@role_required("student")
def student_assignment(assignment_id):
    student = current_student()
    a = get_visible_assignment(assignment_id)
    sub = query_db("SELECT * FROM submissions WHERE assignment_id = ? AND student_id = ?",
                   (assignment_id, student["id"]), one=True)
    status = compute_status(a["deadline"], sub["status"] if sub else None)
    feedback = query_db("SELECT * FROM feedback WHERE submission_id = ?", (sub["id"],), one=True) if sub else None
    block = submission_block_reason(a, sub)
    return render_template("student/assignment_detail.html", a=a, sub=sub, status=status,
                           feedback=feedback, block=block, overdue=deadline_passed(a["deadline"]))


@app.route("/student/submit/<int:assignment_id>", methods=["GET", "POST"])
@role_required("student")
def student_submit(assignment_id):
    student = current_student()
    a = get_visible_assignment(assignment_id)
    sub = query_db("SELECT * FROM submissions WHERE assignment_id = ? AND student_id = ?",
                   (assignment_id, student["id"]), one=True)
    reason = submission_block_reason(a, sub)
    if reason:
        flash(reason, "warning")
        return redirect(url_for("student_assignment", assignment_id=assignment_id))

    if request.method == "POST":
        file = request.files.get("file")
        remarks = request.form.get("remarks", "").strip()
        error = check_upload(file)
        if not error and len(remarks) > 500:
            error = "Remarks must be 500 characters or fewer."
        if error:
            flash(error, "danger")
        else:
            late = deadline_passed(a["deadline"])
            status = "Late" if late else "Submitted"
            stored, original = save_upload(file, app.config["SUBMISSION_FOLDER"])
            if sub is None:
                execute_db(
                    """INSERT INTO submissions (assignment_id, student_id, file_name, original_name,
                       remarks, submitted_at, is_late, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (assignment_id, student["id"], stored, original, remarks, now_str(), int(late), status))
                flash("Assignment submitted successfully." + (" (Marked as late)" if late else ""), "success")
            else:                                             # resubmission replaces the old file
                remove_file(app.config["SUBMISSION_FOLDER"], sub["file_name"])
                execute_db(
                    """UPDATE submissions SET file_name = ?, original_name = ?, remarks = ?, submitted_at = ?,
                       is_late = ?, status = ?, attempts = attempts + 1 WHERE id = ?""",
                    (stored, original, remarks, now_str(), int(late), status, sub["id"]))
                flash("Assignment resubmitted successfully.", "success")
            teacher = query_db(
                """SELECT u.email FROM assignments a
                   JOIN teachers t ON t.id = a.teacher_id
                   JOIN users u ON u.id = t.user_id WHERE a.id = ?""",
                (assignment_id,), one=True)
            student_user = query_db("SELECT name FROM users WHERE id = ?", (g.user["id"],), one=True)
            mail_status = send_email(
                [teacher["email"]],
                "New submission: " + a["title"],
                student_user["name"] + " submitted " + a["title"]
                + (" (late)." if late else ".") + "\n"
                + "Log in to the Assignment Management System to review the submission.")
            report_email_status(mail_status)
            return redirect(url_for("student_assignment", assignment_id=assignment_id))
    return render_template("student/submit_assignment.html", a=a, sub=sub, overdue=deadline_passed(a["deadline"]))


@app.route("/student/submissions")
@role_required("student")
def student_submissions():
    rows = query_db(
        """SELECT s.*, a.title, a.max_marks, a.deadline, sub.name AS subject_name
           FROM submissions s JOIN assignments a ON a.id = s.assignment_id
           JOIN subjects sub ON sub.id = a.subject_id
           WHERE s.student_id = ? ORDER BY s.submitted_at DESC""", (current_student()["id"],))
    return render_template("student/submissions.html", rows=rows)


@app.route("/student/submission/<int:submission_id>")
@role_required("student")
def student_submission(submission_id):
    sub = query_db(
        """SELECT s.*, a.title, a.max_marks, a.deadline, a.id AS assignment_id, sub.name AS subject_name
           FROM submissions s JOIN assignments a ON a.id = s.assignment_id
           JOIN subjects sub ON sub.id = a.subject_id WHERE s.id = ?""", (submission_id,), one=True)
    if sub is None:
        abort(404)
    if sub["student_id"] != current_student()["id"]:
        abort(403)
    feedback = query_db(
        """SELECT f.*, u.name AS teacher_name FROM feedback f JOIN teachers t ON t.id = f.teacher_id
           JOIN users u ON u.id = t.user_id WHERE f.submission_id = ?""", (submission_id,), one=True)
    return render_template("student/submission_detail.html", sub=sub, feedback=feedback)


# =====================================================================
# 8. FILE DOWNLOADS, ERROR PAGES, START-UP
# =====================================================================
@app.route("/download/assignment/<int:assignment_id>")
@login_required
def download_assignment(assignment_id):
    a = query_db("SELECT file_name, original_name, issue_date, teacher_id FROM assignments WHERE id = ?",
                 (assignment_id,), one=True)
    if a is None or not a["file_name"]:
        abort(404)
    if g.user["role"] == "teacher" and a["teacher_id"] != current_teacher()["id"]:
        abort(403)
    if g.user["role"] == "student" and a["issue_date"] > datetime.now().strftime("%Y-%m-%d"):
        abort(404)
    return send_from_directory(app.config["ASSIGNMENT_FOLDER"], a["file_name"],
                               as_attachment=True, download_name=a["original_name"])


@app.route("/download/submission/<int:submission_id>")
@login_required
def download_submission(submission_id):
    s = query_db(
        """SELECT s.file_name, s.original_name, s.student_id, a.teacher_id
           FROM submissions s JOIN assignments a ON a.id = s.assignment_id WHERE s.id = ?""",
        (submission_id,), one=True)
    if s is None:
        abort(404)
    role = g.user["role"]
    allowed = (role == "admin"
               or (role == "teacher" and s["teacher_id"] == current_teacher()["id"])
               or (role == "student" and s["student_id"] == current_student()["id"]))
    if not allowed:
        abort(403)
    return send_from_directory(app.config["SUBMISSION_FOLDER"], s["file_name"],
                               as_attachment=True, download_name=s["original_name"])


ERROR_MESSAGES = {
    400: "The request could not be verified. Your session may have expired - go back, refresh the page and try again.",
    403: "You do not have permission to open this page.",
    404: "The page or record you are looking for does not exist.",
    413: "The file is too large. The maximum upload size is " + str(config.MAX_UPLOAD_MB) + " MB.",
    500: "Something went wrong on the server. Please try again.",
}


def make_error_handler(code):
    def handler(error):
        return render_template("error.html", code=code, message=ERROR_MESSAGES[code]), code
    return handler


for _code in ERROR_MESSAGES:
    app.register_error_handler(_code, make_error_handler(_code))

# Create folders, tables and sample data if they do not exist yet
init_db()

if __name__ == "__main__":
    app.run(debug=app.config["DEBUG"])
