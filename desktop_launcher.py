import os
from pathlib import Path
import socket
import threading
import time
import urllib.error
import urllib.request
import webbrowser


def _port_libre():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def _ouvrir_navigateur(url):
    for _ in range(60):
        try:
            with urllib.request.urlopen(url, timeout=1):
                webbrowser.open(url)
                return
        except (urllib.error.URLError, TimeoutError):
            time.sleep(0.5)
    print(f"Le serveur n'a pas répondu. Ouvrez cette adresse manuellement : {url}")


def main():
    app_dir = Path(__file__).resolve().parent
    data_dir = Path(os.environ.get('COMPTA_DATA_DIR', Path.home() / 'ComptaAssociation' / 'Data'))
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / 'media').mkdir(exist_ok=True)
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')

    import sys
    sys.path.insert(0, str(app_dir))

    import django
    django.setup()

    from django.core.management import call_command

    print(f"Fichiers locaux : {data_dir}")
    call_command('migrate', interactive=False)
    port = _port_libre()
    url = f'http://127.0.0.1:{port}/inscription/'
    threading.Thread(target=_ouvrir_navigateur, args=(url,), daemon=True).start()
    print(f"Comptabilité disponible : {url}")
    print("Gardez cette fenêtre ouverte pendant l'utilisation du logiciel.")
    call_command('runserver', f'127.0.0.1:{port}', '--noreload')


if __name__ == '__main__':
    main()
