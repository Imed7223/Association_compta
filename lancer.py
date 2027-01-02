import os
import threading
import webbrowser
from pathlib import Path

# Les justificatifs restent hors du programme (conservés lors des mises à jour).
dossier = Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'ComptaSimple'
dossier.mkdir(parents=True, exist_ok=True)
os.environ['COMPTA_DATA_DIR'] = str(dossier)
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')

try:
    tesseract = Path(r'C:\Program Files\Tesseract-OCR\tesseract.exe')
    if tesseract.is_file():
        os.environ.setdefault('TESSERACT_CMD', str(tesseract))

    import django
    from django.core.management import call_command

    django.setup()
    call_command('migrate', interactive=False)
    threading.Timer(2, webbrowser.open, ['http://127.0.0.1:8000/']).start()
    call_command('runserver', '127.0.0.1:8000', use_reloader=False)
except Exception:
    import traceback

    error = traceback.format_exc()
    error_file = dossier / 'startup-error.log'
    error_file.write_text(error, encoding='utf-8')
    print(f'Erreur de démarrage. Détails enregistrés dans : {error_file}')
    print(error)
    try:
        input('Appuyez sur Entrée pour fermer...')
    except EOFError:
        pass
    raise
