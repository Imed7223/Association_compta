# Comptabilite associative

Application de comptabilite associative construite avec Django. PostgreSQL est
utilise pour les donnees; les justificatifs sont conserves dans le dossier
`media`.

## Installation locale

1. Installer Python 3.11 et PostgreSQL.
2. Creer une base PostgreSQL vide.
3. Creer puis activer l'environnement Python et installer les dependances :

   ```powershell
   py -3.11 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install -r requirements.txt
   ```

4. Configurer `DATABASE_URL` dans les variables d'environnement Windows :

   ```text
   postgresql://<utilisateur>:<mot_de_passe>@localhost:5432/<nom_base>?sslmode=prefer
   ```

   Ne placez pas cette URL dans le code ou dans Git.
5. Lancer l'application :

   ```powershell
   python desktop_launcher.py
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
