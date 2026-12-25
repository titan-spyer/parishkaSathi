"""
Django settings for Exam Buddy (zero-database, Google Drive-backed architecture).
"""
import os
import re
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(env_path: Path) -> None:
    """Lightweight zero-dependency loader for local .env files."""
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if (value.startswith('"') and value.endswith('"')) or (
            value.startswith("'") and value.endswith("'")
        ):
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


def _clean_drive_url(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    match = re.search(r"https?://[^\s\)\]]+", value)
    return match.group(0) if match else value


def _clean_folder_id(value: str) -> str:
    value = value.strip()
    match = re.search(r"/folders/([A-Za-z0-9_-]+)", value)
    return match.group(1) if match else value


_load_dotenv(BASE_DIR / ".env")

SECRET_KEY = os.environ.get(
    "DJANGO_SECRET_KEY",
    "django-insecure-exam-buddy-dev-key-change-in-production",
)

DEBUG = os.environ.get("DJANGO_DEBUG", "True").lower() in ("1", "true", "yes")

ALLOWED_HOSTS = [
    h.strip()
    for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
    if h.strip()
]

# No database-backed apps (no admin, auth, contenttypes, or sessions).
INSTALLED_APPS = [
    "django.contrib.staticfiles",
    "core",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "exam_buddy.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "core.context_processors.drive_meta",
            ],
        },
    },
]

WSGI_APPLICATION = "exam_buddy.wsgi.application"
ASGI_APPLICATION = "exam_buddy.asgi.application"

# Deliberately empty: Exam Buddy stores all syllabus, notes, and mock test files in Google Drive.
DATABASES = {}

# In-memory cache to minimize Google Drive API requests at zero extra cost.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "exam-buddy-gdrive-cache",
    }
}

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

# Google Drive configuration (read-only access enforced by app & Drive permissions)
GDRIVE_ROOT_FOLDER_ID = _clean_folder_id(os.environ.get("GDRIVE_ROOT_FOLDER_ID", ""))
GDRIVE_PUBLIC_FOLDER_URL = _clean_drive_url(os.environ.get("GDRIVE_PUBLIC_FOLDER_URL", ""))
GDRIVE_API_KEY = os.environ.get("GDRIVE_API_KEY", "").strip()
GDRIVE_SERVICE_ACCOUNT_FILE = os.environ.get("GDRIVE_SERVICE_ACCOUNT_FILE", "").strip()
GDRIVE_SERVICE_ACCOUNT_JSON = os.environ.get("GDRIVE_SERVICE_ACCOUNT_JSON", "").strip()
# Optional OAuth2 user credentials for uploading to personal Google Drive folders
GDRIVE_OAUTH_CLIENT_ID = os.environ.get("GDRIVE_OAUTH_CLIENT_ID", "").strip()
GDRIVE_OAUTH_CLIENT_SECRET = os.environ.get("GDRIVE_OAUTH_CLIENT_SECRET", "").strip()
GDRIVE_OAUTH_REFRESH_TOKEN = os.environ.get("GDRIVE_OAUTH_REFRESH_TOKEN", "").strip()
GDRIVE_CACHE_TTL = int(os.environ.get("GDRIVE_CACHE_TTL", "300"))

# Zero-database Admin Portal authentication (set these in .env)
ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "").strip()
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
ADMIN_COOKIE_NAME = "eb_admin_session"
ADMIN_SESSION_MAX_AGE = int(os.environ.get("ADMIN_SESSION_MAX_AGE", str(8 * 60 * 60)))
ADMIN_MAX_LOGIN_ATTEMPTS = int(os.environ.get("ADMIN_MAX_LOGIN_ATTEMPTS", "5"))
ADMIN_LOCKOUT_SECONDS = int(os.environ.get("ADMIN_LOCKOUT_SECONDS", str(15 * 60)))
ADMIN_TRUST_X_FORWARDED_FOR = os.environ.get("ADMIN_TRUST_X_FORWARDED_FOR", "False").lower() in ("1", "true", "yes")
ADMIN_COOKIE_SECURE = os.environ.get("ADMIN_COOKIE_SECURE", str(not DEBUG)).lower() in ("1", "true", "yes")
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "25"))
ALLOWED_UPLOAD_EXTENSIONS = (
    ".pdf",
    ".doc",
    ".docx",
    ".ppt",
    ".pptx",
    ".xls",
    ".xlsx",
    ".txt",
    ".md",
    ".csv",
    ".json",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
)

# Production security & HTTPS polish (enabled automatically when DJANGO_DEBUG=False)
IS_DEFAULT_SECRET_KEY = SECRET_KEY == "django-insecure-exam-buddy-dev-key-change-in-production"
SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", str(not DEBUG)).lower() in ("1", "true", "yes")
CSRF_COOKIE_SECURE = os.environ.get("CSRF_COOKIE_SECURE", str(not DEBUG)).lower() in ("1", "true", "yes")
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
SECURE_SSL_REDIRECT = os.environ.get("DJANGO_SECURE_SSL_REDIRECT", str(not DEBUG)).lower() in ("1", "true", "yes")
SECURE_HSTS_SECONDS = int(os.environ.get("DJANGO_HSTS_SECONDS", str(31536000 if not DEBUG else 0)))
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG
if os.environ.get("DJANGO_BEHIND_PROXY", "False").lower() in ("1", "true", "yes"):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
