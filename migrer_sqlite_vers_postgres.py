import argparse
import os
import shutil
import tempfile
from pathlib import Path

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')

import django

django.setup()

from django.apps import apps
from django.conf import settings
from django.core.management import call_command
from django.db import connections
from django.db.utils import OperationalError


def _verifier_base_vide():
    modeles_exclus = {
        ('contenttypes', 'ContentType'),
        ('auth', 'Permission'),
        ('sessions', 'Session'),
    }
    for modele in apps.get_models():
        if (modele._meta.app_label, modele.__name__) in modeles_exclus:
            continue
        if modele._default_manager.using('default').exists():
            raise RuntimeError(
                'La base PostgreSQL contient déjà des données '
                f'({modele._meta.label}). Transfert annulé.'
            )


def _verifier_conflits_media(source_media, destination_media):
    if not source_media.exists():
        return
    for fichier_source in source_media.rglob('*'):
        if not fichier_source.is_file():
            continue
        fichier_destination = destination_media / fichier_source.relative_to(source_media)
        if fichier_destination.exists() and fichier_source.read_bytes() != fichier_destination.read_bytes():
            raise RuntimeError(
                f'Le fichier {fichier_destination} existe déjà avec un contenu différent.'
            )


def _copier_media(source_media, destination_media):
    if not source_media.exists():
        return
    for fichier_source in source_media.rglob('*'):
        if not fichier_source.is_file():
            continue
        fichier_destination = destination_media / fichier_source.relative_to(source_media)
        if not fichier_destination.exists():
            fichier_destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(fichier_source, fichier_destination)


def main():
    parser = argparse.ArgumentParser(
        description='Transfère les données et justificatifs SQLite vers PostgreSQL.'
    )
    parser.add_argument(
        '--sqlite-path',
        type=Path,
        default=settings.APP_DATA_DIR / 'db.sqlite3',
        help='Chemin vers db.sqlite3 (par défaut : COMPTA_DATA_DIR/db.sqlite3).',
    )
    args = parser.parse_args()
    sqlite_path = args.sqlite_path.expanduser().resolve()
    if not sqlite_path.is_file():
        raise FileNotFoundError(f'Base SQLite introuvable : {sqlite_path}')

    source_media = sqlite_path.parent / 'media'
    destination_media = Path(settings.MEDIA_ROOT)
    _verifier_conflits_media(source_media, destination_media)

    settings.DATABASES['sqlite_source'] = connections.configure_settings({
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': sqlite_path,
        },
    })['default']

    with tempfile.TemporaryDirectory(prefix='compta-migration-') as temporary_directory:
        fixture_path = Path(temporary_directory) / 'donnees.json'
        with fixture_path.open('w', encoding='utf-8') as fixture_file:
            call_command(
                'dumpdata',
                database='sqlite_source',
                stdout=fixture_file,
                natural_foreign=True,
                natural_primary=True,
                exclude=['contenttypes', 'auth.permission', 'sessions'],
            )

        try:
            call_command('migrate', interactive=False)
            _verifier_base_vide()
            _copier_media(source_media, destination_media)
            call_command('loaddata', str(fixture_path), database='default')
        except OperationalError as exc:
            raise RuntimeError(
                'Connexion à PostgreSQL impossible. Vérifiez DATABASE_URL et '
                'que le serveur PostgreSQL est accessible.'
            ) from exc

    print('Transfert SQLite vers PostgreSQL terminé.')


if __name__ == '__main__':
    main()
