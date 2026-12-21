"""Génération du bilan de l'association au format PDF (ReportLab).

Dépendance : pip install reportlab
"""
import io
from itertools import zip_longest
from xml.sax.saxutils import escape

from .graphique import formater


def generer_pdf_bilan(ctx):
    """ctx : le contexte de BilanBanqueView. Retourne le PDF (bytes)."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    sombre, clair, gris = colors.HexColor('#2c3e50'), colors.HexColor('#ecf0f1'), colors.HexColor('#7f8c8d')
    rouge = colors.HexColor('#c0392b')
    s_titre = ParagraphStyle('titre', fontName='Helvetica-Bold', fontSize=16, alignment=TA_CENTER,
                             textColor=sombre, spaceAfter=3)
    s_sous = ParagraphStyle('sous', fontName='Helvetica', fontSize=9.5, alignment=TA_CENTER,
                            textColor=gris, spaceAfter=10)
    s_h2 = ParagraphStyle('h2', fontName='Helvetica-Bold', fontSize=10.5, textColor=colors.white,
                          backColor=sombre, borderPadding=(4, 6, 4, 6), spaceBefore=12, spaceAfter=8, leading=13)
    s_cell = ParagraphStyle('cell', fontName='Helvetica', fontSize=8.5, leading=10.5)
    s_gras = ParagraphStyle('gras', parent=s_cell, fontName='Helvetica-Bold')
    s_num = ParagraphStyle('num', parent=s_cell, alignment=TA_RIGHT)
    s_num_gras = ParagraphStyle('numgras', parent=s_gras, alignment=TA_RIGHT)
    s_note = ParagraphStyle('note', fontName='Helvetica', fontSize=7.5, textColor=gris, leading=10, spaceBefore=8)
    s_alerte = ParagraphStyle('alerte', parent=s_note, textColor=rouge)
    s_vert = ParagraphStyle('vert', parent=s_gras, textColor=colors.HexColor('#237a43'))
    s_rouge = ParagraphStyle('rouge', parent=s_gras, textColor=colors.HexColor('#b83232'))

    def c(texte, gras=False):
        return Paragraph(escape(str(texte)), s_gras if gras else s_cell)

    def n(texte, gras=False):
        return Paragraph(escape(str(texte)), s_num_gras if gras else s_num)

    def c_resultat(texte, excedent):
        return Paragraph(escape(str(texte)), s_vert if excedent else s_rouge)

    eur = lambda v: formater(v)
    premier, dernier = ctx['premier_releve'], ctx['dernier_releve']
    compte, annee = ctx['compte'], ctx['annee']
    d_ouv, d_clo = premier.date_solde_initial, dernier.date_fin
    ouverture, report = premier.solde_initial, premier.solde_initial
    caisse, total_actif, ecart = ctx.get('caisse'), ctx['total_actif'], ctx.get('ecart')

    def bloc(entete, lignes, total):
        """Tableau Actif ou Passif : lignes = [(libelle, ouverture, cloture, section?)]."""
        entete_couleur = colors.HexColor('#245b78') if entete == 'ACTIF' else colors.HexColor('#6f42c1')
        entete_fond = colors.HexColor('#dbeaf3') if entete == 'ACTIF' else colors.HexColor('#eee7f7')
        data = [[c(entete, True), n(f"Au {d_ouv:%d/%m/%Y}\nouverture".replace('\n', ' '), True),
                 n(f"Au {d_clo:%d/%m/%Y}\nclôture".replace('\n', ' '), True)]]
        style = [('BACKGROUND', (0, 0), (-1, 0), entete_fond),
                 ('TEXTCOLOR', (0, 0), (-1, 0), entete_couleur),
                 ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                 ('LINEBELOW', (0, 0), (-1, -2), 0.3, colors.HexColor('#dfe4e6')),
                 ('TOPPADDING', (0, 0), (-1, -1), 3), ('BOTTOMPADDING', (0, 0), (-1, -1), 3)]
        for i, (lib, a, b, section) in enumerate(lignes, start=1):
            if section:
                data.append([c(lib, True), '', ''])
                style.append(('BACKGROUND', (0, i), (-1, i), colors.HexColor('#f8f9fa')))
            else:
                data.append([c(lib), n(a), n(b)])
        data.append([c(total[0], True), n(total[1], True), n(total[2], True)])
        style += [('LINEABOVE', (0, -1), (-1, -1), 1.2, sombre), ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#f8f9fa'))]
        t = Table(data, colWidths=[113, 65, 65])
        t.setStyle(TableStyle(style))
        return t

    actif_lignes = [('Disponibilités', '', '', True), (f"Banque - {compte}", eur(ouverture), eur(dernier.solde_final), False)]
    if caisse:
        actif_lignes.append(('Caisse - espèces non déposées en banque', '-', eur(caisse), False))
    actif = bloc('ACTIF', actif_lignes, ('TOTAL ACTIF', eur(ouverture), eur(total_actif)))

    etat = 'excédent' if ctx['excedent'] else 'déficit'
    passif_lignes = [('Fonds associatifs', '', '', True), ('Report à nouveau', eur(report), eur(report), False),
                     (f"Résultat de l'exercice ({etat})", '-', eur(ctx['resultat']), False)]
    if ecart:
        passif_lignes.append(('Écart à justifier (relevés manquants ?)', '-', eur(ecart), False))
    passif = bloc('PASSIF', passif_lignes, ('TOTAL PASSIF', eur(ouverture), eur(total_actif)))

    cote_a_cote = Table([[actif, '', passif]], colWidths=[243, 8, 243])
    cote_a_cote.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'), ('LEFTPADDING', (0, 0), (-1, -1), 0),
                                     ('RIGHTPADDING', (0, 0), (-1, -1), 0)]))

    elements = [
        Paragraph(f"BILAN FINANCIER — EXERCICE {annee}", s_titre),
        Paragraph(escape(f"{compte} — du {ctx['date_debut']:%d/%m/%Y} au {ctx['date_fin_exercice']:%d/%m/%Y}"), s_sous),
        Paragraph("I. BILAN", s_h2), cote_a_cote,
    ]
    if ecart:
        elements.append(Paragraph(f"À vérifier : le report à nouveau + le résultat ne correspondent pas au solde du "
                                  f"dernier relevé (+ caisse) : écart de {eur(ecart)}. Il manque probablement "
                                  f"un ou plusieurs relevés de cette année.", s_alerte))
    # --- compte de résultat : charges | produits sur quatre colonnes
    lignes = [[c('CHARGES (dépenses)', True), n('Montant', True), c('PRODUITS (recettes)', True), n('Montant', True)]]
    for ch, pr in zip_longest(ctx['charges'], ctx['produits']):
        lignes.append([c(ch['intitule']) if ch else '', n(eur(ch['total'])) if ch else '',
                       c(pr['libelle']) if pr else '', n(eur(pr['total'])) if pr else ''])
    if len(lignes) == 1:
        lignes.append([c('Aucune charge'), '', c('Aucun produit'), ''])
    lignes.append([c('Total des charges', True), n(eur(ctx['total_charges']), True),
                   c('Total des produits', True), n(eur(ctx['total_produits']), True)])
    i_total = len(lignes) - 1
    style = [('BACKGROUND', (0, 0), (-1, 0), clair), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
             ('LINEBELOW', (0, 0), (-1, -2), 0.3, colors.HexColor('#dfe4e6')),
             ('LINEAFTER', (1, 0), (1, -1), 0.8, sombre),
             ('LINEABOVE', (0, i_total), (-1, i_total), 0.8, sombre),
             ('BACKGROUND', (0, i_total), (1, i_total), colors.HexColor('#fff1f1')),
             ('TEXTCOLOR', (0, i_total), (1, i_total), colors.HexColor('#b83232')),
             ('BACKGROUND', (2, i_total), (3, i_total), colors.HexColor('#eff8f2')),
             ('TEXTCOLOR', (2, i_total), (3, i_total), colors.HexColor('#237a43')),
             ('BACKGROUND', (0, 0), (1, 0), colors.HexColor('#fdeaea')),
             ('TEXTCOLOR', (0, 0), (1, 0), colors.HexColor('#b83232')),
             ('BACKGROUND', (2, 0), (3, 0), colors.HexColor('#e8f5ec')),
             ('TEXTCOLOR', (2, 0), (3, 0), colors.HexColor('#237a43')),
             ('TOPPADDING', (0, 0), (-1, -1), 2.5), ('BOTTOMPADDING', (0, 0), (-1, -1), 2.5)]
    if ctx['excedent'] and ctx['resultat_abs']:
        lignes.append([c_resultat("EXCÉDENT DE L'EXERCICE", True),
                       n(eur(ctx['resultat_abs']), True), '', ''])
    elif not ctx['excedent']:
        lignes.append(['', '', c_resultat("DÉFICIT DE L'EXERCICE", False),
                       n(eur(ctx['resultat_abs']), True)])
    lignes.append([c('TOTAL', True), n(eur(ctx['total_total']), True), c('TOTAL', True), n(eur(ctx['total_total']), True)])
    style += [('LINEABOVE', (0, -1), (-1, -1), 1.2, sombre), ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#f8f9fa'))]
    t_resultat = Table(lignes, colWidths=[180, 67, 180, 67], repeatRows=1)
    t_resultat.setStyle(TableStyle(style))
    elements += [Paragraph("II. COMPTE DE RÉSULTAT", s_h2), t_resultat]

    # --- résultat de l'exercice
    res = Table([[c('Total des produits'), n(eur(ctx['total_produits']))],
                 [c('- Total des charges'), n(eur(ctx['total_charges']))],
                 [c_resultat('EXCÉDENT' if ctx['excedent'] else 'DÉFICIT', ctx['excedent']),
                  n(eur(ctx['resultat']), True)]],
                colWidths=[367, 127])
    res.setStyle(TableStyle([('LINEABOVE', (0, 2), (-1, 2), 1.2, sombre),
                             ('BACKGROUND', (0, 2), (-1, 2),
                              colors.HexColor('#eff8f2') if ctx['excedent'] else colors.HexColor('#fff1f1')),
                             ('LINEBELOW', (0, 0), (-1, 1), 0.3, colors.HexColor('#dfe4e6')),
                             ('TOPPADDING', (0, 0), (-1, -1), 3), ('BOTTOMPADDING', (0, 0), (-1, -1), 3)]))
    elements += [KeepTogether([Paragraph("III. RÉSULTAT DE L'EXERCICE", s_h2), res]),
                 Paragraph(escape(f"Bilan simplifié établi à partir du compte bancaire « {compte} » : l'actif est constitué des "
                                  f"disponibilités bancaires (et de la caisse en espèces saisie) et le report à nouveau correspond "
                                  f"au solde du compte à l'ouverture. Les immobilisations, créances et dettes ne sont pas suivies "
                                  f"dans le logiciel."), s_note)]

    def pied(canvas, doc):
        canvas.saveState()
        canvas.setFont('Helvetica', 7.5)
        canvas.setFillColor(gris)
        canvas.drawString(18 * mm, 9 * mm, f"ComptaSimple Artisan - Bilan {annee} - {compte}")
        canvas.drawRightString(A4[0] - 18 * mm, 9 * mm, f"Page {doc.page}")
        canvas.restoreState()

    tampon = io.BytesIO()
    doc = SimpleDocTemplate(tampon, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=15 * mm, bottomMargin=16 * mm,
                            title=f"Bilan financier {annee} - {compte}", author='ComptaSimple Artisan')
    doc.build(elements, onFirstPage=pied, onLaterPages=pied)
    return tampon.getvalue()
 