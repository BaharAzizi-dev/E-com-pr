"""
Django settings for config project.
"""
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / '.env')

SECRET_KEY = os.getenv('DJANGO_SECRET_KEY', 'dev-secret-key-change-in-production')
DEBUG = os.getenv('DJANGO_DEBUG', 'True').lower() in ('1', 'true', 'yes')
ALLOWED_HOSTS = [h.strip() for h in os.getenv('DJANGO_ALLOWED_HOSTS', 'localhost,127.0.0.1').split(',') if h.strip()]

if not DEBUG and SECRET_KEY == 'dev-secret-key-change-in-production':
    raise RuntimeError('Refusing to start with the default dev SECRET_KEY when DEBUG is off.')

# Production-only transport security (SEC-06). Local development runs on plain
# HTTP, so every switch below stays off while DEBUG is on. When DEBUG is off the
# app redirects HTTP to HTTPS and tells browsers to keep using HTTPS.
SECURE_SSL_REDIRECT = not DEBUG
SECURE_HSTS_SECONDS = 31536000 if not DEBUG else 0  # one year
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG
SECURE_HSTS_PRELOAD = not DEBUG

INSTALLED_APPS = [
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'accounts',
    'core',
    'catalog',
    'inventory',
    'cart',
    'orders',
    'payments',
    'ledger',
    'refunds',
    'wallet',
    'reports',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'core.middleware.RequestIDMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'core.context_processors.user_roles',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.getenv('DB_NAME', 'dorm_marketplace'),
        'USER': os.getenv('DB_USER', 'postgres'),
        'PASSWORD': os.getenv('DB_PASSWORD', ''),
        'HOST': os.getenv('DB_HOST', 'localhost'),
        'PORT': os.getenv('DB_PORT', '5432'),
    }
}

# Keep the real PBKDF2-SHA256 hasher but with fewer iterations during the
# automated test run only. Production and demo processes use Django's default
# full-strength hasher.
if 'test' in sys.argv or any('pytest' in str(arg).lower() for arg in sys.argv):
    PASSWORD_HASHERS = ['accounts.hashers.FastPBKDF2PasswordHasher']

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
        'OPTIONS': {'min_length': 8},
    },
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
    {'NAME': 'accounts.password_validation.PhonePasswordValidator'},
]

LANGUAGE_CODE = 'fa-ir'
TIME_ZONE = 'Asia/Tehran'
USE_I18N = True
USE_TZ = True

STATIC_URL = 'static/'
STATICFILES_DIRS = [BASE_DIR / 'static'] if (BASE_DIR / 'static').exists() else []

PRIVATE_UPLOADS_ROOT = Path(os.getenv('PRIVATE_UPLOADS_ROOT', str(BASE_DIR / 'private_uploads')))
PRIVATE_UPLOADS_ROOT.mkdir(parents=True, exist_ok=True)
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 25_000_000
IMAGE_MAX_SIDE = 1600

AUTH_USER_MODEL = 'core.User'

AUTHENTICATION_BACKENDS = [
    'accounts.backends.PhoneBackend',
]

LOGIN_URL = '/accounts/login/'

# Sessions: short-lived, http-only, Lax. Short age (15 min) limits exposure.
SESSION_COOKIE_AGE = 900
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
SESSION_COOKIE_SECURE = not DEBUG

CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SECURE = not DEBUG

TRUSTED_PROXY_COUNT = int(os.getenv('TRUSTED_PROXY_COUNT', '0'))

PAYMENT_MODE = os.getenv('PAYMENT_MODE', 'mock').lower()

# Mock-only features. They default to on in mock mode and off in live mode.
# `core/startup.py` refuses to start if either is explicitly enabled in live
# mode, and `config/urls.py` only registers the Dev Inbox when it is enabled.
DEV_INBOX_ENABLED = os.getenv(
    'DEV_INBOX_ENABLED', 'true' if PAYMENT_MODE == 'mock' else 'false'
).lower() in ('1', 'true', 'yes')
MOCK_PAYMENT_GATEWAY_ENABLED = os.getenv(
    'MOCK_PAYMENT_GATEWAY_ENABLED', 'false'
).lower() in ('1', 'true', 'yes')

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'structured': {
            '()': 'core.logging_filters.JsonFormatter',
        },
    },
    'filters': {
        'request_id': {
            '()': 'core.logging_filters.RequestIDFilter',
        },
        'redact': {
            '()': 'core.logging_filters.RedactSecretsFilter',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'structured',
            'filters': ['request_id', 'redact'],
        },
    },
    'root': {
        'handlers': ['console'],
        'level': os.getenv('LOG_LEVEL', 'INFO'),
    },
}
