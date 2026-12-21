import os
import shutil
from pathlib import Path


def _configurer_tesseract(pytesseract):
    try:
        from django.conf import settings
        cmd = getattr(settings, 'TESSERACT_CMD', None)
    except Exception:
        cmd = None
    cmd = cmd or os.environ.get('TESSERACT_CMD') or shutil.which('tesseract')
    if not cmd and os.name == 'nt':
        executables = [
            Path(dossier) / 'Tesseract-OCR' / 'tesseract.exe'
            for variable in ('ProgramFiles', 'ProgramFiles(x86)')
            if (dossier := os.environ.get(variable))
        ]
        if local_app_data := os.environ.get('LOCALAPPDATA'):
            executables.append(Path(local_app_data) / 'Programs' / 'Tesseract-OCR' / 'tesseract.exe')
        if profile := os.environ.get('USERPROFILE'):
            executables.append(Path(profile) / 'Documents' / 'Tesseract-OCR' / 'tesseract.exe')
            executables.append(Path(profile) / 'scoop' / 'apps' / 'tesseract' / 'current' / 'tesseract.exe')
        cmd = next((str(executable) for executable in executables if executable.is_file()), None)
    if cmd:
        pytesseract.pytesseract.tesseract_cmd = cmd
