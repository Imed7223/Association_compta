"""Lecture d'un relevé bancaire PDF (Caisse d'Epargne ou La Banque Postale) et classement
des opérations comme dans le classeur Excel : encaissements par catégorie, dépenses par
mode de paiement (virement, prélèvement, espèces, CB, chèque) et par intitulé.

Les PDF qui contiennent du texte sont lus directement. Les PDF « images » (texte dessiné
ou scanné) sont lus par OCR.

Dépendances : pip install pymupdf pytesseract pillow   (+ le programme Tesseract OCR)
"""
import io
import re
import unicodedata
from datetime import date, datetime, timedelta
from decimal import Decimal

# ---------------------------------------------------------------
# Catégories (mêmes noms que le « résumé d'activité » du relevé)
# ---------------------------------------------------------------
TYPES = [
    ('REMISE_CHEQUES', 'Remises chèques'),
    ('VIREMENT_RECU', 'Virements reçus et prélèvements encaissés'),
    ('CARTE_ENCAISSEMENT', 'Encaissements cartes'),
    ('DEPOT_ESPECES', 'Dépôt espèces'),
    ('DIVERS_CREDIT', 'Opérations diverses (crédit)'),
    ('PRELEVEMENT', 'Prélèvement'),
    ('VIREMENT', 'Virement émis'),
    ('CARTE', 'Paiement carte'),
    ('CHEQUE', 'Paiement chèque'),
    ('RETRAIT_ESPECES', 'Retrait espèces'),
    ('AGIOS', "Ticket d'agios"),
    ('FRAIS', 'Frais bancaires divers'),
    ('AUTRE_DEBIT', 'Autre débit'),
]
TYPES_CREDIT = ['REMISE_CHEQUES', 'VIREMENT_RECU', 'CARTE_ENCAISSEMENT',
                'DEPOT_ESPECES', 'DIVERS_CREDIT']

# Colonne du tableau « Dépenses » de l'Excel pour chaque type de débit
MODE_DEPENSE = {
    'PRELEVEMENT': 'Prélèvement', 'FRAIS': 'Prélèvement', 'AGIOS': 'Prélèvement',
    'AUTRE_DEBIT': 'Prélèvement', 'VIREMENT': 'Virement', 'CARTE': 'CB',
    'CHEQUE': 'Chèque', 'RETRAIT_ESPECES': 'Espèces',
}

BANQUES = {'CAISSE_EPARGNE': "Caisse d'Epargne", 'BANQUE_POSTALE': 'La Banque Postale'}

# Règles de départ : (mot repéré dans l'opération, intitulé). Modifiables dans l'administration.
REGLES_PAR_DEFAUT = [
    ('BOUYGUES', 'Téléphone et Internet Bouygues Telecom'),
    ('MILA ASSURANCES', 'Mila Assurances'),
    ('ACTIS', 'Location garage Actis'),
    ('DIRECTION GENERALE DES FIN', 'IMPOT TAXE FONCIERE DGFIP'),
    ('DGFIP', 'IMPOT TAXE FONCIERE DGFIP'),
    ('URSSAF', 'URSSAF RHONE-ALPES'),
    ('EAUX DE GRENOBLE', 'Eaux de Grenoble'),
    ('ENGIE', 'Electricité'),
    ('EDF', 'Electricité'),
    ('TOTALENERGIES', 'Electricité'),
    ('ACRITEC', 'Contrôle elec Acritec'),
    ('HALTI', 'SARL HALTI INCENDIE SECURITE INCENDIE VERIFICATION'),
    ('ETANCHEITE', 'SAS GRENOBLE ETANCHEITE INCIDENT ETANCHEITE TOITURE'),
    ('CONQUETE AIR PROPRE', 'LA CONQUETE AIR PROPRE'),
]

RE_DATE = re.compile(r'^\d{2}/\d{2}/\d{4}$')
RE_JM = re.compile(r'^\d{2}/\d{2}$')
_MONTANT = r'(?:\d{1,3}(?:[ \u00a0]\d{3})*|\d+),\d{2}'
RE_MONTANT = re.compile(r'([+-])\s*(' + _MONTANT + r')')

# Caisse d'Epargne : positions (en points PDF) des colonnes
X_MIN, X_MAX, Y_MAX = 30, 575, 780
X_DATE_OP_MAX, X_VALEUR_MAX, X_LIBELLE, X_MONTANT = 110, 175, 175, 470
# La Banque Postale
LBP_X_DATE_MAX, LBP_X_LIBELLE, LBP_X_MONTANT, LBP_X_CREDIT, LBP_Y_MAX = 75, 85, 400, 505, 783


def norm(s):
    s = unicodedata.normalize('NFKD', s or '')
    return ''.join(c for c in s if not unicodedata.combining(c)).upper()


def _decimal(signe, texte):
    v = Decimal(texte.replace(' ', '').replace('\u00a0', '').replace(',', '.'))
    return -v if signe == '-' else v


def _date(s):
    return datetime.strptime(s, '%d/%m/%Y').date()


def _grouper_lignes(mots, tolerance=4.5):
    """Regroupe des mots (x0, y0, x1, y1, texte...) en lignes, de haut en bas.
    On compare le centre vertical des mots : les gros caractères restent sur leur ligne."""
    lignes = []
    for m in sorted(mots, key=lambda m: ((m[1] + m[3]) / 2, m[0])):
        centre = (m[1] + m[3]) / 2
        if lignes and abs(lignes[-1][0] - centre) <= tolerance:
            lignes[-1][0] = centre  # on suit le dernier mot ajouté
            lignes[-1][1].append(m)
        else:
            lignes.append([centre, [m]])
    return [' '.join(w[4] for w in sorted(l[1], key=lambda w: w[0])) for l in lignes]


# ---------------------------------------------------------------
# Classement
# ---------------------------------------------------------------
def classer(libelle, montant):
    """Retourne le type d'opération (voir TYPES) d'après le libellé et le signe."""
    L = norm(libelle).strip()
    if montant > 0:
        if 'REMISE' in L and 'CHEQUE' in L:
            return 'REMISE_CHEQUES'
        if 'ESPECES' in L and ('DEPOT' in L or 'VERSEMENT' in L or 'VERST' in L):
            return 'DEPOT_ESPECES'
        if L.startswith(('VIR', 'PRLV', 'PRELEVEMENT')):
            return 'VIREMENT_RECU'
        if L.startswith(('CB', 'ACHAT CB')):
            return 'CARTE_ENCAISSEMENT'
        return 'DIVERS_CREDIT'
    # débits
    if (L.startswith('*CB COM') or L.startswith('COMMISSION PAIEMENT') or 'FORFAIT' in L
            or L.startswith('* ') or 'COTISATION' in L or L.startswith('FRAIS')):
        return 'FRAIS'
    if L in ('COMMISSION', 'COMMISSIONS') or 'AGIOS' in L or 'INTERETS' in L:
        return 'AGIOS'
    if L.startswith('CHEQUE'):
        return 'CHEQUE'
    if re.match(r'CARTE X\d+', L) or L.startswith('RETRAIT'):
        return 'RETRAIT_ESPECES'
    if L.startswith(('CB', 'ACHAT CB')):
        return 'CARTE'
    if L.startswith(('PRLV', 'PRELEVEMENT')):
        return 'PRELEVEMENT'
    if L.startswith('VIR'):
        return 'VIREMENT'
    return 'AUTRE_DEBIT'


_PREFIXES = ['VIREMENT INSTANTANE DE', 'VIREMENT INSTANTANE A', 'VIREMENT DE', 'VIR SEPA',
             'VIR INST', 'PRELEVEMENT DE', 'PRLV', 'ACHAT CB', '*CB', 'CB']


def nettoyer_libelle(libelle):
    """Retire les préfixes bancaires : « VIR SEPA MR DUPONT » -> « Mr Dupont »."""
    s = libelle.strip()
    for p in _PREFIXES:
        if norm(s).startswith(p + ' '):
            s = s[len(p):].strip()
            break
    s = re.sub(r'\s+\d{2}\.\d{2}\.\d{2}$', '', s)  # date de carte en fin de libellé
    return s.title() if s.isupper() else s


def trouver_intitule(type_op, libelle, detail, regles):
    """regles : liste de (motif, intitulé). Intitulé de dépense comme dans l'Excel."""
    if type_op == 'FRAIS':
        return 'Frais bancaires divers'
    if type_op == 'AGIOS':
        return 'Agios'
    if type_op == 'RETRAIT_ESPECES':
        return 'Retrait espèces'
    texte = norm(libelle + ' ' + (detail or ''))
    if type_op not in TYPES_CREDIT:
        for motif, intitule in sorted(regles, key=lambda r: -len(r[0])):
            if norm(motif) in texte:
                return intitule
        if type_op in ('CARTE', 'CHEQUE', 'VIREMENT'):
            return 'ACHATS'
    return nettoyer_libelle(libelle)[:255]


# ---------------------------------------------------------------
# Mots d'une page : couche texte du PDF, ou OCR si le PDF est une image
# ---------------------------------------------------------------
def _configurer_tesseract(pytesseract):
    try:
        from django.conf import settings
        cmd = getattr(settings, 'TESSERACT_CMD', None)
    except Exception:
        cmd = None
    if cmd:
        pytesseract.pytesseract.tesseract_cmd = cmd


def _ocr_mots(page, dpi=300):
    try:
        import pytesseract
        from PIL import Image
    except ImportError:
        raise ValueError("ce PDF est une image : installez pytesseract et pillow "
                         "(pip install pytesseract pillow) et le programme Tesseract OCR")
    _configurer_tesseract(pytesseract)
    pix = page.get_pixmap(dpi=dpi)
    img = Image.open(io.BytesIO(pix.tobytes('png'))).convert('L')
    try:
        try:
            data = pytesseract.image_to_data(img, lang='fra+eng', config='--psm 6',
                                             output_type=pytesseract.Output.DICT)
        except pytesseract.TesseractError:  # langue française non installée
            data = pytesseract.image_to_data(img, config='--psm 6',
                                             output_type=pytesseract.Output.DICT)
    except pytesseract.TesseractNotFoundError:
        raise ValueError("ce PDF est une image : Tesseract OCR est introuvable "
                         "(voir TESSERACT_CMD dans settings.py)")
    k = 72 / dpi
    mots = []
    for i, t in enumerate(data['text']):
        t = t.strip()
        if t and float(data['conf'][i]) >= 0:
            x0, y0 = data['left'][i] * k, data['top'][i] * k
            mots.append((x0, y0, x0 + data['width'][i] * k, y0 + data['height'][i] * k, t, 0, 0, 0))
    return mots


def _mots_page(page):
    mots = page.get_text('words')
    return mots if len(mots) >= 15 else _ocr_mots(page)


# ---------------------------------------------------------------
# Caisse d'Epargne
# ---------------------------------------------------------------
def _analyser_caisse_epargne(pages_mots):
    operations, lignes_doc = [], []

    for tous in pages_mots:
        mots = [w for w in tous if X_MIN < w[0] < X_MAX and w[1] < Y_MAX]
        lignes_doc += _grouper_lignes(mots)

        # début de chaque opération : date d'opération + date de valeur sur la même ligne
        debuts = []
        for w in mots:
            if w[0] < X_DATE_OP_MAX and RE_DATE.match(w[4]):
                val = [u for u in mots if X_DATE_OP_MAX <= u[0] < X_VALEUR_MAX
                       and RE_DATE.match(u[4]) and abs(u[1] - w[1]) < 3]
                if val:
                    debuts.append((w[1], w[4], val[0][4]))
        debuts.sort()
        if not debuts:
            continue
        # la ligne « SOLDE CREDITEUR AU ... » termine la liste des opérations
        y_solde = min((w[1] for w in mots if w[4] == 'SOLDE' and w[0] < 80
                       and w[1] > debuts[0][0]), default=Y_MAX)

        for i, (y, d_op, d_val) in enumerate(debuts):
            y_fin = debuts[i + 1][0] if i + 1 < len(debuts) else y_solde
            corps = [w for w in mots if y - 2 <= w[1] < y_fin - 2]
            libelle_mots = [w for w in corps if X_LIBELLE <= w[0] < X_MONTANT]
            montant_mots = [w for w in corps if w[0] >= X_MONTANT]
            textes = _grouper_lignes(libelle_mots)
            montant_txt = ' '.join(w[4] for w in sorted(montant_mots, key=lambda w: (w[1], w[0])))
            m = RE_MONTANT.search(montant_txt)
            if not textes or not m:
                continue
            operations.append({
                'date_operation': _date(d_op),
                'date_valeur': _date(d_val),
                'libelle': textes[0][:255],
                'detail': '\n'.join(textes[1:])[:1000],
                'montant': _decimal(m.group(1), m.group(2)),
            })

    texte = '\n'.join(lignes_doc)
    m = re.search(r'relev[ée]\s+de\s+compte\s+mensuel\s+N°\s*(\d+)\s+au\s+(\d{2}/\d{2}/\d{4})',
                  texte, re.I)
    soldes = re.findall(r'SOLDE\s+(?:CREDITEUR|DEBITEUR)\s+AU\s+(\d{2}/\d{2}/\d{4})\s*([+-])\s*('
                        + _MONTANT + ')', texte)
    if not m or len(soldes) < 2:
        raise ValueError("numéro de relevé ou soldes introuvables (relevé Caisse d'Epargne)")
    if not operations:
        raise ValueError("aucune opération trouvée dans ce relevé")

    credit = sum((o['montant'] for o in operations if o['montant'] > 0), Decimal('0'))
    debit = sum((o['montant'] for o in operations if o['montant'] < 0), Decimal('0'))
    totaux = {}
    for nom in ('CREDIT', 'DEBIT'):
        t = re.search(r'TOTAL DES OPERATIONS EN ' + nom + r'\s*([+-])\s*(' + _MONTANT + ')', texte)
        if t:
            totaux[nom] = _decimal(t.group(1), t.group(2))
    return {
        'banque': 'CAISSE_EPARGNE',
        'numero': int(m.group(1)),
        'date_fin': _date(m.group(2)),
        'date_ouverture': _date(soldes[0][0]),
        'solde_initial': _decimal(soldes[0][1], soldes[0][2]),
        'solde_final': _decimal(soldes[-1][1], soldes[-1][2]),
        'operations': operations,
        'total_credit_releve': totaux.get('CREDIT'),
        'total_debit_releve': totaux.get('DEBIT'),
    }


# ---------------------------------------------------------------
# La Banque Postale
# ---------------------------------------------------------------
def _date_jm(jm, d_ouv, d_fin):
    """Les dates du relevé n'ont pas d'année (12/10) : on la déduit de la période."""
    j, m = map(int, jm.split('/'))
    for annee in (d_ouv.year, d_fin.year):
        try:
            d = date(annee, m, j)
        except ValueError:
            continue
        if d_ouv - timedelta(days=7) <= d <= d_fin + timedelta(days=7):
            return d
    return None


def _analyser_banque_postale(pages_mots):
    lignes_doc = []
    pages = []
    for tous in pages_mots:
        mots = [w for w in tous if w[0] > 20 and w[1] < LBP_Y_MAX and w[4].strip()]
        pages.append(mots)
        lignes_doc += _grouper_lignes(mots)
    texte = '\n'.join(lignes_doc)

    m_ouv = re.search(r'Ancien\s+solde\s+(?:au\s+)?(\d{2}/\d{2}/\d{4})\s*([+-])?\s*(' + _MONTANT + ')',
                      texte, re.I)
    m_fin = re.findall(r'Nouveau\s+solde\s+(?:au\s+)?(\d{2}/\d{2}/\d{4})\s*([+-])?\s*(' + _MONTANT + ')',
                       texte, re.I)
    m_num = re.search(r'CCP\s*-?\s*n\S{0,2}\s*(\d+)', texte, re.I)
    m_num = m_num or re.search(r'Relev[ée]\s+n\S{0,2}\s*(\d+)\s*\|', texte, re.I)
    if not (m_ouv and m_fin and m_num):
        raise ValueError("numéro de relevé ou soldes introuvables (relevé La Banque Postale) : "
                         "si le PDF est une image, vérifiez qu'il est net")
    d_ouv, d_fin = _date(m_ouv.group(1)), _date(m_fin[-1][0])

    operations = []
    for mots in pages:
        debuts = sorted((w[1], w[4]) for w in mots if w[0] < LBP_X_DATE_MAX and RE_JM.match(w[4]))
        if not debuts:
            continue
        # la ligne « Total des opérations » termine la liste
        y_total = LBP_Y_MAX
        for w in mots:
            if w[4].lower() == 'total' and w[0] > 150 and w[1] > debuts[0][0]:
                if any(u[4].lower() == 'des' and abs(u[1] - w[1]) < 3 and u[0] > w[0] for u in mots):
                    y_total = min(y_total, w[1])
        for i, (y, jm) in enumerate(debuts):
            y_fin = debuts[i + 1][0] if i + 1 < len(debuts) else y_total
            corps = [w for w in mots if y - 3 <= w[1] < y_fin - 3]
            premiere = [w for w in corps if abs(w[1] - y) <= 4
                        and LBP_X_LIBELLE <= w[0] < LBP_X_MONTANT]
            autres = [w for w in corps if w[1] > y + 4 and LBP_X_LIBELLE <= w[0] < LBP_X_MONTANT]
            # on retire les pictogrammes (▸ lu « ? » par l'OCR) en début de libellé
            titre = ' '.join(w[4] for w in sorted(premiere, key=lambda w: w[0]))
            titre = re.sub(r'^[^\w*]+\s*', '', titre).strip()
            montants = [w for w in corps if w[0] >= LBP_X_MONTANT and re.fullmatch(r'[\d .,]+', w[4])]
            txt = ' '.join(w[4] for w in sorted(montants, key=lambda w: w[0]))
            m = re.search(r'(' + _MONTANT + ')', txt)
            d_op = _date_jm(jm, d_ouv, d_fin)
            if not (titre and m and d_op):
                continue
            credit = max(w[2] for w in montants) >= LBP_X_CREDIT
            operations.append({
                'date_operation': d_op,
                'date_valeur': d_op,
                'libelle': titre[:255],
                'detail': '\n'.join(_grouper_lignes(autres))[:1000],
                'montant': _decimal('+' if credit else '-', m.group(1)),
            })

    if not operations:
        raise ValueError("aucune opération trouvée dans ce relevé")
    ligne_total = re.search(r'Total\s+des\s+op[ée]rations\s+(.*)', texte, re.I)
    tot = re.findall(_MONTANT, ligne_total.group(1)) if ligne_total else []
    signe = m_ouv.group(2) or '+'
    sfin = m_fin[-1]
    return {
        'banque': 'BANQUE_POSTALE',
        'numero': int(m_num.group(1)),
        'date_fin': d_fin,
        'date_ouverture': d_ouv,
        'solde_initial': _decimal(signe, m_ouv.group(3)),
        'solde_final': _decimal(sfin[1] or '+', sfin[2]),
        'operations': operations,
        'total_debit_releve': -_decimal('+', tot[0]) if len(tot) >= 2 else None,
        'total_credit_releve': _decimal('+', tot[1]) if len(tot) >= 2 else None,
    }


# ---------------------------------------------------------------
# Point d'entrée
# ---------------------------------------------------------------
def analyser_releve(data):
    """data : contenu du PDF (bytes). Retourne un dictionnaire :
    banque, numero, date_fin, date_ouverture, solde_initial, solde_final,
    operations (liste), avertissements."""
    try:
        import pymupdf as fitz
    except ImportError:  # anciennes versions
        import fitz
    doc = fitz.open(stream=data, filetype='pdf')
    pages_mots = [_mots_page(page) for page in doc]
    tout = norm(' '.join(w[4] for mots in pages_mots for w in mots))

    if "CAISSE D'EPARGNE" in tout or 'CEPAFR' in tout:
        info = _analyser_caisse_epargne(pages_mots)
    elif 'BANQUE POSTALE' in tout or re.search(r'\bCCP\b', tout):
        info = _analyser_banque_postale(pages_mots)
    else:
        raise ValueError("banque non reconnue (relevés pris en charge : Caisse d'Epargne, La Banque Postale)")

    ops = info['operations']
    credit = sum((o['montant'] for o in ops if o['montant'] > 0), Decimal('0'))
    debit = sum((o['montant'] for o in ops if o['montant'] < 0), Decimal('0'))
    avert = []
    if info['solde_initial'] + credit + debit != info['solde_final']:
        avert.append(f"Le solde initial + les opérations lues ({info['solde_initial'] + credit + debit} €) "
                     f"ne correspondent pas au solde final du relevé ({info['solde_final']} €) : "
                     f"une opération a peut-être été mal lue.")
    if info.get('total_credit_releve') is not None and info['total_credit_releve'] != credit:
        avert.append(f"Le total des crédits lu ({credit} €) diffère du total du relevé "
                     f"({info['total_credit_releve']} €).")
    if info.get('total_debit_releve') is not None and info['total_debit_releve'] != debit:
        avert.append(f"Le total des débits lu ({debit} €) diffère du total du relevé "
                     f"({info['total_debit_releve']} €).")
    info['avertissements'] = avert
    return info
