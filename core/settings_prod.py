import os

from .settings import *  # noqa: F401,F403
from .settings import MIDDLEWARE

DEBUG = False

DOMAIN = os.environ['DOMAIN']
ALLOWED_HOSTS = [DOMAIN]
CSRF_TRUSTED_ORIGINS = [f'https://{DOMAIN}']

# HTTPS est géré par Caddy, placé devant Django
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True

# Fichiers statiques servis par WhiteNoise
MIDDLEWARE = list(MIDDLEWARE)
MIDDLEWARE.insert(1, 'whitenoise.middleware.WhiteNoiseMiddleware')
