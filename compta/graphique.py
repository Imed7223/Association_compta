"""Graphique « pont » (waterfall) du bilan : du solde d'ouverture au solde de clôture.

Les étapes sont calculées une seule fois (etapes_bilan) puis dessinées en SVG pour la page
web (svg_waterfall) et avec ReportLab pour le PDF (bilan_pdf.dessin_waterfall).
"""
from decimal import Decimal
from math import cos, pi, sin
from xml.sax.saxutils import escape

COULEURS = {'total': '#b9bdae', 'hausse': '#4caf63', 'baisse': '#e06b6b', 'ecart': '#f0a43a'}
COULEURS_REPARTITION = (
    '#5b9bd5', '#ed7d31', '#a5a5a5', '#ffc000', '#4472c4', '#70ad47',
    '#5b9bd5', '#ed7d31', '#a5a5a5', '#ffc000', '#4472c4', '#70ad47',
)


def formater(v, signe=False, moins='-'):
    """31394.5 -> '31 394,50 €' (avec signe=True : '+1 567,00 €' / '-3 678,01 €')."""
    texte = f"{abs(v):,.2f}".replace(',', ' ').replace('.', ',')
    if signe:
        return ('+' if v >= 0 else moins) + texte + ' €'
    return (moins if v < 0 else '') + texte + ' €'


def etapes_bilan(ouverture, produits, charges, ecart, cloture, date_ouverture, date_cloture):
    """Liste des barres : ouverture, produits (+), charges (-), écart éventuel, clôture."""
    brut = [
        ('total', f"Ouverture {date_ouverture:%d/%m}", ouverture),
        ('hausse', 'Produits', produits),
        ('baisse', 'Charges', -charges),
    ]
    if ecart:
        brut.append(('ecart', 'Écart à justifier', ecart))
    brut.append(('total', f"Clôture {date_cloture:%d/%m}", cloture))

    etapes, courant = [], Decimal('0')
    for genre, etiquette, valeur in brut:
        if genre == 'total':
            de, a = Decimal('0'), valeur
            courant = valeur
        else:
            de, a = courant, courant + valeur
            courant = a
        etapes.append({'genre': genre, 'etiquette': etiquette, 'valeur': valeur, 'de': de, 'a': a})
    return etapes


def echelle(etapes):
    valeurs = [float(v) for e in etapes for v in (e['de'], e['a'])] + [0.0]
    vmin, vmax = min(valeurs), max(valeurs)
    if vmax == vmin:
        vmax = vmin + 1
    return vmin, vmax


def svg_waterfall(etapes, largeur=760, hauteur=330, moins='−'):
    """Graphique en pont au format SVG (chaîne), prêt à être inséré dans la page."""
    marge, haut, bas = 20, 40, 50
    zone_l, zone_h = largeur - 2 * marge, hauteur - haut - bas
    vmin, vmax = echelle(etapes)
    pas = zone_l / len(etapes)
    lb = min(110, pas * 0.62)

    def y(v):
        return haut + (vmax - float(v)) / (vmax - vmin) * zone_h

    titre = ', '.join(f"{e['etiquette']} : {formater(e['valeur'], e['genre'] != 'total', moins)}"
                      for e in etapes)
    morceaux = [
        f'<svg viewBox="0 0 {largeur} {hauteur}" role="img" aria-label="{escape(titre, {chr(34): "&quot;"})}" '
        f'style="width:100%;height:auto;max-width:{largeur}px" font-family="Segoe UI, Arial, sans-serif" font-size="12">',
        f'<line x1="{marge}" x2="{largeur - marge}" y1="{y(0):.1f}" y2="{y(0):.1f}" stroke="#95a5a6"/>',
    ]
    for i, e in enumerate(etapes[:-1]):  # traits de liaison
        x1 = marge + pas * i + (pas + lb) / 2
        x2 = marge + pas * (i + 1) + (pas - lb) / 2
        morceaux.append(f'<line x1="{x1:.1f}" x2="{x2:.1f}" y1="{y(e["a"]):.1f}" y2="{y(e["a"]):.1f}" '
                        f'stroke="#95a5a6" stroke-dasharray="3 3"/>')
    for i, e in enumerate(etapes):
        x = marge + pas * i + (pas - lb) / 2
        haut_barre = min(y(e['de']), y(e['a']))
        h = max(abs(y(e['de']) - y(e['a'])), 1)
        texte = formater(e['valeur'], e['genre'] != 'total', moins)
        morceaux.append(
            f'<rect x="{x:.1f}" y="{haut_barre:.1f}" width="{lb:.1f}" height="{h:.1f}" '
            f'fill="{COULEURS[e["genre"]]}"><title>{escape(e["etiquette"])} : {escape(texte)}</title></rect>'
            f'<text x="{x + lb / 2:.1f}" y="{haut_barre - 7:.1f}" text-anchor="middle" fill="#2c3e50" '
            f'font-weight="600">{escape(texte)}</text>'
            f'<text x="{x + lb / 2:.1f}" y="{hauteur - bas + 22}" text-anchor="middle" fill="#7f8c8d">'
            f'{escape(e["etiquette"])}</text>')
    morceaux.append('</svg>')
    return ''.join(morceaux)


def svg_repartition_depenses(postes, largeur=850):
    """Diagramme circulaire SVG des dépenses, accompagné de sa légende."""
    postes = sorted(
        ((str(nom or 'Sans intitulé'), montant) for nom, montant in postes if montant > 0),
        key=lambda poste: poste[1],
        reverse=True,
    )
    hauteur = max(330, 40 + len(postes) * 24)
    centre_x, centre_y, rayon = 175, hauteur / 2, min(145, hauteur / 2 - 20)
    morceaux = [
        f'<svg viewBox="0 0 {largeur} {hauteur}" role="img" '
        f'aria-label="Répartition des dépenses par intitulé" '
        f'style="width:100%;height:auto;max-width:{largeur}px" '
        'font-family="Segoe UI, Arial, sans-serif" font-size="12">'
    ]

    if not postes:
        morceaux.append(
            f'<text x="{largeur / 2}" y="{hauteur / 2}" text-anchor="middle" fill="#7f8c8d">'
            'Aucune dépense à afficher</text></svg>'
        )
        return ''.join(morceaux)

    total = sum((montant for _, montant in postes), Decimal('0'))
    angle = -pi / 2
    for i, (nom, montant) in enumerate(postes):
        part = float(montant / total)
        angle_fin = angle + part * 2 * pi
        couleur = COULEURS_REPARTITION[i % len(COULEURS_REPARTITION)]
        etiquette = escape(nom)
        montant_formate = escape(formater(montant))

        if len(postes) == 1:
            morceaux.append(
                f'<circle cx="{centre_x}" cy="{centre_y}" r="{rayon}" fill="{couleur}" '
                f'stroke="white" stroke-width="2"><title>{etiquette} : {montant_formate}</title></circle>'
            )
        else:
            milieu = (angle + angle_fin) / 2
            dx, dy = 4 * cos(milieu), 4 * sin(milieu)
            x1, y1 = centre_x + rayon * cos(angle), centre_y + rayon * sin(angle)
            x2, y2 = centre_x + rayon * cos(angle_fin), centre_y + rayon * sin(angle_fin)
            grand_arc = 1 if angle_fin - angle > pi else 0
            morceaux.append(
                f'<path d="M {centre_x} {centre_y} L {x1:.2f} {y1:.2f} '
                f'A {rayon} {rayon} 0 {grand_arc} 1 {x2:.2f} {y2:.2f} Z" '
                f'transform="translate({dx:.2f} {dy:.2f})" fill="{couleur}" '
                f'stroke="white" stroke-width="2"><title>{etiquette} : {montant_formate}</title></path>'
            )

        y = 24 + i * 24
        morceau_nom = nom if len(nom) <= 48 else f'{nom[:45]}…'
        morceaux.append(
            f'<rect x="365" y="{y - 10}" width="12" height="12" fill="{couleur}"/>'
            f'<text x="384" y="{y}" fill="#2c3e50">'
            f'<title>{etiquette} : {montant_formate}</title>{escape(morceau_nom)}</text>'
            f'<text x="{largeur - 12}" y="{y}" text-anchor="end" fill="#2c3e50">{montant_formate}</text>'
        )
        angle = angle_fin

    morceaux.append('</svg>')
    return ''.join(morceaux)
