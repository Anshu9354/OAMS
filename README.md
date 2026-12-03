# Online Assignment Management System

A web application where **teachers create assignments**, **students submit their solutions**, and teachers **grade the work and give feedback**. An **admin** manages users and subjects. Built with Python, Flask and SQLite as a BCA major project.

## Features

- Registration, login, logout, session management (2-hour sessions)
- Three roles with role-based access control: Admin, Teacher, Student
- Admin: dashboard statistics, add/edit/delete students and teachers, manage subjects, view all users, assignments and submissions
- Teacher: create/edit/delete assignments (title, instructions, subject, issue date, deadline, maximum marks, reference file), view and download submissions, grade with marks and feedback
- Student: dashboard, search/filter assignments, download reference files, upload solutions, resubmit (if allowed and not yet graded), view marks, feedback and submission history
- Automatic status: **Pending, Submitted, Late, Graded, Not Submitted**
- File upload/download with extension check, size limit and secure file names
- Flash messages, server-side validation, custom error pages (400, 403, 404, 413, 500)
- Optional email notifications: students are notified about new assignments, teachers about submissions, and students when their work is graded
- Security: hashed passwords, CSRF tokens on every form, authorization checks on every route and download

## Technologies Used

Python 3, Flask, Jinja2, SQLite (`sqlite3` module), Werkzeug (password hashing, safe file names), HTML5, CSS3, a little JavaScript.

## System Requirements

- Python 3.9 or newer
- Any modern web browser
- About 50 MB of free disk space

## Installation Steps

### 1. Create a virtual environment
```bash
python -m venv venv
```

### 2. Activate it

Windows:
```bash
venv\Scripts\activate
```
Linux / macOS:
```bash
source venv/bin/activate
```

### 3. Install dependencies
```bash
pip install -r requirements.txt
```

### 4. Initialize the database
```bash
python database/init_db.py
```
This creates `database.db`, all tables, the default admin and sample data. (`python app.py` also does this automatically on first start.) To wipe everything and start again: `python database/init_db.py --reset`.

### 5. Run the project
```bash
python app.py
```
Open **http://127.0.0.1:5000** in your browser.

### Optional: configure email notifications

Set these environment variables before starting the app. Notifications use SMTP with STARTTLS enabled by default; use an app-specific password if your mail provider requires one.

PowerShell:
```powershell
$env:SMTP_HOST = "smtp.example.com"
$env:SMTP_PORT = "587"
$env:SMTP_USERNAME = "your-account@example.com"
$env:SMTP_PASSWORD = "your-mail-app-password"
$env:SMTP_FROM = "your-account@example.com"
$env:SMTP_USE_TLS = "true"
python app.py
```

Set equivalent environment variables in your deployment environment. Email delivery is optional: if SMTP is not configured or delivery fails, the assignment/submission/grade is still saved and the app reports the notification issue.

## Default Login Credentials

| Role    | Email               | Password     |
|---------|---------------------|--------------|
| Admin   | admin@oams.com      | Admin@123    |
| Teacher | teacher1@oams.com   | Teacher@123  |
| Teacher | teacher2@oams.com   | Teacher@123  |
| Student | student1@oams.com   | Student@123  |
| Student | student2@oams.com   | Student@123  |
| Student | student3@oams.com   | Student@123  |

Change these passwords (and `SECRET_KEY` in `config.py`) before using the system for real.

## Project Structure

```text
Online-Assignment-Management-System/
├── app.py                  # All routes and logic
├── config.py               # Settings (paths, upload limits, secret key)
├── requirements.txt
├── README.md
├── database.db             # Created automatically
├── database/init_db.py     # Tables + sample data
├── uploads/assignments/    # Teacher files
├── uploads/submissions/    # Student files
├── templates/              # base, login, register, error, _macros + admin/ teacher/ student/
├── static/css/style.css
├── static/js/script.js
└── tests/smoke_test.py     # Automatic end-to-end test
```

Database tables: `users`, `students`, `teachers`, `subjects`, `assignments`, `submissions`, `feedback`.

## User Roles

- **Admin** - created only by the setup script. Manages students, teachers, subjects; views everything; can delete assignments and submissions.
- **Teacher** - registers or is added by admin. Works only with their own assignments and the submissions to them.
- **Student** - registers or is added by admin. Sees issued assignments, and only their own submissions.

## Testing

```bash
python tests/smoke_test.py
```
Runs 56 checks (login, roles, CRUD, uploads, grading, access control) on a temporary database.

## Common Errors and Solutions

| Problem | Solution |
|---|---|
| `ModuleNotFoundError: No module named 'flask'` | Activate the virtual environment, then `pip install -r requirements.txt` |
| `venv\Scripts\activate` is blocked on Windows PowerShell | Run `Set-ExecutionPolicy -Scope Process RemoteSigned`, or use Command Prompt |
| `Address already in use` | Another program uses port 5000. Close it, or change `app.run(...)` to `app.run(port=5001)` |
| "File too large" (413) | Files must be 16 MB or smaller (`MAX_UPLOAD_MB` in `config.py`) |
| "File type not allowed" | Use PDF, DOC, DOCX, PPT, PPTX, XLS, XLSX or ZIP |
| Error 400 after a long idle time | The session expired; refresh the page and try again |
| Want a clean database | `python database/init_db.py --reset` |

## Future Enhancements

Email/SMS deadline reminders, class/section-wise assignments, plagiarism check, password reset by email, group assignments, marks reports exported to PDF/Excel, rich-text instructions, REST API and mobile app.
