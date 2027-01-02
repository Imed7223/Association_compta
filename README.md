# Comptabilite associative

Application de comptabilite associative construite avec Django. PostgreSQL est
utilise pour les donnees; les justificatifs sont conserves dans le dossier
`media`.

## Dons et bilan

Dans l'onglet Dons, qualifiez chaque don : nouveau don en especes,
don bancaire en attente ou recette deja enregistree. Pour une recette
existante, selectionnez l'operation bancaire ou l'encaissement en especes
correspondant (meme montant et exercice) : elle est comptabilisee une seule
fois. Un don bancaire en attente n'entre dans le bilan qu'apres son
rapprochement manuel avec le releve importe. Les anciens dons restent a
qualifier et ne sont pas inclus tant que leur situation n'est pas precisee.

Un justificatif PDF ou image peut etre joint a chaque don puis telecharge
depuis l'onglet Dons.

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

## Application Windows

Le lanceur conserve les donnees dans `%LOCALAPPDATA%\ComptaSimple`. Pour
l'executable PyInstaller, placez le fichier `.env` dans ce dossier afin qu'il
puisse charger `POSTGRES_PASSWORD` ou `DATABASE_URL` sans integrer de secret
dans l'executable. Le fichier `.env` du depot peut etre copie ainsi depuis la
racine du projet :

```powershell
New-Item -ItemType Directory -Force "$env:LOCALAPPDATA\ComptaSimple"
Copy-Item .env "$env:LOCALAPPDATA\ComptaSimple\.env"
docker compose up -d db
```

Le lanceur enregistre aussi les erreurs de demarrage dans
`%LOCALAPPDATA%\ComptaSimple\startup-error.log` et garde la fenetre ouverte
pour afficher le detail.

## Publication Docker et deploiement Railway

Le workflow `.github/workflows/publish-docker.yml` s'execute apres chaque push
sur `main`. Il construit l'image pour `linux/amd64`, la publie sur Docker Hub
avec les tags `latest` et le SHA du commit, puis demande a Railway de
redeployer le service image.

Configurer les variables et secrets suivants dans **GitHub > Settings >
Secrets and variables > Actions** :

| Nom | Type | Valeur |
| --- | --- | --- |
| `DOCKERHUB_USERNAME` | Variable | `imed7223` |
| `RAILWAY_SERVICE_ID` | Variable | ID du service Railway dont la source est l'image Docker |
| `DOCKERHUB_TOKEN` | Secret | Token Docker Hub autorise a pousser des images |
| `RAILWAY_TOKEN` | Secret | Token Railway du projet/environnement cible |

Dans Railway, configurer le service comme **Docker Image** avec
`imed7223/ibnbadis_compta-web:latest`. Definir `DJANGO_SETTINGS_MODULE=core.settings_prod`
et reprendre les variables de production existantes, notamment `DATABASE_URL`
et `DJANGO_SECRET_KEY`. Si les justificatifs sont conserves sur un volume,
monter le volume au chemin configure dans `COMPTA_DATA_DIR` (habituellement
`/data`).

Configurer aussi la commande de demarrage du service :

```sh
sh -c 'python manage.py migrate && python manage.py collectstatic --noinput && gunicorn core.wsgi:application --bind 0.0.0.0:${PORT:-8000}'
```

Le workflow ne publie et ne redeploie qu'apres un push sur `main`. Ne jamais
mettre les tokens dans le depot; les stocker uniquement dans les secrets GitHub.
