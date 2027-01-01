# Comptabilite associative

Application de comptabilite associative construite avec Django. PostgreSQL est
utilise pour les donnees; les justificatifs sont conserves dans le dossier
`media`.

## Installation locale

1. Installer Python 3.11 et Docker Desktop.
2. Dans le fichier `.env` a la racine du projet, definir `POSTGRES_PASSWORD`.
   Ce fichier est ignore par Git. Django utilise cette valeur pour se connecter
   a PostgreSQL local dans Docker. Pour une autre base, definir plutot
   `DATABASE_URL` dans `.env`.
3. Creer puis activer l'environnement Python et installer les dependances :

   ```powershell
   py -3.11 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install -r requirements.txt
   ```

4. Demarrer PostgreSQL local :

   ```powershell
   docker compose up -d db
   ```

5. Lancer les migrations et le serveur :

   ```powershell
   python manage.py migrate
   python manage.py runserver
   ```

## Transfert depuis SQLite

Faites une sauvegarde de la base SQLite et des fichiers `media`, puis lancez :

```powershell
python migrer_sqlite_vers_postgres.py
```

La base PostgreSQL doit etre vide de donnees applicatives. Le script applique
les migrations, transfere les enregistrements et copie les justificatifs.
La base SQLite source n'est pas modifiee.

## Donnees locales

Ne versionnez jamais `db.sqlite3`, `media`, les cles Django locales ou les
variables d'environnement contenant des identifiants. Ces exclusions sont
definies dans `.gitignore`.
