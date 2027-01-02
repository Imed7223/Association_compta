import os
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.validators import FileExtensionValidator, MinValueValidator
from django.db import models
from django.utils.text import slugify

from .releve import MODE_DEPENSE, TYPES, TYPES_CREDIT

NATURES = [
    ('ELECTRICITE', 'Électricité'),
    ('GAZ', 'Gaz'),
    ('EAU', 'Eau'),
    ('TELECOM', 'Téléphone / Internet'),
    ('CARBURANT', 'Carburant'),
    ('ASSURANCE', 'Assurance'),
    ('LOYER', 'Loyer'),
    ('MOBILIER', 'Achat de meubles / mobilier'),
    ('MATERIEL', 'Matériel / outillage'),
    ('RESTAURATION', 'Restauration'),
    ('DON', 'Don'),
    ('AUTRE', 'Autre'),
]

# Compte de charge proposé selon la nature de la facture (à faire valider par l'expert-comptable)
COMPTES_NATURE = {
    'ELECTRICITE': '606100', 'GAZ': '606100', 'EAU': '606100', 'CARBURANT': '606100',
    'TELECOM': '626000', 'ASSURANCE': '616000', 'LOYER': '613200',
    'MATERIEL': '606300', 'MOBILIER': '606300', 'RESTAURATION': '625700',
    'AUTRE': '606800',
}


def chemin_facture(instance, filename):
    """Range le fichier sous le nom du bénéficiaire :
    factures/dupont-jean/2026-03-02_dupont-jean.pdf"""
    ext = os.path.splitext(filename)[1].lower()
    nom = slugify(instance.beneficiaire) or 'inconnu'
    return f"factures/{nom}/{instance.date_facture:%Y-%m-%d}_{nom}{ext}"


class FactureAchat(models.Model):
    TYPES_PIECE = [
        ('FACTURE', "Facture d'achat"),
        ('RECU_DON', 'Reçu de don / justificatif de recette'),
        ('AUTRE', 'Autre justificatif'),
    ]
    MODES_PAIEMENT = [
        ('', '— non précisé —'),
        ('ESPECES', 'Espèces'),
        ('CHEQUE', 'Chèque'),
        ('CARTE', 'Carte bancaire'),
        ('VIREMENT', 'Virement'),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    type_piece = models.CharField("Type de pièce", max_length=10,
                                  choices=TYPES_PIECE, default='FACTURE')
    beneficiaire = models.CharField("Personne / société payée", max_length=255)
    paye_par = models.CharField("Payé par (nom de la personne)", max_length=255, blank=True)
    nature = models.CharField("Nature de la facture", max_length=20,
                              choices=NATURES, blank=True, default='')
    nature_autre = models.CharField("Précisez la nature", max_length=255, blank=True)
    reference = models.CharField(max_length=50, blank=True)
    date_facture = models.DateField()
    montant_ttc = models.DecimalField(max_digits=10, decimal_places=2)
    mode_paiement = models.CharField(
        "Mode de paiement", max_length=10, choices=MODES_PAIEMENT, blank=True, default='',
    )
    payee = models.BooleanField(default=True)
    fichier = models.FileField(
        upload_to=chemin_facture,
        validators=[FileExtensionValidator(['pdf', 'jpg', 'jpeg', 'png'])],
    )
    lecture_auto = models.BooleanField(default=False, editable=False)
    cree_le = models.DateTimeField(auto_now_add=True)

    # Rapprochement : l'opération que cette pièce justifie (une seule des trois)
    operation = models.ForeignKey('OperationBancaire', null=True, blank=True,
                                  on_delete=models.SET_NULL, related_name='factures')
    achat_espece = models.ForeignKey('AchatEspece', null=True, blank=True,
                                     on_delete=models.SET_NULL, related_name='factures')
    encaissement = models.ForeignKey('EncaissementEspeces', null=True, blank=True,
                                     on_delete=models.SET_NULL, related_name='factures')

    @property
    def rapprochee(self):
        return bool(self.operation_id or self.achat_espece_id or self.encaissement_id)

    @property
    def nature_affichee(self):
        if self.nature == 'AUTRE' and self.nature_autre:
            return f'Autre — {self.nature_autre}'
        return self.get_nature_display() or 'Autre'

    def __str__(self):
        return f"{self.beneficiaire} - {self.montant_ttc}€"


def compte_et_piece(operation):
    """(compte de charge, n° de pièce) d'après la facture liée, sinon (None, '')."""
    f = operation.factures.first()
    if not f:
        return None, ''
    return COMPTES_NATURE.get(f.nature, '606800'), f.reference or f'F{f.pk}'


class Depense(models.Model):
    CATEGORIES = [
        ('MATERIEL', 'Matériel'), ('CARBURANT', 'Carburant'),
        ('ASSURANCE', 'Assurance'), ('AUTRE', 'Autre (Précisez)'),
    ]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    titre = models.CharField(max_length=200)
    montant_ht = models.DecimalField(max_digits=10, decimal_places=2)
    tva_taux = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('20.00'))
    categorie = models.CharField(max_length=20, choices=CATEGORIES)
    autre_details = models.CharField(max_length=255, blank=True)
    date = models.DateField()
    justificatif = models.FileField(upload_to='justificatifs/', null=True, blank=True)

    @property
    def montant_ttc(self):
        return self.montant_ht * (1 + self.tva_taux / Decimal('100'))


class Don(models.Model):
    SITUATIONS = [
        ('A_QUALIFIER', 'À qualifier'),
        ('ESPECES', 'Nouveau don en espèces'),
        ('BANQUE_ATTENTE', 'Nouveau don bancaire en attente de relevé'),
        ('EXISTANT', 'Recette déjà enregistrée'),
    ]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    donateur = models.CharField(max_length=255)
    montant = models.DecimalField(max_digits=10, decimal_places=2)
    date = models.DateField()
    note = models.CharField(max_length=255, blank=True)
    situation = models.CharField("Comptabilisation", max_length=20, choices=SITUATIONS,
                                 default='A_QUALIFIER')
    compte = models.CharField("Compte associé", max_length=100, blank=True)
    operation = models.OneToOneField('OperationBancaire', null=True, blank=True,
                                     on_delete=models.SET_NULL, related_name='don_lie')
    encaissement = models.OneToOneField('EncaissementEspeces', null=True, blank=True,
                                        on_delete=models.SET_NULL, related_name='don_lie')
    justificatif = models.FileField(
        upload_to='justificatifs/dons/', blank=True,
        validators=[FileExtensionValidator(['pdf', 'jpg', 'jpeg', 'png'])],
    )


class ReportAnterieur(models.Model):
    """Report à nouveau : total des dons des périodes précédentes (un seul par utilisateur)."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    montant = models.DecimalField("Report à nouveau (dons antérieurs)", max_digits=12,
                                  decimal_places=2, default=Decimal('0.00'))
    note = models.CharField("Note", max_length=255, blank=True,
                            help_text="Ex : dons cumulés jusqu'au 31/12/2025")

    def __str__(self):
        return f"Report {self.user} : {self.montant}€"


class ReleveBancaire(models.Model):
    """Un relevé de compte mensuel importé (PDF)."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    numero = models.PositiveIntegerField("N° du relevé")
    date_fin = models.DateField("Arrêté au")
    date_ouverture = models.DateField("Date du solde initial", null=True, blank=True)
    compte = models.CharField("Compte", max_length=100, default="Caisse d'Epargne")
    solde_initial = models.DecimalField(max_digits=12, decimal_places=2)
    solde_final = models.DecimalField(max_digits=12, decimal_places=2)
    fichier = models.FileField(upload_to='releves/',
                               validators=[FileExtensionValidator(['pdf'])])
    avertissements = models.TextField(blank=True)
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-date_fin']
        unique_together = [('user', 'compte', 'numero', 'date_fin')]

    def __str__(self):
        return f"Relevé n°{self.numero} au {self.date_fin:%d/%m/%Y}"

    @property
    def date_solde_initial(self):
        """Date du solde initial : veille du 1er jour du mois du relevé (30/09 pour un relevé d'octobre)."""
        return self.date_ouverture or (self.date_fin.replace(day=1) - timedelta(days=1))


class OperationBancaire(models.Model):
    releve = models.ForeignKey(ReleveBancaire, on_delete=models.CASCADE,
                               related_name='operations')
    date_operation = models.DateField()
    date_valeur = models.DateField()
    libelle = models.CharField(max_length=255)
    detail = models.TextField(blank=True)
    montant = models.DecimalField(max_digits=12, decimal_places=2,
                                  help_text="Positif = encaissement, négatif = dépense")
    type_op = models.CharField("Type", max_length=20, choices=TYPES)
    intitule = models.CharField("Intitulé", max_length=255, blank=True)

    class Meta:
        ordering = ['date_operation', 'id']

    @property
    def est_credit(self):
        return self.montant > 0

    @property
    def mode(self):
        return MODE_DEPENSE.get(self.type_op, '')

    def __str__(self):
        return f"{self.date_operation:%d/%m/%Y} {self.libelle} {self.montant}"


class RegleClassement(models.Model):
    """Si le motif apparaît dans une dépense, on lui donne cet intitulé."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    motif = models.CharField(max_length=100, help_text="Mot repéré dans le libellé (ex : BOUYGUES)")
    intitule = models.CharField(max_length=255)

    def __str__(self):
        return f"{self.motif} -> {self.intitule}"


class EncaissementEspeces(models.Model):
    """Espèces encaissées qui ne figurent pas sur le relevé bancaire (saisie manuelle)."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    compte = models.CharField("Compte", max_length=100)
    date = models.DateField()
    montant = models.DecimalField(max_digits=12, decimal_places=2)
    note = models.CharField("Note", max_length=255, blank=True,
                            help_text="Ex : collecte du vendredi, don en espèces...")
    validee = models.BooleanField("Validée définitivement", default=False)
    validee_le = models.DateTimeField(null=True, blank=True)
    validee_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='validations_especes',
    )

    class Meta:
        ordering = ['-date', '-id']
        verbose_name = "Encaissement en espèces"
        verbose_name_plural = "Encaissements en espèces"

    def __str__(self):
        return f"{self.date:%d/%m/%Y} espèces {self.montant}€"


class AchatEspece(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    compte = models.CharField("Compte de caisse associé", max_length=100)
    date = models.DateField()
    fournisseur = models.CharField("Fournisseur", max_length=255)
    intitule = models.CharField("Nature de l'achat", max_length=255)
    montant = models.DecimalField(
        max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))],
    )
    note = models.CharField("Note", max_length=255, blank=True)
    justificatif = models.FileField(
        upload_to='justificatifs/achats-especes/', blank=True,
        validators=[FileExtensionValidator(['pdf', 'jpg', 'jpeg', 'png'])],
    )
    validee = models.BooleanField("Validée définitivement", default=False)
    validee_le = models.DateTimeField(null=True, blank=True)
    validee_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='validations_achats_especes',
    )

    class Meta:
        ordering = ['-date', '-id']
        verbose_name = "Achat en espèces"
        verbose_name_plural = "Achats en espèces"

    def __str__(self):
        return f"{self.intitule} — {self.montant} € ({self.date:%d/%m/%Y})"


class AideFinanciere(models.Model):
    TYPES_AIDE = [
        ('AIDE_DIRECTE', 'Aide directe à une personne (657)'),
        ('DON_ORGANISME', "Don à un organisme d’intérêt général (6238)"),
    ]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    compte = models.CharField("Compte de caisse associé", max_length=100)
    date = models.DateField()
    beneficiaire = models.CharField("Bénéficiaire", max_length=255)
    type_aide = models.CharField("Nature", max_length=20, choices=TYPES_AIDE)
    montant = models.DecimalField(
        max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))],
    )
    note = models.CharField("Référence / motif", max_length=255, blank=True)
    justificatif = models.FileField(
        upload_to='justificatifs/aides/', blank=True,
        validators=[FileExtensionValidator(['pdf', 'jpg', 'jpeg', 'png'])],
    )
    validee = models.BooleanField("Validée définitivement", default=False)
    validee_le = models.DateTimeField(null=True, blank=True)
    validee_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='validations_aides',
    )

    class Meta:
        ordering = ['-date', '-id']
        verbose_name = "Aide financière en espèces"
        verbose_name_plural = "Aides financières en espèces"

    def __str__(self):
        return f"{self.beneficiaire} — {self.montant} € ({self.date:%d/%m/%Y})"


class CotisationAdherent(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    compte = models.CharField("Compte de caisse associé", max_length=100)
    date = models.DateField()
    adherent = models.CharField("Adhérent", max_length=255)
    montant = models.DecimalField(
        max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))],
    )
    note = models.CharField("Référence / motif", max_length=255, blank=True)

    class Meta:
        ordering = ['-date', '-id']
        verbose_name = "Cotisation d'adhérent en espèces"
        verbose_name_plural = "Cotisations d'adhérents en espèces"

    def __str__(self):
        return f"{self.adherent} — {self.montant} € ({self.date:%d/%m/%Y})"
