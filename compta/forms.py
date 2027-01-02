from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User
from django.core.files.uploadedfile import UploadedFile
from django.core.validators import FileExtensionValidator
from django.db.models import Q
from decimal import Decimal

from .extraction import analyser_facture
from .models import (AideFinanciere, AchatEspece, CotisationAdherent, Depense, Don,
                     EncaissementEspeces, FactureAchat, OperationBancaire, ReportAnterieur)


class DateInput(forms.DateInput):
    input_type = 'date'


class FrenchShortDateInput(forms.DateInput):
    input_type = 'text'

    def __init__(self, attrs=None):
        attrs = {'placeholder': 'jj/mm/aa', 'inputmode': 'numeric', **(attrs or {})}
        super().__init__(format='%d/%m/%y', attrs=attrs)


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    widget = MultipleFileInput

    def clean(self, data, initial=None):
        if isinstance(data, (list, tuple)):
            if not data:
                return super().clean(None, initial)
            return [forms.FileField.clean(self, fichier, initial) for fichier in data]
        return super().clean(data, initial)


class PossibleDuplicateMixin:
    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user or (self.instance.user if self.instance.pk else None)
        self.fields['confirmer_doublon'] = forms.BooleanField(
            required=False, widget=forms.HiddenInput(),
        )

    def confirmer_si_doublon_possible(self, queryset, message):
        if self.instance.pk:
            queryset = queryset.exclude(pk=self.instance.pk)
        if not queryset.exists():
            return

        field = self.fields['confirmer_doublon']
        field.widget = forms.CheckboxInput()
        field.label = "J'ai vérifié : cet enregistrement est différent"
        field.help_text = message
        if not self.cleaned_data.get('confirmer_doublon'):
            self.add_error(
                'confirmer_doublon',
                "Vérifiez l'enregistrement similaire, puis confirmez pour continuer.",
            )


class InscriptionArtisanForm(UserCreationForm):
    email = forms.EmailField(required=True)

    class Meta:
        model = User
        fields = ["username", "email"]


class DepenseForm(PossibleDuplicateMixin, forms.ModelForm):
    class Meta:
        model = Depense
        fields = ['titre', 'montant_ht', 'tva_taux', 'categorie',
                  'autre_details', 'date', 'justificatif']
        widgets = {'date': DateInput(format='%Y-%m-%d')}

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('categorie') == 'AUTRE' and not cleaned.get('autre_details'):
            self.add_error('autre_details', "Précisez la catégorie « Autre ».")
        if self.user and all(cleaned.get(field) is not None for field in
                             ('titre', 'montant_ht', 'tva_taux', 'categorie', 'date')):
            similaires = Depense.objects.filter(
                user=self.user, date=cleaned['date'], montant_ht=cleaned['montant_ht'],
                tva_taux=cleaned['tva_taux'], categorie=cleaned['categorie'],
                titre__iexact=cleaned['titre'],
            )
            self.confirmer_si_doublon_possible(
                similaires, "Même titre, catégorie, date et montants qu'une autre dépense.",
            )
        return cleaned


class FactureAchatForm(PossibleDuplicateMixin, forms.ModelForm):
    """Téléversez le fichier : les champs laissés vides sont lus automatiquement
    (fournisseur, nature, montant, date, référence)."""

    CHAMPS_AUTO = ('beneficiaire', 'nature', 'date_facture', 'montant_ttc', 'reference')
    CHAMPS_OBLIGATOIRES = {
        'beneficiaire': "Fournisseur non détecté : saisissez-le.",
        'date_facture': "Date non détectée : saisissez-la.",
        'montant_ttc': "Montant non détecté : saisissez-le.",
    }

    class Meta:
        model = FactureAchat
        fields = [
            'type_piece', 'fichier', 'beneficiaire', 'paye_par', 'nature', 'nature_autre',
            'reference', 'date_facture', 'montant_ttc', 'payee', 'mode_paiement',
        ]
        widgets = {'date_facture': DateInput(format='%Y-%m-%d')}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.auto_detected = []
        for nom in self.CHAMPS_AUTO:
            self.fields[nom].required = False
        self.fields['nature'].choices = [('', '— détecter automatiquement —')] + [
            c for c in self.fields['nature'].choices if c[0]
        ]
        self.fields['fichier'].help_text = (
            "PDF, JPG, JPEG ou PNG. Les champs vides ci-dessous seront remplis automatiquement."
        )
        self.fields['fichier'].widget.attrs['accept'] = '.pdf,.jpg,.jpeg,.png'

    def clean(self):
        cleaned = super().clean()
        fichier = cleaned.get('fichier')
        manquant = any(not cleaned.get(n) for n in self.CHAMPS_AUTO)
        erreur_lecture = None

        # Lecture automatique uniquement pour un NOUVEAU fichier envoyé
        if isinstance(fichier, UploadedFile) and manquant:
            donnees, erreur_lecture = analyser_facture(fichier)
            for champ, valeur in donnees.items():
                if valeur and not cleaned.get(champ):
                    cleaned[champ] = valeur
                    if champ != 'reference':
                        self.auto_detected.append(champ)

        if not cleaned.get('nature'):
            cleaned['nature'] = 'AUTRE'

        for champ, message in self.CHAMPS_OBLIGATOIRES.items():
            if not cleaned.get(champ) and champ not in self.errors:
                self.add_error(champ, message)

        nature_autre = (cleaned.get('nature_autre') or '').strip()
        if cleaned.get('nature') == 'AUTRE':
            nature_selectionnee = self.data.get(self.add_prefix('nature'))
            if nature_selectionnee == 'AUTRE' and not nature_autre:
                self.add_error('nature_autre', "Précisez la nature de la facture.")
            cleaned['nature_autre'] = nature_autre
        else:
            cleaned['nature_autre'] = ''

        if erreur_lecture and self.errors:
            self.add_error(None, f"Lecture automatique impossible : {erreur_lecture}.")

        if (self.user and all(cleaned.get(field) is not None for field in
                              ('beneficiaire', 'date_facture', 'montant_ttc'))):
            similaires = FactureAchat.objects.filter(
                user=self.user, beneficiaire__iexact=cleaned['beneficiaire'],
                date_facture=cleaned['date_facture'], montant_ttc=cleaned['montant_ttc'],
            )
            reference = cleaned.get('reference', '').strip()
            similaires = similaires.filter(reference__iexact=reference if reference else '')
            self.confirmer_si_doublon_possible(
                similaires, "Même fournisseur, référence, date et montant qu'une autre facture.",
            )

        self.instance.lecture_auto = bool(self.auto_detected)
        return cleaned


class DonForm(PossibleDuplicateMixin, forms.ModelForm):
    class Meta:
        model = Don
        fields = ['donateur', 'montant', 'date', 'note', 'situation', 'compte',
                  'operation', 'encaissement', 'justificatif']
        widgets = {
            'date': DateInput(format='%Y-%m-%d'),
            'justificatif': forms.FileInput(attrs={'accept': '.pdf,.jpg,.jpeg,.png'}),
        }

    def __init__(self, *args, comptes=None, **kwargs):
        super().__init__(*args, **kwargs)
        noms = list(comptes or []) or ["Caisse d'Epargne"]
        if self.instance.pk and self.instance.compte and self.instance.compte not in noms:
            noms.append(self.instance.compte)
        self.fields['compte'] = forms.ChoiceField(
            label='Compte associé', required=False, choices=[('', '— choisir —')] + [(n, n) for n in noms],
            help_text="Pour un nouveau don en espèces ou bancaire en attente.",
        )
        self.fields['situation'].required = False
        self.fields['situation'].help_text = (
            "Une recette existante doit être liée ci-dessous. Un don bancaire en attente "
            "n'entre dans le bilan qu'après rapprochement avec le relevé."
        )
        self.fields['montant'] = forms.DecimalField(
            label='Montant', max_digits=10, decimal_places=2, min_value=Decimal('0.01'),
        )
        operations = OperationBancaire.objects.none()
        encaissements = EncaissementEspeces.objects.none()
        if self.user:
            operations = OperationBancaire.objects.filter(
                releve__user=self.user, montant__gt=0,
            ).exclude(type_op='DEPOT_ESPECES').filter(
                Q(don_lie__isnull=True) | Q(don_lie=self.instance.pk),
            ).select_related('releve')
            encaissements = EncaissementEspeces.objects.filter(user=self.user).filter(
                Q(don_lie__isnull=True) | Q(don_lie=self.instance.pk),
            )
        self.fields['operation'].queryset = operations
        self.fields['operation'].label = 'Opération bancaire existante'
        self.fields['operation'].label_from_instance = (
            lambda operation: f'{operation.releve.compte} — {operation}'
        )
        self.fields['encaissement'].queryset = encaissements
        self.fields['encaissement'].label = 'Encaissement en espèces existant'
        self.fields['encaissement'].label_from_instance = (
            lambda encaissement: f'{encaissement.compte} — {encaissement} — {encaissement.note}'
        )
        self.fields['justificatif'].help_text = 'Facultatif : PDF, JPG, JPEG ou PNG.'
        self.fields['confirmer_recette_distincte'] = forms.BooleanField(
            required=False, widget=forms.HiddenInput(),
        )

    def clean(self):
        cleaned = super().clean()
        situation = cleaned.get('situation') or 'A_QUALIFIER'
        cleaned['situation'] = situation
        operation = cleaned.get('operation')
        encaissement = cleaned.get('encaissement')
        montant = cleaned.get('montant')
        date_don = cleaned.get('date')
        if situation in ('ESPECES', 'BANQUE_ATTENTE') and not cleaned.get('compte'):
            self.add_error('compte', 'Choisissez le compte associé.')
        if situation == 'EXISTANT':
            if bool(operation) == bool(encaissement):
                self.add_error(None, 'Choisissez une seule recette existante : banque ou espèces.')
            recette = operation or encaissement
            if recette and montant is not None and recette.montant != montant:
                self.add_error('montant', 'Le montant doit correspondre à la recette liée.')
            date_recette = operation.date_operation if operation else encaissement.date if encaissement else None
            if date_recette and date_don and date_recette.year != date_don.year:
                self.add_error('date', 'Le don et la recette liée doivent appartenir au même exercice.')
            cleaned['compte'] = ''
        elif operation or encaissement:
            self.add_error(None, 'Retirez la recette liée ou choisissez « Recette déjà enregistrée ».')
        elif situation == 'A_QUALIFIER':
            cleaned['compte'] = ''
        if (self.user and situation == 'ESPECES' and cleaned.get('compte')
                and date_don and montant is not None
                and EncaissementEspeces.objects.filter(
                    user=self.user, compte=cleaned['compte'], date=date_don, montant=montant,
                ).exists()):
            champ = self.fields['confirmer_recette_distincte']
            champ.widget = forms.CheckboxInput()
            champ.label = "J'ai vérifié : ce don est distinct de l'encaissement en espèces existant"
            champ.help_text = "Une recette de même compte, date et montant existe. Si c'est le même don, liez-la."
            if not cleaned.get('confirmer_recette_distincte'):
                self.add_error('confirmer_recette_distincte', "Vérifiez la recette existante ou confirmez.")
        if self.user and all(cleaned.get(field) is not None for field in
                             ('donateur', 'montant', 'date')):
            similaires = Don.objects.filter(
                user=self.user, donateur__iexact=cleaned['donateur'],
                montant=cleaned['montant'], date=cleaned['date'],
            )
            self.confirmer_si_doublon_possible(
                similaires, "Même donateur, date et montant qu'un autre don.",
            )
        return cleaned


class ReportForm(forms.ModelForm):
    class Meta:
        model = ReportAnterieur
        fields = ['montant', 'note']


class ReleveForm(forms.Form):
    compte = forms.CharField(
        label="Compte", required=False, max_length=100,
        widget=forms.TextInput(attrs={'list': 'comptes-existants', 'autocomplete': 'off'}),
        help_text="Facultatif. Laissez vide pour détecter automatiquement la banque dans le PDF. "
                  "Saisissez un nom seulement pour distinguer plusieurs comptes.",
    )
    fichiers = MultipleFileField(
        label="Relevés de compte (PDF)",
        validators=[FileExtensionValidator(['pdf'])],
        widget=MultipleFileInput(attrs={'accept': '.pdf'}),
        help_text="Sélectionnez un ou plusieurs relevés mensuels PDF (Caisse d'Epargne, "
                  "La Banque Postale ou Société Générale). Les opérations sont lues et "
                  "classées automatiquement.",
    )


class OperationForm(forms.ModelForm):
    class Meta:
        model = OperationBancaire
        fields = ['type_op', 'intitule']

    def clean_type_op(self):
        type_op = self.cleaned_data['type_op']
        if (self.instance.pk and getattr(self.instance, 'don_lie', None)
                and type_op == 'DEPOT_ESPECES'):
            raise forms.ValidationError("Détachez d'abord le don lié avant de classer cette opération comme dépôt.")
        return type_op


class EspecesForm(PossibleDuplicateMixin, forms.ModelForm):
    date = forms.DateField(
        input_formats=['%d/%m/%y', '%Y-%m-%d'], widget=FrenchShortDateInput(),
    )

    class Meta:
        model = EncaissementEspeces
        fields = ['compte', 'date', 'montant', 'note']

    def __init__(self, *args, comptes=None, **kwargs):
        super().__init__(*args, **kwargs)
        noms = list(comptes or []) or ["Caisse d'Epargne"]
        if self.instance.pk and self.instance.compte not in noms:
            noms.append(self.instance.compte)
        self.fields['compte'] = forms.ChoiceField(label="Compte", choices=[(n, n) for n in noms])
        self.fields['montant'].min_value = 0
        self.fields['montant'].help_text = "Montant encaissé en espèces, non visible sur le relevé bancaire."
        self.fields['confirmer_don_distinct'] = forms.BooleanField(
            required=False, widget=forms.HiddenInput(),
        )

    def clean(self):
        cleaned = super().clean()
        don = getattr(self.instance, 'don_lie', None) if self.instance.pk else None
        if don:
            if cleaned.get('montant') is not None and cleaned['montant'] != don.montant:
                self.add_error('montant', "Détachez d'abord le don lié avant de modifier ce montant.")
            if cleaned.get('date') and cleaned['date'].year != don.date.year:
                self.add_error('date', "Détachez d'abord le don lié avant de changer d'exercice.")
        if (self.user and cleaned.get('compte') and cleaned.get('date')
                and cleaned.get('montant') is not None
                and Don.objects.filter(
                    user=self.user, situation='ESPECES', compte=cleaned['compte'],
                    date=cleaned['date'], montant=cleaned['montant'],
                ).exists()):
            champ = self.fields['confirmer_don_distinct']
            champ.widget = forms.CheckboxInput()
            champ.label = "J'ai vérifié : cet encaissement est distinct du don existant"
            champ.help_text = "Un don en espèces de même compte, date et montant est déjà comptabilisé."
            if not cleaned.get('confirmer_don_distinct'):
                self.add_error('confirmer_don_distinct', "Vérifiez le don existant ou confirmez.")
        if self.user and all(cleaned.get(field) is not None for field in
                             ('compte', 'date', 'montant', 'note')):
            similaires = EncaissementEspeces.objects.filter(
                user=self.user, compte=cleaned['compte'], date=cleaned['date'],
                montant=cleaned['montant'], note__iexact=cleaned['note'],
            )
            self.confirmer_si_doublon_possible(
                similaires, "Même compte, date, montant et note qu'un autre encaissement.",
            )
        return cleaned


class AchatEspeceForm(PossibleDuplicateMixin, forms.ModelForm):
    date = forms.DateField(
        input_formats=['%d/%m/%y', '%Y-%m-%d'], widget=FrenchShortDateInput(),
    )
    montant = forms.DecimalField(
        label='Montant', max_digits=12, decimal_places=2, min_value=Decimal('0.01'),
    )

    class Meta:
        model = AchatEspece
        fields = ['compte', 'date', 'fournisseur', 'intitule', 'montant',
                  'note', 'justificatif']

    def __init__(self, *args, comptes=None, **kwargs):
        super().__init__(*args, **kwargs)
        noms = list(comptes or []) or ["Caisse d'Epargne"]
        if self.instance.pk and self.instance.compte not in noms:
            noms.append(self.instance.compte)
        self.fields['compte'] = forms.ChoiceField(
            label="Compte de caisse associé", choices=[(nom, nom) for nom in noms],
        )
        self.fields['justificatif'].required = False

    def clean(self):
        cleaned = super().clean()
        champs = ('compte', 'date', 'fournisseur', 'intitule', 'montant')
        if self.user and all(cleaned.get(champ) is not None for champ in champs):
            similaires = AchatEspece.objects.filter(
                user=self.user, compte=cleaned['compte'], date=cleaned['date'],
                fournisseur__iexact=cleaned['fournisseur'],
                intitule__iexact=cleaned['intitule'], montant=cleaned['montant'],
            )
            self.confirmer_si_doublon_possible(
                similaires, "Même fournisseur, nature, date et montant qu'un autre achat.",
            )
        return cleaned


class AideFinanciereForm(PossibleDuplicateMixin, forms.ModelForm):
    date = forms.DateField(
        input_formats=['%d/%m/%y', '%Y-%m-%d'], widget=FrenchShortDateInput(),
    )
    montant = forms.DecimalField(
        label='Montant', max_digits=12, decimal_places=2, min_value=Decimal('0.01'),
    )

    class Meta:
        model = AideFinanciere
        fields = ['compte', 'date', 'beneficiaire', 'type_aide', 'montant', 'note',
                  'justificatif']

    def __init__(self, *args, comptes=None, **kwargs):
        super().__init__(*args, **kwargs)
        noms = list(comptes or []) or ["Caisse d'Epargne"]
        if self.instance.pk and self.instance.compte not in noms:
            noms.append(self.instance.compte)
        self.fields['compte'] = forms.ChoiceField(
            label="Compte de caisse associé", choices=[(nom, nom) for nom in noms],
        )
        self.fields['montant'].help_text = "Montant versé en espèces."
        self.fields['justificatif'].required = False

    def clean(self):
        cleaned = super().clean()
        champs = ('compte', 'date', 'beneficiaire', 'type_aide', 'montant')
        if self.user and all(cleaned.get(champ) is not None for champ in champs):
            similaires = AideFinanciere.objects.filter(
                user=self.user, compte=cleaned['compte'], date=cleaned['date'],
                beneficiaire__iexact=cleaned['beneficiaire'],
                type_aide=cleaned['type_aide'], montant=cleaned['montant'],
            )
            self.confirmer_si_doublon_possible(
                similaires, "Même bénéficiaire, date, nature et montant qu'une autre aide.",
            )
        return cleaned


class CotisationAdherentForm(PossibleDuplicateMixin, forms.ModelForm):
    montant = forms.DecimalField(
        label='Montant', max_digits=12, decimal_places=2, min_value=Decimal('0.01'),
    )

    class Meta:
        model = CotisationAdherent
        fields = ['compte', 'date', 'adherent', 'montant', 'note']
        widgets = {'date': DateInput(format='%Y-%m-%d')}

    def __init__(self, *args, comptes=None, **kwargs):
        super().__init__(*args, **kwargs)
        noms = list(comptes or []) or ["Caisse d'Epargne"]
        if self.instance.pk and self.instance.compte not in noms:
            noms.append(self.instance.compte)
        self.fields['compte'] = forms.ChoiceField(
            label="Compte de caisse associé", choices=[(nom, nom) for nom in noms],
        )
        self.fields['note'].required = False

    def clean(self):
        cleaned = super().clean()
        champs = ('compte', 'date', 'adherent', 'montant')
        if self.user and all(cleaned.get(champ) is not None for champ in champs):
            similaires = CotisationAdherent.objects.filter(
                user=self.user, compte=cleaned['compte'], date=cleaned['date'],
                adherent__iexact=cleaned['adherent'], montant=cleaned['montant'],
            )
            self.confirmer_si_doublon_possible(
                similaires, "Même adhérent, date et montant qu'une autre cotisation.",
            )
        return cleaned
