"""Password hashers used only when running the automated test suite.

The production default (PBKDF2-SHA256 with Django's full iteration count) is
too slow for a suite that logs users in hundreds of times. This subclass keeps
the real PBKDF2-SHA256 algorithm and salt, with fewer iterations, and is
selected by ``config.settings`` only when ``test``/``pytest`` is on the command
line. ``manage.py runserver``, ``seed_demo`` and every live process keep the
production hasher.
"""
from django.contrib.auth.hashers import PBKDF2PasswordHasher


class FastPBKDF2PasswordHasher(PBKDF2PasswordHasher):
    iterations = 1000
