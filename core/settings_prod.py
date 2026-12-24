import os

from .settings import *  # noqa: F401,F403
from .settings import MIDDLEWARE

DEBUG = False

# Accepte DOMAIN et le domaine fourni automatiquement par Railway
ALLOWED_HOSTS = []
for name in ('DOMAIN', 'RAILWAY_PUBLIC_DOMAIN'):
    value = os.environ.get(name, '').strip().strip('"\'')
    value = value.removeprefix('https://').removeprefix('http://').rstrip('/')
    if value:
        ALLOWED_HOSTS.append(value)
CSRF_TRUSTED_ORIGINS = [f'https://{host}' for host in ALLOWED_HOSTS]

# HTTPS est géré par Caddy, placé devant Django
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True

# Fichiers statiques servis par WhiteNoise
MIDDLEWARE = list(MIDDLEWARE)
MIDDLEWARE.insert(1, 'whitenoise.middleware.WhiteNoiseMiddleware')
