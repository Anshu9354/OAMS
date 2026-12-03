"""
config.py - Central place for all project settings.
Flask reads every UPPERCASE variable here via app.config.from_object(config).
"""
import os
from datetime import timedelta

# Folder that contains this file (the project root)
BASE_DIR = os.path.abspath(os.path.dirname(__file__))

# Secret key signs the session cookie. Change it before real deployment,
# or set the SECRET_KEY environment variable.
SECRET_KEY = os.environ.get("SECRET_KEY", "change-this-secret-key-before-deployment")

# SQLite database file
DATABASE = os.path.join(BASE_DIR, "database.db")

# Upload folders
UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")
ASSIGNMENT_FOLDER = os.path.join(UPLOAD_FOLDER, "assignments")   # teacher files
SUBMISSION_FOLDER = os.path.join(UPLOAD_FOLDER, "submissions")   # student files

# Allowed file types and maximum upload size (16 MB)
ALLOWED_EXTENSIONS = {"pdf", "doc", "docx", "ppt", "pptx", "xls", "xlsx", "zip"}
MAX_UPLOAD_MB = 16
MAX_CONTENT_LENGTH = MAX_UPLOAD_MB * 1024 * 1024

# Session settings
PERMANENT_SESSION_LIFETIME = timedelta(hours=2)
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"

# If True, students can still submit after the deadline (marked "Late")
ALLOW_LATE_SUBMISSION = True

# Turn debug OFF when deploying
DEBUG = True

# Optional SMTP settings for assignment and submission notifications.
SMTP_HOST = os.environ.get("SMTP_HOST", "")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USERNAME = os.environ.get("SMTP_USERNAME", "")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
SMTP_FROM = os.environ.get("SMTP_FROM", "")
SMTP_USE_TLS = os.environ.get("SMTP_USE_TLS", "true").strip().lower() in ("1", "true", "yes")
