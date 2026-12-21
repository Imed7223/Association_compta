COMPTABILITE ASSOCIATIVE - POSTGRESQL

Prerequis
Windows 10/11 64 bits et un serveur PostgreSQL accessible sont requis.
La base PostgreSQL doit etre creee avant le premier lancement.

Configuration
Par defaut, le logiciel se connecte a localhost:5432, base ibnbadis, role
postgres, avec sslmode=prefer.
Si les parametres de connexion sont differents, configurez la variable
d'environnement utilisateur DATABASE_URL, par exemple :
postgresql://utilisateur:mot_de_passe@serveur:5432/ibnbadis?sslmode=prefer
Encodez les caracteres speciaux du mot de passe dans l'URL et ne la partagez
pas. Apres avoir ajoute la variable, relancez le logiciel.

Transfert des donnees SQLite existantes
1. Fermez l'ancienne application.
2. Sauvegardez le dossier de donnees existant :
   %LOCALAPPDATA%\AssociationMusulmaneDauphinoise\ComptaSimpleAssociation\Data
3. Configurez DATABASE_URL si necessaire, puis installez cette version PostgreSQL.
4. Ouvrez PowerShell dans le dossier d'installation, puis lancez :
   .\python\python.exe .\app\migrer_sqlite_vers_postgres.py
   Si la base SQLite est ailleurs, ajoutez --sqlite-path "C:\chemin\db.sqlite3".
La base PostgreSQL cible doit etre vide. Le transfert s'arrete si elle contient
deja des donnees. Les justificatifs du dossier media sont egalement copies.

Installation et lancement
1. Lancez Compta-PostgreSQL-Setup.exe et acceptez l'extraction.
2. Le raccourci "Comptabilite Association" est cree sur le Bureau.
3. Lancez le raccourci. Les migrations Django sont appliquees au demarrage.
4. Gardez la fenetre ouverte pendant l'utilisation. Fermez-la pour arreter
   le logiciel.

Les justificatifs sont conserves sur cet ordinateur dans le dossier Data.
Sauvegardez egalement la base PostgreSQL selon la procedure de votre serveur.
Les PDF contenant du texte sont traites sans outil externe. L'analyse OCR des
PDF scannes exige Tesseract OCR, qui n'est pas inclus dans cette version.
