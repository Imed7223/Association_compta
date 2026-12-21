"""Lecture automatique d'une facture (PDF ou image).

Extrait : fournisseur (personne / société payée), nature, montant TTC, date, référence.
Les résultats sont des suggestions : l'OCR n'est jamais fiable à 100 %.

Dépendances : pip install pymupdf pytesseract pillow
              + le programme Tesseract OCR (avec la langue française).
"""
import io
import re
import unicodedata
from datetime import date
from decimal import Decimal

from .ocr import _configurer_tesseract

# ---------------------------------------------------------------
# Règles de reconnaissance de la nature de la facture
# ---------------------------------------------------------------
MOTS_CLES = {
    'ELECTRICITE': ['electricite', 'kwh', 'enedis'],
    'GAZ': ['gaz', 'gaz naturel', 'grdf'],
    'EAU': ['eau potable', 'assainissement', 'facture d eau', 'm3'],
    'TELECOM': ['internet', 'fibre', 'forfait', 'telephone', 'abonnement mobile'],
    'CARBURANT': ['carburant', 'gazole', 'diesel', 'sp95', 'sp98', 'e10', 'essence', 'station service'],
    'ASSURANCE': ['assurance', 'sinistre'],
    'LOYER': ['loyer', 'quittance', 'bail'],
    'MOBILIER': ['meuble', 'meubles', 'mobilier', 'canape', 'armoire', 'matelas', 'commode', 'etagere', 'chaise'],
    'MATERIEL': ['outillage', 'materiel', 'materiaux', 'visseuse', 'perceuse', 'bricolage', 'quincaillerie', 'peinture'],
    'RESTAURATION': ['restaurant', 'repas', 'brasserie', 'traiteur'],
}

# Fournisseurs connus : clé normalisée -> (nom affiché, nature ou None)
FOURNISSEURS = {
    'edf': ('EDF', 'ELECTRICITE'),
    'enedis': ('Enedis', 'ELECTRICITE'),
    'engie': ('Engie', 'ELECTRICITE'),
    'totalenergies': ('TotalEnergies', None),
    'grdf': ('GRDF', 'GAZ'),
    'veolia': ('Veolia', 'EAU'),
    'suez': ('Suez', 'EAU'),
    'orange': ('Orange', 'TELECOM'),
    'sfr': ('SFR', 'TELECOM'),
    'bouygues telecom': ('Bouygues Telecom', 'TELECOM'),
    'free mobile': ('Free Mobile', 'TELECOM'),
    'freebox': ('Free', 'TELECOM'),
    'ikea': ('IKEA', 'MOBILIER'),
    'conforama': ('Conforama', 'MOBILIER'),
    'maisons du monde': ('Maisons du Monde', 'MOBILIER'),
    'leroy merlin': ('Leroy Merlin', 'MATERIEL'),
    'castorama': ('Castorama', 'MATERIEL'),
    'brico depot': ('Brico Dépôt', 'MATERIEL'),
    'point p': ('Point P', 'MATERIEL'),
    'maif': ('MAIF', 'ASSURANCE'),
    'macif': ('MACIF', 'ASSURANCE'),
    'axa': ('AXA', 'ASSURANCE'),
    'allianz': ('Allianz', 'ASSURANCE'),
    'groupama': ('Groupama', 'ASSURANCE'),
    'matmut': ('Matmut', 'ASSURANCE'),
}

MOIS = {
    'janvier': 1, 'fevrier': 2, 'mars': 3, 'avril': 4, 'mai': 5, 'juin': 6,
    'juillet': 7, 'aout': 8, 'septembre': 9, 'octobre': 10, 'novembre': 11, 'decembre': 12,
}

PRIORITES_MONTANT = [
    'net a payer', 'total ttc', 'montant ttc', 'total a payer',
    'montant a payer', 'a payer', 'total general', 'total',
]

RE_MONTANT = re.compile(
    r'(?<![\d.,])(\d{1,3}(?:[ \u00a0.]\d{3})+[.,]\d{2}|\d+[.,]\d{2})(?!\d|[.,]\d)'
)
LIBELLES_TTC = ('net a payer', 'total ttc', 'montant ttc', 'total a payer', 'montant a payer')
RE_DATE_NUM = re.compile(r'(?<!\d)(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4}|\d{2})(?!\d)')
RE_DATE_TXT = re.compile(
    r'(?<!\d)(\d{1,2})(?:er)?\s+(janvier|fevrier|mars|avril|mai|juin|juillet|aout|'
    r'septembre|octobre|novembre|decembre)\s+(\d{4})'
)
RE_REFERENCE = re.compile(
    r'facture\s*(?:n[°o]|numero|ref\.?)?\s*[:#]?\s*((?=[A-Z0-9\-/]*\d)[A-Z0-9][A-Z0-9\-/]{3,})',
    re.IGNORECASE,
)


def _norm(s):
    """Minuscules sans accents (pour comparer)."""
    s = unicodedata.normalize('NFKD', s)
    return ''.join(c for c in s if not unicodedata.combining(c)).lower()


# ---------------------------------------------------------------
# Montant
# ---------------------------------------------------------------
def _to_decimal(s):
    s = s.strip()
    entier = re.sub(r'[ \u00a0.,]', '', s[:-3])
    return Decimal(f'{entier}.{s[-2:]}')


def _montants_ligne_suivante(lignes, index):
    if index + 1 >= len(lignes):
        return []
    ligne = lignes[index + 1]
    candidats = RE_MONTANT.findall(ligne)
    reste = RE_MONTANT.sub('', ligne)
    reste = re.sub(r'\b(?:eur|euro|euros)\b|[\s€$£:]', '', reste, flags=re.IGNORECASE)
    return candidats if candidats and not reste else []


def _montant_especes_apres_rendu(lignes):
    remis = sum(
        (_to_decimal(c) for ligne in lignes
         if re.search(r'\b(?:especes|cash)\b', ligne)
         for c in RE_MONTANT.findall(ligne)),
        Decimal('0'),
    )
    rendu = sum(
        (_to_decimal(c) for ligne in lignes
         if re.search(r'\b(?:rendu|monnaie rendue)\b', ligne)
         for c in RE_MONTANT.findall(ligne)),
        Decimal('0'),
    )
    return remis - rendu if remis > rendu > 0 else None


def trouver_montant(lignes_norm):
    montant_especes = _montant_especes_apres_rendu(lignes_norm)
    if montant_especes is not None:
        return montant_especes

    libelle_ttc_trouve = False
    for mot in PRIORITES_MONTANT:
        trouves = []
        for i, ligne in enumerate(lignes_norm):
            if mot not in ligne:
                continue
            if mot in LIBELLES_TTC:
                libelle_ttc_trouve = True
            if mot in ('total', 'a payer') and re.search(
                r'\bht\b|\btva\b|hors taxe|sous[- ]total', ligne
            ):
                continue
            candidats = RE_MONTANT.findall(ligne)
            if not candidats and i + 1 < len(lignes_norm):
                candidats = _montants_ligne_suivante(lignes_norm, i)
            trouves += [_to_decimal(c) for c in candidats]
        trouves = [t for t in trouves if t > 0]
        if trouves:
            return max(trouves)
    if libelle_ttc_trouve:
        return None
    tous = [_to_decimal(c) for l in lignes_norm for c in RE_MONTANT.findall(l)]
    tous = [t for t in tous if t > 0]
    return max(tous) if tous else None


# ---------------------------------------------------------------
# Date
# ---------------------------------------------------------------
def _mk_date(a, m, j):
    if a < 100:
        a += 2000
    try:
        d = date(a, m, j)
    except ValueError:
        return None
    return d if 2000 <= d.year <= date.today().year + 1 else None


def _dates_dans(ligne):
    res = [_mk_date(int(a), int(m), int(j)) for j, m, a in RE_DATE_NUM.findall(ligne)]
    res += [_mk_date(int(a), MOIS[mois], int(j)) for j, mois, a in RE_DATE_TXT.findall(ligne)]
    return [d for d in res if d]


def trouver_date(lignes_norm):
    exclus = ('echeance', 'limite', 'naissance', 'avant le', 'paiement le', 'prelevement')

    def exclu(l):
        return any(x in l for x in exclus)

    # 1) ligne qui parle de « date », « facture du », « émis »...
    for i, l in enumerate(lignes_norm):
        if exclu(l) or not re.search(r'\bdate\b|facture du|emis|edite', l):
            continue
        ds = _dates_dans(l)
        if not ds and i + 1 < len(lignes_norm) and not exclu(lignes_norm[i + 1]):
            ds = _dates_dans(lignes_norm[i + 1])
        if ds:
            return ds[0]
    # 2) première date qui n'est pas une échéance
    for l in lignes_norm:
        if not exclu(l):
            ds = _dates_dans(l)
            if ds:
                return ds[0]
    # 3) n'importe quelle date
    for l in lignes_norm:
        ds = _dates_dans(l)
        if ds:
            return ds[0]
    return None


# ---------------------------------------------------------------
# Nature, fournisseur, référence
# ---------------------------------------------------------------
def deviner_nature(texte_norm):
    scores = {}
    for nature, mots in MOTS_CLES.items():
        s = sum(
            min(len(re.findall(r'\b' + re.escape(m) + r'\b', texte_norm)), 3) for m in mots
        )
        if s:
            scores[nature] = s
    for cle, (_, nature) in FOURNISSEURS.items():
        if nature and re.search(r'\b' + re.escape(cle) + r'\b', texte_norm):
            scores[nature] = scores.get(nature, 0) + 2
    return max(scores, key=scores.get) if scores else None


def trouver_fournisseur(lignes, texte_norm):
    for cle, (nom, _) in FOURNISSEURS.items():
        if re.search(r'\b' + re.escape(cle) + r'\b', texte_norm):
            return nom
    bruit = ('facture', 'date', 'page', 'tel', '@', 'www', 'http', 'siret', 'tva',
             'client', 'adresse', 'devis', 'reference', 'n°')
    for l in lignes[:15]:
        s = l.strip(' \t-_*|:.')
        n = _norm(s)
        if len(s) < 3 or len(s) > 60:
            continue
        if sum(c.isdigit() for c in s) > len(s) / 3:
            continue
        if any(b in n for b in bruit):
            continue
        return s
    return ''


RE_REFERENCE_NUM = re.compile(
    r'facture[^\n]{0,40}?(?:n°|num[eé]ro)\s*[:#]?\s*((?=[A-Z0-9\-/]*\d)[A-Z0-9][A-Z0-9\-/]{3,})',
    re.IGNORECASE,
)


def trouver_reference(texte):
    for regex in (RE_REFERENCE_NUM, RE_REFERENCE):
        for m in regex.finditer(texte):
            ref = m.group(1)
            if not RE_DATE_NUM.fullmatch(ref):
                return ref[:50]
    return ''


# ---------------------------------------------------------------
# Analyse d'un texte déjà extrait
# ---------------------------------------------------------------
def analyser_texte(texte):
    lignes = [l for l in texte.splitlines() if l.strip()]
    norm = [_norm(l) for l in lignes]
    tout = '\n'.join(norm)
    return {
        'beneficiaire': trouver_fournisseur(lignes, tout),
        'nature': deviner_nature(tout),
        'date_facture': trouver_date(norm),
        'montant_ttc': trouver_montant(norm),
        'reference': trouver_reference(texte),
    }


# ---------------------------------------------------------------
# Extraction du texte (PDF avec texte, PDF scanné, image)
# ---------------------------------------------------------------
def _ocr(img):
    import pytesseract
    from PIL import ImageOps

    _configurer_tesseract(pytesseract)
    img = ImageOps.exif_transpose(img).convert('L')
    try:
        return pytesseract.image_to_string(img, lang='fra+eng')
    except pytesseract.TesseractError:  # langue française non installée
        return pytesseract.image_to_string(img)


def _montant_ttc_manquant(texte):
    lignes = [_norm(l) for l in texte.splitlines()]
    for i, ligne in enumerate(lignes):
        if not any(libelle in ligne for libelle in LIBELLES_TTC):
            continue
        if RE_MONTANT.findall(ligne) or _montants_ligne_suivante(lignes, i):
            continue
        return True
    return False


def _ocr_pages_pdf(doc, dpi=250):
    from PIL import Image

    morceaux = []
    for i in range(min(len(doc), 3)):
        page = doc.load_page(i)
        pix = page.get_pixmap(dpi=dpi)
        morceaux.append(_ocr(Image.open(io.BytesIO(pix.tobytes('png')))))
    return '\n'.join(morceaux)


def extraire_texte(fichier):
    from PIL import Image

    nom = fichier.name.lower()
    data = fichier.read()
    fichier.seek(0)

    if nom.endswith('.pdf'):
        import pymupdf

        doc = pymupdf.open(stream=data, filetype='pdf')
        texte = '\n'.join(page.get_text() for page in doc)
        if len(texte.strip()) >= 30:
            if not _montant_ttc_manquant(texte):
                return texte
            try:
                return texte + '\n' + _ocr_pages_pdf(doc)
            except ImportError:
                return texte
            except RuntimeError as e:
                if e.__class__.__name__ not in ('TesseractNotFoundError', 'TesseractError'):
                    raise
                return texte
        return _ocr_pages_pdf(doc)

    return _ocr(Image.open(io.BytesIO(data)))


def analyser_facture(fichier):
    """Retourne (données, message_d_erreur ou None)."""
    try:
        texte = extraire_texte(fichier)
    except ImportError as e:
        return {}, f"module Python manquant : {e.name} (pip install pymupdf pytesseract pillow)"
    except Exception as e:
        if e.__class__.__name__ == 'TesseractNotFoundError':
            return {}, "Tesseract OCR est introuvable (voir TESSERACT_CMD dans settings.py)"
        return {}, f"fichier illisible : {e}"
    if not texte.strip():
        return {}, "aucun texte détecté dans le fichier"
    return analyser_texte(texte), None
