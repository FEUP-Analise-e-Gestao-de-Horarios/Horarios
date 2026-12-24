import os
from pathlib import Path

# ── Paths ────────────────────────────────────────────────────────────────────
# backend/src/config/settings/base.py → resolve each level explicitly
SRC_DIR = Path(__file__).resolve().parent.parent.parent  # backend/src/
BACKEND_DIR = SRC_DIR.parent  # backend/
ROOT_DIR = BACKEND_DIR.parent  # project root
DB_DIR = ROOT_DIR / "databases"
PROJECTS_DB_PATH = DB_DIR / "projects"


# ── Networking ───────────────────────────────────────────────────────────────
ALLOWED_HOSTS = os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
ASGI_APPLICATION = "src.config.asgi.application"


# ── Django ───────────────────────────────────────────────────────────────────
SECRET_KEY = os.environ.get("SECRET_KEY")

INSTALLED_APPS = [
    "daphne",
    "django.contrib.auth",
    "django.contrib.admin",
    "django.contrib.sessions",
    "django.contrib.contenttypes",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "src.core",
    "src.users",
    "src.login",
    "src.projects",
]

MIDDLEWARE = [
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.gzip.GZipMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]


# ── Pages ────────────────────────────────────────────────────────────────────
ROOT_URLCONF = "src.config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [
            SRC_DIR / "templates",
            SRC_DIR / "static" / "frontend",  # Vite build output — for spa_view's index.html
        ],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]


# ── Database ─────────────────────────────────────────────────────────────────
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DB_DIR / "db.sqlite3",
    },
}


# ── Internationalization ──────────────────────────────────────────────────────
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True


# ── Users ─────────────────────────────────────────────────────────────────────
AUTH_USER_MODEL = "users.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]


# ── Static files ──────────────────────────────────────────────────────────────
STATIC_URL = "static/"
STATIC_ROOT = SRC_DIR / "staticfiles"
# ``static`` holds the Vite build output, which only exists once the frontend
# has been built; skip it otherwise to avoid a staticfiles.W004 warning.
STATICFILES_DIRS = [SRC_DIR / "static"] if (SRC_DIR / "static").is_dir() else []


# ── Email ─────────────────────────────────────────────────────────────────────
# The SMTP account doubles as the sender address of outgoing mail.
EMAIL_SENDER = os.environ.get("EMAIL_HOST_USER", "")
MAILERS = {
    "default": {
        "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
        "OPTIONS": {
            "host": os.environ.get("EMAIL_HOST", "smtp.gmail.com"),
            "port": int(os.environ.get("EMAIL_PORT", "587")),
            "username": EMAIL_SENDER,
            "password": os.environ.get("EMAIL_HOST_PASSWORD", ""),
            "use_tls": os.environ.get("EMAIL_USE_TLS", "True") == "True",
        },
    },
}
