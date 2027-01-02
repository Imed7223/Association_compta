import csv
import io
from decimal import Decimal
from django.http import Http404
from django.views.decorators.http import require_POST
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.decorators import login_required
from django.db.models import Q, Sum
from django.http import FileResponse, Http404, HttpResponse
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal as D
import re

from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.utils import timezone
from django.views.generic import (CreateView, DeleteView, DetailView, FormView,
                                  ListView, TemplateView, UpdateView, View)

from .forms import (
    AideFinanciereForm,
    AchatEspeceForm,
    CotisationAdherentForm,
    DepenseForm,
    DonForm,
    FactureAchatForm,
    InscriptionArtisanForm,
    OperationForm,
    ReleveForm,
    ReportForm,
    EspecesForm,
)
from .models import (AideFinanciere, AchatEspece, CotisationAdherent, Depense, Don,
                     EncaissementEspeces, FactureAchat, OperationBancaire,
                     RegleClassement, ReleveBancaire, ReportAnterieur)
from .releve import (BANQUES, MODE_DEPENSE, REGLES_PAR_DEFAUT, TYPES, TYPES_CREDIT, analyser_releve,
                     classer, trouver_intitule)
from .graphique import etapes_bilan, svg_repartition_depenses, svg_waterfall
from django.utils.safestring import mark_safe


# ---------------------------------------------------------------
# Inscription
# ---------------------------------------------------------------
class InscriptionView(CreateView):
    form_class = InscriptionArtisanForm
    success_url = reverse_lazy('login')
    template_name = 'registration/signup.html'


# ---------------------------------------------------------------
# Tableau de bord : totaux + trésorerie (données de l'utilisateur connecté uniquement)
# ---------------------------------------------------------------
class DashboardView(LoginRequiredMixin, TemplateView):
    template_name = 'compta/dashboard.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        zero = Decimal('0.00')

        annees_donnees = _annees_utilisateur(user)
        annees, annee = _selection_annee(self.request, annees_donnees)

        factures = FactureAchat.objects.filter(
            user=user, date_facture__year=annee,
        ).order_by('-date_facture')
        depenses = Depense.objects.filter(
            user=user, date__year=annee,
        ).order_by('-date')
        dons = Don.objects.filter(user=user, date__year=annee).order_by('-date')

        # Seules les factures d'achat payées sortent de la trésorerie
        total_factures = (
            factures.filter(payee=True).aggregate(t=Sum('montant_ttc'))['t'] or zero
        )
        total_factures_impayees = (
            factures.filter(payee=False).aggregate(t=Sum('montant_ttc'))['t'] or zero
        )
        # montant_ttc de Depense est une propriété Python : on additionne en Python
        total_depenses = sum((d.montant_ttc for d in depenses), zero)
        total_dons = dons.aggregate(t=Sum('montant'))['t'] or zero
        report = ReportAnterieur.objects.filter(user=user).first()
        report_anterieur = report.montant if report else zero

        # --- comptes bancaires (relevés importés) : un bloc par compte
        comptes_bancaires = []
        comptes_utilisateur = liste_comptes(user)
        for nom in comptes_utilisateur:
            releves = ReleveBancaire.objects.filter(
                user=user, compte=nom, date_fin__year=annee,
            )
            dernier = releves.first()
            if not dernier:
                continue
            premier = releves.order_by('date_fin').first()
            encaissements = depenses_banque = cotisations_bancaires = zero
            depots_especes = zero
            depenses_par_intitule = defaultdict(lambda: zero)
            for o in OperationBancaire.objects.filter(releve__user=user, releve__compte=nom,
                                                      date_operation__year=annee).select_related('don_lie'):
                if o.montant > 0:
                    if o.type_op == 'DEPOT_ESPECES':
                        depots_especes += o.montant
                    else:
                        encaissements += o.montant
                        if not getattr(o, 'don_lie', None) and est_cotisation(f'{o.intitule} {o.libelle}'):
                            cotisations_bancaires += o.montant
                else:
                    depenses_banque -= o.montant
                    compte_charge, _ = _compte_charge(
                        o.type_op, f'{o.intitule} {o.libelle}',
                    )
                    poste = (
                        'Aides versées' if compte_charge == '657000'
                        else 'Dons aux organismes' if compte_charge == '623800'
                        else o.intitule or 'Sans intitulé'
                    )
                    depenses_par_intitule[poste] -= o.montant
            especes_recues = (EncaissementEspeces.objects.filter(
                user=user, compte=nom, date__year=annee,
            ).aggregate(t=Sum('montant'))['t'] or zero)
            especes_recues += _dons_especes(user, annee, nom).aggregate(
                t=Sum('montant'),
            )['t'] or zero
            achats_especes = AchatEspece.objects.filter(
                user=user, compte=nom, date__year=annee,
            )
            total_achats_especes = achats_especes.aggregate(t=Sum('montant'))['t'] or zero
            factures_especes = _factures_especes_pour_compte(user, nom, annee)
            total_factures_especes = (
                factures_especes.aggregate(t=Sum('montant_ttc'))['t'] or zero
            )
            cotisations_especes = (CotisationAdherent.objects.filter(
                user=user, compte=nom, date__year=annee,
            ).aggregate(t=Sum('montant'))['t'] or zero)
            aides = AideFinanciere.objects.filter(
                user=user, compte=nom, date__year=annee,
            )
            total_aides = aides.aggregate(t=Sum('montant'))['t'] or zero
            depenses_caisse = total_aides + total_achats_especes + total_factures_especes
            aides_directes = aides.filter(type_aide='AIDE_DIRECTE').aggregate(
                t=Sum('montant'),
            )['t'] or zero
            dons_organismes = aides.filter(type_aide='DON_ORGANISME').aggregate(
                t=Sum('montant'),
            )['t'] or zero
            depenses_banque += total_aides
            depenses_par_intitule['Aides versées'] += aides_directes
            depenses_par_intitule['Dons aux organismes'] += dons_organismes
            depenses_banque += total_achats_especes
            for achat in achats_especes:
                depenses_par_intitule[achat.intitule] += achat.montant
            depenses_banque += total_factures_especes
            for facture in factures_especes:
                poste = facture.nature_affichee
                depenses_par_intitule[poste] += facture.montant_ttc
            especes = (
                especes_recues + cotisations_especes - total_aides
                - total_achats_especes - total_factures_especes - depots_especes
            )
            encaissements += especes_recues + cotisations_especes
            cloture = dernier.solde_final + especes
            ecart = cloture - (premier.solde_initial + encaissements - depenses_banque)
            etapes = etapes_bilan(
                premier.solde_initial,
                encaissements,
                depenses_banque,
                ecart,
                cloture,
                premier.date_solde_initial,
                dernier.date_fin,
            )
            total_cotisations = cotisations_especes + cotisations_bancaires
            comptes_bancaires.append({
                'nom': nom, 'dernier': dernier, 'premier': premier, 'annee': annee,
                'encaissements': encaissements,
                'encaissements_especes': especes_recues + cotisations_especes,
                'depenses_caisse': depenses_caisse,
                'especes': especes, 'variation_caisse': especes,
                'cotisations': total_cotisations, 'depenses': depenses_banque,
                'resultat': encaissements - depenses_banque,
                'plusieurs': False, 'svg_bilan': mark_safe(svg_waterfall(etapes)),
                'svg_repartition': mark_safe(svg_repartition_depenses(depenses_par_intitule.items())),
            })
        for c in comptes_bancaires:
            c['plusieurs'] = len(comptes_bancaires) > 1

        context.update({
            'comptes_bancaires': comptes_bancaires,
            'factures': factures,
            'depenses': depenses,
            'dons': dons,
            'total_factures': total_factures,
            'total_factures_impayees': total_factures_impayees,
            'total_depenses': total_depenses,
            'total_dons': total_dons,
            'report_anterieur': report_anterieur,
            'annees': annees,
            'annee': annee,
            'factures_especes_compte_indetermine': (
                _factures_especes_compte_indetermine(user, annee)
            ),
            'tresorerie': report_anterieur + total_dons - total_factures - total_depenses,
        })
        return context


# ---------------------------------------------------------------
# Création : on rattache toujours l'objet à l'utilisateur connecté
# ---------------------------------------------------------------
class UserOwnedCreateView(LoginRequiredMixin, CreateView):
    success_url = reverse_lazy('dashboard')

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def form_valid(self, form):
        form.instance.user = self.request.user
        return super().form_valid(form)


class DepenseCreateView(UserOwnedCreateView):
    model = Depense
    form_class = DepenseForm
    template_name = 'compta/depense_form.html'


class FactureAchatCreateView(UserOwnedCreateView):
    model = FactureAchat
    form_class = FactureAchatForm
    template_name = 'compta/facture_form.html'

    def form_valid(self, form):
        response = super().form_valid(form)
        if form.auto_detected:
            f = self.object
            messages.success(
                self.request,
                f"Facture lue automatiquement : {f.beneficiaire} · {f.nature_affichee} · "
                f"{f.montant_ttc} € · {f.date_facture:%d/%m/%Y}. "
                f"Vérifiez et cliquez sur « Modifier » si besoin.",
            )
        return response


class FactureAchatUpdateView(LoginRequiredMixin, UpdateView):
    """Corriger une facture (si la lecture automatique s'est trompée)."""
    model = FactureAchat
    form_class = FactureAchatForm
    template_name = 'compta/facture_form.html'
    success_url = reverse_lazy('dashboard')

    def get_queryset(self):
        return FactureAchat.objects.filter(user=self.request.user)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def form_valid(self, form):
        form.instance.lecture_auto = False  # corrigé par l'utilisateur
        return super().form_valid(form)


class DonCreateView(UserOwnedCreateView):
    model = Don
    form_class = DonForm
    template_name = 'compta/don_form.html'
    success_url = reverse_lazy('dons')

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['comptes'] = liste_comptes(self.request.user)
        return kwargs


class DonsListView(LoginRequiredMixin, ListView):
    template_name = 'compta/dons_list.html'

    def get_queryset(self):
        queryset = Don.objects.filter(user=self.request.user).select_related('operation', 'encaissement')
        self.annees, self.annee = _selection_annee(
            self.request, _annees_utilisateur(self.request.user),
        )
        return queryset.filter(date__year=self.annee).order_by('-date', '-pk')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update({
            'total': sum((don.montant for don in context['object_list']), D('0')),
            'annees': self.annees,
            'annee': self.annee,
        })
        return context


class DonOwnedMixin(LoginRequiredMixin):
    model = Don

    def get_queryset(self):
        return Don.objects.filter(user=self.request.user)

    def get_success_url(self):
        return f"{reverse_lazy('dons')}?annee={self.object.date.year}"


class DonDetailView(DonOwnedMixin, DetailView):
    template_name = 'compta/don_detail.html'


class DonUpdateView(DonOwnedMixin, UpdateView):
    form_class = DonForm
    template_name = 'compta/don_form.html'

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        kwargs['comptes'] = liste_comptes(self.request.user)
        return kwargs


class DonDeleteView(DonOwnedMixin, DeleteView):
    template_name = 'compta/don_confirm_delete.html'


@login_required
def telecharger_justificatif_don(request, pk):
    don = get_object_or_404(Don, pk=pk, user=request.user)
    if not don.justificatif:
        raise Http404("Aucun justificatif n’est associé à ce don.")
    return FileResponse(don.justificatif.open('rb'), as_attachment=True)


# ---------------------------------------------------------------
# Consultation / téléchargement d'une facture
# ---------------------------------------------------------------
@login_required
def imprimer_facture(request, pk):
    facture = get_object_or_404(FactureAchat, pk=pk, user=request.user)
    return render(request, 'compta/facture_pdf.html', {'facture': facture})


@login_required
def telecharger_facture(request, pk):
    """Renvoie le fichier (PDF ou image) uniquement à son propriétaire."""
    facture = get_object_or_404(FactureAchat, pk=pk, user=request.user)
    return FileResponse(facture.fichier.open('rb'), as_attachment=False)


# ---------------------------------------------------------------
# Report à nouveau (dons des périodes précédentes)
# ---------------------------------------------------------------
class ReportUpdateView(LoginRequiredMixin, UpdateView):
    form_class = ReportForm
    template_name = 'compta/report_form.html'
    success_url = reverse_lazy('dashboard')

    def get_object(self, queryset=None):
        obj, _ = ReportAnterieur.objects.get_or_create(user=self.request.user)
        return obj


# ===============================================================
# RELEVÉS BANCAIRES (comme les feuilles ENCAISSEMENTS / DEPENSES / BILAN de l'Excel)
# ===============================================================
MOIS = ['Janv.', 'Févr.', 'Mars', 'Avril', 'Mai', 'Juin',
        'Juil.', 'Août', 'Sept.', 'Oct.', 'Nov.', 'Déc.']


def _compte_est_un_libelle_mois(compte):
    mois = (
        r'janvier|janv\.?|février|fevrier|févr\.?|fevr\.?|mars|avril|avr\.?|mai|juin|'
        r'juillet|juil\.?|août|aout|septembre|sept\.?|octobre|oct\.?|novembre|nov\.?|'
        r'décembre|decembre|déc\.?|dec\.?'
    )
    return bool(re.fullmatch(rf'(?:{mois})[\s_-]*\d{{4}}', compte.strip(), re.IGNORECASE))


def liste_comptes(user):
    """Noms des comptes bancaires de l'utilisateur (le plus ancien en premier)."""
    noms = []
    for nom in ReleveBancaire.objects.filter(user=user).order_by('cree_le').values_list('compte', flat=True):
        if nom not in noms:
            noms.append(nom)
    return noms


def _selection_annee(request, annees_donnees):
    annee_courante = date.today().year
    debut = min(annees_donnees | {annee_courante - 1})
    fin = max(annees_donnees | {annee_courante + 1})
    annees = list(range(fin, debut - 1, -1))
    annee_defaut = max(annees_donnees, default=annee_courante)
    try:
        annee = int(request.GET.get('annee'))
    except (TypeError, ValueError):
        annee = annee_defaut
    if annee not in annees:
        annee = annee_defaut
    return annees, annee


def _annees_donnees(*sources):
    return {
        valeur.year
        for queryset, champ in sources
        for valeur in queryset.dates(champ, 'year')
    }


def _annees_utilisateur(user):
    return _annees_donnees(
        (FactureAchat.objects.filter(user=user), 'date_facture'),
        (Depense.objects.filter(user=user), 'date'),
        (Don.objects.filter(user=user), 'date'),
        (ReleveBancaire.objects.filter(user=user), 'date_fin'),
        (OperationBancaire.objects.filter(releve__user=user), 'date_operation'),
        (EncaissementEspeces.objects.filter(user=user), 'date'),
        (AchatEspece.objects.filter(user=user), 'date'),
        (AideFinanciere.objects.filter(user=user), 'date'),
        (CotisationAdherent.objects.filter(user=user), 'date'),
    )


def _dons_especes(user, annee, compte=None):
    dons = Don.objects.filter(user=user, situation='ESPECES', date__year=annee)
    if compte is not None:
        dons = dons.filter(compte=compte)
    return dons


def _factures_especes_sans_rapprochement(user):
    return FactureAchat.objects.filter(
        user=user, payee=True, mode_paiement='ESPECES',
        operation__isnull=True, achat_espece__isnull=True, encaissement__isnull=True,
    ).exclude(type_piece='RECU_DON')


def _factures_especes_pour_compte(user, compte, annee):
    comptes = liste_comptes(user)
    if len(comptes) != 1 or comptes[0] != compte:
        return FactureAchat.objects.none()
    return _factures_especes_sans_rapprochement(user).filter(date_facture__year=annee)


def _factures_especes_compte_indetermine(user, annee=None):
    if len(liste_comptes(user)) == 1:
        return False
    factures = _factures_especes_sans_rapprochement(user)
    if annee is not None:
        factures = factures.filter(date_facture__year=annee)
    return factures.exists()


class ReleveListView(LoginRequiredMixin, ListView):
    template_name = 'compta/releve_list.html'

    def _selection_annee(self):
        self.annees, self.annee = _selection_annee(
            self.request, _annees_utilisateur(self.request.user),
        )

    def get_queryset(self):
        self._selection_annee()
        return ReleveBancaire.objects.filter(
            user=self.request.user, date_fin__year=self.annee,
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update({'annees': self.annees, 'annee': self.annee})
        return context


class ReleveImportView(LoginRequiredMixin, FormView):
    form_class = ReleveForm
    template_name = 'compta/releve_form.html'

    @staticmethod
    def _regles(user):
        regles = RegleClassement.objects.filter(user=user)
        if not regles.exists():
            RegleClassement.objects.bulk_create(
                [RegleClassement(user=user, motif=m, intitule=i) for m, i in REGLES_PAR_DEFAUT]
            )
            regles = RegleClassement.objects.filter(user=user)
        return [(r.motif, r.intitule) for r in regles]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['comptes'] = liste_comptes(self.request.user)
        return context

    def form_valid(self, form):
        user = self.request.user
        compte_saisi = (form.cleaned_data.get('compte') or '').strip()
        releves_a_importer = []
        identifiants = set()

        for fichier in form.cleaned_data['fichiers']:
            data = fichier.read()
            fichier.seek(0)
            try:
                info = analyser_releve(data)
            except ImportError:
                form.add_error('fichiers', f"{fichier.name} : module manquant : pip install pymupdf")
                continue
            except Exception as e:
                form.add_error('fichiers', f"{fichier.name} : lecture impossible : {e}.")
                continue

            compte = (compte_saisi if compte_saisi and not _compte_est_un_libelle_mois(compte_saisi)
                      else BANQUES[info['banque']])
            identifiant = (compte, info['numero'], info['date_fin'])
            if identifiant in identifiants or ReleveBancaire.objects.filter(
                user=user, compte=compte, numero=info['numero'], date_fin=info['date_fin'],
            ).exists():
                form.add_error(
                    'fichiers',
                    f"{fichier.name} : le relevé n° {info['numero']} au "
                    f"{info['date_fin']:%d/%m/%Y} ({compte}) est déjà importé ou sélectionné.",
                )
                continue

            identifiants.add(identifiant)
            releves_a_importer.append((fichier, info, compte))

        if form.errors:
            return self.form_invalid(form)

        regles = self._regles(user)
        releves_crees = []
        nombre_operations = 0
        with transaction.atomic():
            for fichier, info, compte in releves_a_importer:
                releve = ReleveBancaire.objects.create(
                    user=user, compte=compte, numero=info['numero'], date_fin=info['date_fin'],
                    date_ouverture=info['date_ouverture'], solde_initial=info['solde_initial'],
                    solde_final=info['solde_final'], fichier=fichier,
                    avertissements='\n'.join(info['avertissements']),
                )
                operations = []
                for o in info['operations']:
                    type_op = classer(o['libelle'], o['montant'])
                    operations.append(OperationBancaire(
                        releve=releve, date_operation=o['date_operation'], date_valeur=o['date_valeur'],
                        libelle=o['libelle'], detail=o['detail'], montant=o['montant'], type_op=type_op,
                        intitule=trouver_intitule(type_op, o['libelle'], o['detail'], regles),
                    ))
                OperationBancaire.objects.bulk_create(operations)
                releves_crees.append(releve)
                nombre_operations += len(operations)

        if len(releves_crees) == 1:
            releve = releves_crees[0]
            messages.success(
                self.request,
                f"Relevé n° {releve.numero} ({releve.compte}) importé : "
                f"{nombre_operations} opérations classées automatiquement. Vérifiez les intitulés.",
            )
            return redirect('releve_detail', pk=releve.pk)

        messages.success(
            self.request,
            f"{len(releves_crees)} relevés importés : {nombre_operations} opérations "
            "classées automatiquement. Vérifiez les intitulés.",
        )
        return redirect('releves')


class ReleveRegroupementAutoView(LoginRequiredMixin, View):
    def post(self, request):
        releves = ReleveBancaire.objects.filter(user=request.user)
        modifications = []
        erreurs = []
        identifiants = set()

        for releve in releves:
            try:
                with releve.fichier.open('rb') as fichier:
                    info = analyser_releve(fichier.read())
                compte_detecte = BANQUES[info['banque']]
            except Exception as e:
                erreurs.append(f"{releve.fichier.name} : {e}")
                continue

            if not _compte_est_un_libelle_mois(releve.compte):
                continue

            identifiant = (compte_detecte, info['numero'], info['date_fin'])
            doublon = identifiant in identifiants or ReleveBancaire.objects.filter(
                user=request.user, compte=compte_detecte,
                numero=info['numero'], date_fin=info['date_fin'],
            ).exclude(pk=releve.pk).exists()
            if doublon:
                erreurs.append(
                    f"{releve.fichier.name} : un relevé de cette banque et de cette période "
                    "est déjà associé à ce compte."
                )
                continue

            identifiants.add(identifiant)
            releve.compte = compte_detecte
            modifications.append(releve)

        if modifications:
            with transaction.atomic():
                ReleveBancaire.objects.bulk_update(modifications, ['compte'])

        if modifications:
            messages.success(
                request,
                f"{len(modifications)} relevés regroupés automatiquement par banque à partir de leurs PDF.",
            )
        elif not erreurs:
            messages.info(request, "Aucun libellé de mois à corriger. Les relevés sont déjà regroupés.")

        if erreurs:
            messages.warning(
                request,
                f"{len(erreurs)} relevé(s) n'ont pas pu être retraité(s) : {'; '.join(erreurs)}",
            )
        return redirect('releves')


class ReleveDetailView(LoginRequiredMixin, DetailView):
    template_name = 'compta/releve_detail.html'
    context_object_name = 'releve'

    def get_queryset(self):
        return ReleveBancaire.objects.filter(user=self.request.user)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        operations = list(self.object.operations.all())
        totaux = defaultdict(lambda: [0, D('0')])
        for o in operations:
            totaux[o.type_op][0] += 1
            totaux[o.type_op][1] += o.montant
        resume = [{'libelle': label, 'nombre': totaux[code][0], 'total': totaux[code][1]}
                  for code, label in TYPES if code in totaux]
        credit = sum((o.montant for o in operations if o.montant > 0), D('0'))
        debit = sum((o.montant for o in operations if o.montant < 0), D('0'))
        context.update({'operations': operations, 'resume': resume,
                        'total_credit': credit, 'total_debit': debit})
        return context


class ReleveDeleteView(LoginRequiredMixin, DeleteView):
    template_name = 'compta/releve_confirm_delete.html'
    success_url = reverse_lazy('releves')
    context_object_name = 'releve'

    def get_queryset(self):
        return ReleveBancaire.objects.filter(user=self.request.user)


class OperationUpdateView(LoginRequiredMixin, UpdateView):
    form_class = OperationForm
    template_name = 'compta/operation_form.html'

    def get_queryset(self):
        return OperationBancaire.objects.filter(releve__user=self.request.user)

    def get_success_url(self):
        return reverse_lazy('releve_detail', args=[self.object.releve_id])


class AnneeMixin:
    """Choix du compte (?compte=...) et de l'année (?annee=2026) affichés."""

    def contexte_annee(self):
        comptes = liste_comptes(self.request.user)
        compte = self.request.GET.get('compte')
        if compte not in comptes:
            compte = comptes[0] if comptes else ''
        self.compte = compte
        base = OperationBancaire.objects.filter(releve__user=self.request.user, releve__compte=compte)
        annees, annee = _selection_annee(
            self.request, _annees_utilisateur(self.request.user),
        )
        self.annee = annee
        self.operations_annee = base.filter(date_operation__year=annee)
        return {'annee': annee, 'annees': annees, 'compte': compte, 'comptes': comptes}


class EncaissementsView(LoginRequiredMixin, AnneeMixin, TemplateView):
    """Feuille ENCAISSEMENTS : total par mois et par catégorie."""
    template_name = 'compta/encaissements.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(self.contexte_annee())
        labels = dict(TYPES)
        labels['DEPOT_ESPECES'] = "Espèces encaissées hors relevé"
        tableau = {code: [D('0')] * 12 for code in TYPES_CREDIT}
        for o in self.operations_annee.filter(type_op__in=TYPES_CREDIT).exclude(
                type_op='DEPOT_ESPECES'):
            tableau[o.type_op][o.date_operation.month - 1] += o.montant
        for e in EncaissementEspeces.objects.filter(user=self.request.user, compte=self.compte,
                                                    date__year=self.annee):
            tableau['DEPOT_ESPECES'][e.date.month - 1] += e.montant  # espèces saisies à la main
        for don in _dons_especes(self.request.user, self.annee, self.compte):
            tableau['DEPOT_ESPECES'][don.date.month - 1] += don.montant
        lignes = [{'libelle': labels[c], 'mois': tableau[c], 'total': sum(tableau[c], D('0'))}
                  for c in TYPES_CREDIT]
        totaux_mois = [sum((tableau[c][i] for c in TYPES_CREDIT), D('0')) for i in range(12)]
        context.update({'mois': MOIS, 'lignes': lignes, 'totaux_mois': totaux_mois,
                        'total_general': sum(totaux_mois, D('0'))})
        return context


class DepensesBanqueView(LoginRequiredMixin, AnneeMixin, TemplateView):
    """Feuille DEPENSES : une ligne par dépense, un montant par mode de paiement."""
    template_name = 'compta/depenses_banque.html'
    COLONNES = ['Virement', 'Prélèvement', 'Espèces', 'CB', 'Chèque']

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(self.contexte_annee())
        lignes, frais = [], defaultdict(D)
        for o in self.operations_annee.filter(montant__lt=0):
            montant, mode = -o.montant, MODE_DEPENSE.get(o.type_op, 'Prélèvement')
            if o.type_op in ('FRAIS', 'AGIOS'):  # regroupés par mois, comme dans l'Excel
                frais[(o.date_operation.replace(day=1), o.intitule, mode)] += montant
            else:
                lignes.append({'date': o.date_operation, 'intitule': o.intitule,
                               'mode': mode, 'montant': montant, 'operation': o})
        for (jour, intitule, mode), montant in frais.items():
            lignes.append({'date': jour, 'intitule': intitule, 'mode': mode,
                           'montant': montant, 'operation': None})
        aides = AideFinanciere.objects.filter(
            user=self.request.user, compte=self.compte, date__year=self.annee,
        )
        for aide in aides:
            lignes.append({
                'date': aide.date,
                'intitule': f'{aide.get_type_aide_display()} — {aide.beneficiaire}',
                'mode': 'Espèces', 'montant': aide.montant, 'operation': None,
            })
        achats_especes = AchatEspece.objects.filter(
            user=self.request.user, compte=self.compte, date__year=self.annee,
        )
        for achat in achats_especes:
            lignes.append({
                'date': achat.date,
                'intitule': f'{achat.fournisseur} — {achat.intitule}',
                'mode': 'Espèces', 'montant': achat.montant, 'operation': None,
            })
        for facture in _factures_especes_pour_compte(
                self.request.user, self.compte, self.annee):
            nature = facture.nature_affichee
            intitule = f'{facture.beneficiaire} — {nature}'
            if facture.reference:
                intitule += f' ({facture.reference})'
            lignes.append({
                'date': facture.date_facture, 'intitule': intitule,
                'mode': 'Espèces', 'montant': facture.montant_ttc, 'operation': None,
            })
        lignes.sort(key=lambda l: (l['date'], l['intitule']))
        totaux = [D('0')] * len(self.COLONNES)
        for l in lignes:
            l['colonnes'] = [l['montant'] if c == l['mode'] else None for c in self.COLONNES]
            i = self.COLONNES.index(l['mode'])
            totaux[i] += l['montant']
        context.update({'colonnes': self.COLONNES, 'lignes': lignes, 'totaux': totaux,
                        'total_general': sum(totaux, D('0'))})
        return context


PRODUITS = {
    'VIREMENT_RECU': 'Virements et prélèvements reçus',
    'CARTE_ENCAISSEMENT': 'Encaissements par carte bancaire',
    'REMISE_CHEQUES': 'Remises de chèques',
    'DEPOT_ESPECES': "Espèces encaissées hors relevé",
    'DIVERS_CREDIT': 'Autres produits',
    'COTISATION': 'Cotisations et adhésions',
    'DON': 'Dons reçus',
}


def est_cotisation(libelle):
    texte = (libelle or '').upper()
    if any(mot in texte for mot in (
            'COTISATION', 'ADHESION', 'ADHÉSION', 'ADHERENT', 'ADHÉRENT')):
        return True
    return any(mot in texte for mot in ('VIR SEPA MR', 'VIR SEPA MME', 'VIR SEPA MLLE'))


def _compte_charge(type_op, libelle):
    texte = (libelle or '').upper()
    if type_op in ('FRAIS', 'AGIOS'):
        return '627000', 'Services bancaires'
    if any(mot in texte for mot in ('AIDE DIRECTE', 'SECOURS', 'AIDE AUX')):
        return '657000', 'Aides financières'
    if any(mot in texte for mot in ('DON', 'ORGANISME', 'INTERET GENERAL', 'INTÉRÊT GÉNÉRAL')):
        return '623800', 'Dons courants'
    if any(mot in texte for mot in ('LOYER', 'LOCATION')):
        return '613200', 'Locations immobilières'
    if 'ASSURANCE' in texte:
        return '616000', 'Primes d’assurance'
    if any(mot in texte for mot in ('TELEPHONE', 'TÉLÉPHONE', 'INTERNET', 'POSTE')):
        return '626000', 'Frais postaux et télécommunications'
    if any(mot in texte for mot in ('ELECTRICITE', 'ÉLECTRICITÉ', 'GAZ', 'EAU')):
        return '606100', 'Fournitures non stockables'
    if any(mot in texte for mot in ('ENTRETIEN', 'REPARATION', 'RÉPARATION', 'MAINTENANCE')):
        return '615000', 'Entretien et réparations'
    if any(mot in texte for mot in ('RESTAURANT', 'REPAS', 'RESTAURATION')):
        return '625700', 'Réceptions'
    if any(mot in texte for mot in ('CARBURANT', 'DEPLACEMENT', 'DÉPLACEMENT', 'VOYAGE')):
        return '625100', 'Voyages et déplacements'
    if any(mot in texte for mot in ('IMPOT', 'IMPÔT', 'TAXE')):
        return '635000', 'Autres impôts et taxes'
    if any(mot in texte for mot in ('MATERIEL', 'MATÉRIEL', 'FOURNITURE', 'OUTILLAGE')):
        return '606300', 'Fournitures d’entretien et petit équipement'
    return '628000', 'Divers - gestion courante'


def construire_journal_comptable(ecritures):
    comptes_produits = {
        'REMISE_CHEQUES': ('754000', 'Ressources associatives'),
        'VIREMENT_RECU': ('754000', 'Ressources associatives'),
        'CARTE_ENCAISSEMENT': ('706000', 'Prestations de services'),
        'DIVERS_CREDIT': ('758000', 'Produits divers de gestion courante'),
        'DON': ('754000', 'Ressources associatives'),
    }
    lignes = []
    for numero, ecriture in enumerate(ecritures, start=1):
        source = ecriture['source']
        montant = ecriture['debit'] or ecriture['credit']
        journal = 'CA' if source == 'Caisse' else 'BQ'
        piece = f'{journal}-{ecriture["date"]:%Y%m%d}-{numero:05d}'
        libelle = ecriture['libelle'] or ecriture['categorie']
        if source == 'Caisse' and ecriture.get('type_op') in (
                'AIDE_DIRECTE', 'DON_ORGANISME'):
            compte, intitule = (
                ('657000', 'Aides financières')
                if ecriture['type_op'] == 'AIDE_DIRECTE'
                else ('623800', 'Dons courants')
            )
            lignes.extend((
                {'journal': journal, 'date': ecriture['date'], 'piece': piece,
                 'compte': compte, 'intitule_compte': intitule, 'libelle': libelle,
                 'debit': montant, 'credit': Decimal('0.00')},
                {'journal': journal, 'date': ecriture['date'], 'piece': piece,
                 'compte': '530000', 'intitule_compte': 'Caisse', 'libelle': libelle,
                 'debit': Decimal('0.00'), 'credit': montant},
            ))
        elif source == 'Caisse' and ecriture.get('type_op') == 'ACHAT_ESPECES':
            compte, intitule = _compte_charge(
                'AUTRE_DEBIT', ecriture.get('categorie') or libelle,
            )
            lignes.extend((
                {'journal': journal, 'date': ecriture['date'], 'piece': piece,
                 'compte': compte, 'intitule_compte': intitule, 'libelle': libelle,
                 'debit': montant, 'credit': Decimal('0.00')},
                {'journal': journal, 'date': ecriture['date'], 'piece': piece,
                 'compte': '530000', 'intitule_compte': 'Caisse', 'libelle': libelle,
                 'debit': Decimal('0.00'), 'credit': montant},
            ))
        elif source == 'Caisse':
            compte_produit, intitule_produit = (
                ('756000', 'Cotisations des adhérents')
                if ecriture.get('type_op') == 'COTISATION'
                else ('754000', 'Ressources associatives')
            )
            lignes.extend((
                {'journal': journal, 'date': ecriture['date'], 'piece': piece,
                 'compte': '530000', 'intitule_compte': 'Caisse', 'libelle': libelle,
                 'debit': montant, 'credit': Decimal('0.00')},
                {'journal': journal, 'date': ecriture['date'], 'piece': piece,
                 'compte': compte_produit, 'intitule_compte': intitule_produit,
                 'libelle': libelle, 'debit': Decimal('0.00'), 'credit': montant},
            ))
        elif ecriture.get('type_op') == 'RETRAIT_ESPECES':
            lignes.extend((
                {'journal': journal, 'date': ecriture['date'], 'piece': piece,
                 'compte': '530000', 'intitule_compte': 'Caisse', 'libelle': libelle,
                 'debit': montant, 'credit': Decimal('0.00')},
                {'journal': journal, 'date': ecriture['date'], 'piece': piece,
                 'compte': '512000', 'intitule_compte': 'Banque', 'libelle': libelle,
                 'debit': Decimal('0.00'), 'credit': montant},
            ))
        elif ecriture['debit']:
            compte, intitule = _compte_charge(ecriture.get('type_op'), libelle)
            lignes.extend((
                {'journal': journal, 'date': ecriture['date'], 'piece': piece,
                 'compte': compte, 'intitule_compte': intitule, 'libelle': libelle,
                 'debit': montant, 'credit': Decimal('0.00')},
                {'journal': journal, 'date': ecriture['date'], 'piece': piece,
                 'compte': '512000', 'intitule_compte': 'Banque', 'libelle': libelle,
                 'debit': Decimal('0.00'), 'credit': montant},
            ))
        else:
            type_op = ecriture.get('type_op')
            if type_op == 'DEPOT_ESPECES':
                compte, intitule = '530000', 'Caisse'
                compte_contrepartie, intitule_contrepartie = '512000', 'Banque'
            elif type_op == 'COTISATION' or (type_op != 'DON' and est_cotisation(libelle)):
                compte, intitule = '756000', 'Cotisations des adhérents'
                compte_contrepartie, intitule_contrepartie = '512000', 'Banque'
            else:
                compte, intitule = comptes_produits.get(
                    type_op, ('758000', 'Produits divers de gestion courante')
                )
                compte_contrepartie, intitule_contrepartie = '512000', 'Banque'
            lignes.extend((
                {'journal': journal, 'date': ecriture['date'], 'piece': piece,
                 'compte': compte_contrepartie, 'intitule_compte': intitule_contrepartie,
                 'libelle': libelle, 'debit': montant, 'credit': Decimal('0.00')},
                {'journal': journal, 'date': ecriture['date'], 'piece': piece,
                 'compte': compte, 'intitule_compte': intitule, 'libelle': libelle,
                 'debit': Decimal('0.00'), 'credit': montant},
            ))
    return lignes


class JournalComptableExportView(LoginRequiredMixin, AnneeMixin, View):
    """Construit le journal à partir des mêmes écritures que le bilan."""

    def get_journal(self):
        bilan = BilanBanqueView()
        bilan.setup(self.request)
        context = bilan.get_context_data()
        return context['annee'], construire_journal_comptable(context['ecritures'])


class JournalComptableCSVView(JournalComptableExportView):
    def get(self, request, *args, **kwargs):
        annee, lignes = self.get_journal()
        contenu = io.StringIO(newline='')
        writer = csv.writer(contenu, delimiter=';')
        writer.writerow(['Journal', 'Date', 'N° pièce', 'N° compte', 'Intitulé du compte',
                         'Libellé', 'Débit', 'Crédit'])
        for ligne in lignes:
            writer.writerow([
                ligne['journal'], ligne['date'].strftime('%d/%m/%Y'), ligne['piece'],
                ligne['compte'], ligne['intitule_compte'], ligne['libelle'],
                f"{ligne['debit']:.2f}", f"{ligne['credit']:.2f}",
            ])
        response = HttpResponse('\ufeff' + contenu.getvalue(),
                                content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = f'attachment; filename="journal-comptable-{annee}.csv"'
        return response


class JournalComptablePDFView(JournalComptableExportView):
    def get(self, request, *args, **kwargs):
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph
        from xml.sax.saxutils import escape

        annee, lignes = self.get_journal()
        fichier = io.BytesIO()
        document = SimpleDocTemplate(fichier, pagesize=landscape(A4),
                                     rightMargin=12 * mm, leftMargin=12 * mm,
                                     topMargin=12 * mm, bottomMargin=12 * mm)
        styles = getSampleStyleSheet()
        data = [['Journal', 'Date', 'N° pièce', 'N° compte', 'Intitulé du compte',
                 'Libellé', 'Débit', 'Crédit']]
        for ligne in lignes:
            data.append([
                ligne['journal'], ligne['date'].strftime('%d/%m/%Y'), ligne['piece'],
                ligne['compte'], Paragraph(escape(ligne['intitule_compte']), styles['BodyText']),
                Paragraph(escape(ligne['libelle']), styles['BodyText']),
                f"{ligne['debit']:.2f}", f"{ligne['credit']:.2f}",
            ])
        data.append([
            '', '', '', '', '', 'Totaux',
            f"{sum((ligne['debit'] for ligne in lignes), Decimal('0.00')):.2f}",
            f"{sum((ligne['credit'] for ligne in lignes), Decimal('0.00')):.2f}",
        ])
        tableau = Table(data, repeatRows=1, colWidths=[15*mm, 22*mm, 34*mm, 21*mm,
                                                       42*mm, 74*mm, 22*mm, 22*mm])
        tableau.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#245b78')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('GRID', (0, 0), (-1, -1), 0.3, colors.HexColor('#cbd5da')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('ALIGN', (6, 1), (-1, -1), 'RIGHT'),
            ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#ecf0f1')),
        ]))
        document.build([
            Paragraph(f'Journal comptable — exercice {annee}', styles['Title']),
            Paragraph('Comptes PCG proposés à titre indicatif, à valider par votre expert-comptable.',
                      styles['Normal']),
            tableau,
        ])
        response = HttpResponse(fichier.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="journal-comptable-{annee}.pdf"'
        return response


class BilanBanqueView(LoginRequiredMixin, AnneeMixin, TemplateView):
    """Bilan de l'association : actif / passif (ouverture et clôture) et compte de résultat."""
    template_name = 'compta/bilan_banque.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(self.contexte_annee())
        zero = D('0')

        par_intitule, par_type = defaultdict(D), defaultdict(D)
        types_operation = dict(TYPES)
        ecritures = []
        total_debits = total_credits = zero
        for o in self.operations_annee.select_related('don_lie'):
            don_lie = getattr(o, 'don_lie', None)
            cotisation_bancaire = o.montant > 0 and est_cotisation(
                f'{o.intitule} {o.libelle}'
            )
            ecriture = {
                'date': o.date_operation,
                'libelle': f'Don — {don_lie.donateur}' if don_lie else o.intitule or o.libelle,
                'detail': o.libelle if don_lie else o.detail,
                'categorie': (
                    PRODUITS['DON'] if don_lie
                    else PRODUITS['COTISATION'] if cotisation_bancaire
                    else types_operation.get(o.type_op, o.type_op)
                ),
                'source': 'Banque',
                'type_op': 'DON' if don_lie else 'COTISATION' if cotisation_bancaire else o.type_op,
                'debit': -o.montant if o.montant < 0 else zero,
                'credit': o.montant if o.montant > 0 else zero,
            }
            ecritures.append(ecriture)
            total_debits += ecriture['debit']
            total_credits += ecriture['credit']
            if o.montant < 0:
                par_intitule[o.intitule or 'Sans intitulé'] += -o.montant
            elif o.type_op != 'DEPOT_ESPECES':
                par_type['DON' if don_lie else 'COTISATION' if cotisation_bancaire else o.type_op] += o.montant
        aides = AideFinanciere.objects.filter(
            user=self.request.user, compte=self.compte, date__year=self.annee,
        )
        total_aides = aides.aggregate(t=Sum('montant'))['t'] or zero
        for aide in aides:
            libelle = aide.beneficiaire
            par_intitule[libelle] += aide.montant
            ecritures.append({
                'date': aide.date,
                'libelle': libelle,
                'detail': aide.note,
                'categorie': aide.get_type_aide_display(),
                'source': 'Caisse',
                'type_op': aide.type_aide,
                'debit': aide.montant,
                'credit': zero,
            })
            total_debits += aide.montant
        achats_especes = AchatEspece.objects.filter(
            user=self.request.user, compte=self.compte, date__year=self.annee,
        )
        total_achats_especes = achats_especes.aggregate(t=Sum('montant'))['t'] or zero
        for achat in achats_especes:
            libelle = f'{achat.fournisseur} — {achat.intitule}'
            par_intitule[achat.intitule] += achat.montant
            ecritures.append({
                'date': achat.date,
                'libelle': libelle,
                'detail': achat.note,
                'categorie': achat.intitule,
                'source': 'Caisse',
                'type_op': 'ACHAT_ESPECES',
                'debit': achat.montant,
                'credit': zero,
            })
            total_debits += achat.montant
        factures_especes = _factures_especes_pour_compte(
            self.request.user, self.compte, self.annee,
        )
        total_factures_especes = factures_especes.aggregate(
            t=Sum('montant_ttc'),
        )['t'] or zero
        for facture in factures_especes:
            nature = facture.nature_affichee
            libelle = f'{facture.beneficiaire} — {nature}'
            if facture.reference:
                libelle += f' ({facture.reference})'
            par_intitule[nature] += facture.montant_ttc
            ecritures.append({
                'date': facture.date_facture,
                'libelle': libelle,
                'detail': 'Facture payée en espèces',
                'categorie': nature,
                'source': 'Caisse',
                'type_op': 'ACHAT_ESPECES',
                'debit': facture.montant_ttc,
                'credit': zero,
            })
            total_debits += facture.montant_ttc
        cotisations = CotisationAdherent.objects.filter(
            user=self.request.user, compte=self.compte, date__year=self.annee,
        )
        total_cotisations = cotisations.aggregate(t=Sum('montant'))['t'] or zero
        for cotisation in cotisations:
            ecritures.append({
                'date': cotisation.date,
                'libelle': cotisation.adherent,
                'detail': cotisation.note,
                'categorie': PRODUITS['COTISATION'],
                'source': 'Caisse',
                'type_op': 'COTISATION',
                'debit': zero,
                'credit': cotisation.montant,
            })
            total_credits += cotisation.montant
        par_type['COTISATION'] += total_cotisations
        charges = sorted(({'intitule': k, 'total': v} for k, v in par_intitule.items()),
                         key=lambda c: c['intitule'].casefold())
        encaissements_caisse = EncaissementEspeces.objects.filter(
            user=self.request.user, compte=self.compte, date__year=self.annee,
        ).select_related('don_lie')
        especes_recues = encaissements_caisse.aggregate(t=Sum('montant'))['t'] or zero
        dons_especes = _dons_especes(self.request.user, self.annee, self.compte)
        total_dons_especes = dons_especes.aggregate(t=Sum('montant'))['t'] or zero
        transferts_vers_banque = self.operations_annee.filter(
            type_op='DEPOT_ESPECES', montant__gt=0,
        ).aggregate(t=Sum('montant'))['t'] or zero
        caisse = (
            especes_recues + total_dons_especes + total_cotisations - total_aides
            - total_achats_especes - total_factures_especes - transferts_vers_banque
        )
        for encaissement in encaissements_caisse:
            don_lie = getattr(encaissement, 'don_lie', None)
            ecritures.append({
                'date': encaissement.date,
                'libelle': f'Don — {don_lie.donateur}' if don_lie else encaissement.note or 'Encaissement en espèces',
                'detail': encaissement.note if don_lie else '',
                'categorie': PRODUITS['DON'] if don_lie else 'Encaissement en espèces',
                'source': 'Caisse',
                'type_op': 'DON' if don_lie else 'DEPOT_ESPECES',
                'debit': zero,
                'credit': encaissement.montant,
            })
            total_credits += encaissement.montant
            if don_lie:
                par_type['DON'] += encaissement.montant
                par_type['DEPOT_ESPECES'] -= encaissement.montant
        for don in dons_especes:
            ecritures.append({
                'date': don.date, 'libelle': f'Don — {don.donateur}',
                'detail': don.note, 'categorie': PRODUITS['DON'], 'source': 'Caisse',
                'type_op': 'DON', 'debit': zero, 'credit': don.montant,
            })
            total_credits += don.montant
        par_type['DON'] += total_dons_especes
        ecritures.sort(key=lambda e: e['date'])
        journal_comptable = construire_journal_comptable(ecritures)
        total_journal_debits = sum((ligne['debit'] for ligne in journal_comptable), zero)
        total_journal_credits = sum((ligne['credit'] for ligne in journal_comptable), zero)
        par_type['DEPOT_ESPECES'] += especes_recues  # espèces saisies à la main (hors relevé)
        produits = [{'libelle': PRODUITS[c], 'total': par_type[c]} for c in TYPES_CREDIT if par_type[c]]
        if par_type['COTISATION']:
            produits.append({
                'libelle': PRODUITS['COTISATION'], 'total': par_type['COTISATION'],
            })
        if par_type['DON']:
            produits.append({'libelle': PRODUITS['DON'], 'total': par_type['DON']})
        total_charges = sum((c['total'] for c in charges), zero)
        total_produits = sum(par_type.values(), zero)
        resultat = total_produits - total_charges

        def tranche(libelle, condition):
            postes = [x for x in charges if condition(x['total'])]
            return {'libelle': libelle, 'postes': postes, 'nombre': len(postes),
                    'total': sum((x['total'] for x in postes), zero)}

        # chaque poste (intitulé) est classé selon son propre total
        tranches = [
            tranche('Dépenses > 1000 €', lambda t: t > 1000),
            tranche('Dépenses entre 500 € et 1000 €', lambda t: 500 <= t <= 1000),
            tranche('Dépenses < 500 €', lambda t: t < 500),
        ]

        releves = ReleveBancaire.objects.filter(user=self.request.user, compte=self.compte,
                                                date_fin__year=self.annee)
        mois_couverts = set(releves.values_list('date_fin__month', flat=True))
        decembre_precedent_compte = ReleveBancaire.objects.filter(
            user=self.request.user, compte=self.compte,
            date_fin__year=self.annee - 1, date_fin__month=12,
        ).exists()
        if decembre_precedent_compte:
            mois_couverts.discard(12)
            mois_couverts.add(12)
        mois_manquants = [MOIS[mois - 1] for mois in range(1, 13) if mois not in mois_couverts]
        premier, dernier = releves.order_by('date_fin').first(), releves.order_by('-date_fin').first()
        ecart = total_actif = None
        date_debut = date(self.annee, 1, 1)
        date_fin_exercice = date(self.annee, 12, 31)
        if premier and dernier:
            total_actif = dernier.solde_final + caisse
            ecart = total_actif - (premier.solde_initial + resultat)
            etapes = etapes_bilan(
                premier.solde_initial,
                total_produits,
                total_charges,
                ecart or zero,
                total_actif,
                premier.date_solde_initial,
                dernier.date_fin,
            )
            svg_bilan = mark_safe(svg_waterfall(etapes))
        else:
            etapes = []
            svg_bilan = ''

        def bilan_mensuel(releve, reference=False):
            charges_par_intitule = defaultdict(D)
            produits_par_type = defaultdict(D)
            for operation in releve.operations.select_related('don_lie'):
                if operation.montant < 0:
                    charges_par_intitule[operation.intitule or 'Sans intitulé'] += -operation.montant
                elif operation.type_op == 'DEPOT_ESPECES':
                    continue
                else:
                    code_produit = (
                        'DON' if getattr(operation, 'don_lie', None)
                        else 'COTISATION'
                        if est_cotisation(f'{operation.intitule} {operation.libelle}')
                        else operation.type_op
                    )
                    produits_par_type[code_produit] += operation.montant
            for aide in AideFinanciere.objects.filter(
                    user=self.request.user, compte=self.compte,
                    date__year=releve.date_fin.year, date__month=releve.date_fin.month):
                charges_par_intitule[aide.beneficiaire] += aide.montant
            for achat in AchatEspece.objects.filter(
                    user=self.request.user, compte=self.compte,
                    date__year=releve.date_fin.year, date__month=releve.date_fin.month):
                charges_par_intitule[achat.intitule] += achat.montant
            for facture in _factures_especes_pour_compte(
                    self.request.user, self.compte, releve.date_fin.year).filter(
                        date_facture__month=releve.date_fin.month):
                charges_par_intitule[facture.nature_affichee] += (
                    facture.montant_ttc
                )
            encaissements_mois = EncaissementEspeces.objects.filter(
                user=self.request.user, compte=self.compte,
                date__year=releve.date_fin.year, date__month=releve.date_fin.month,
            )
            especes_mois = encaissements_mois.aggregate(t=Sum('montant'))['t'] or zero
            dons_lies_mois = encaissements_mois.filter(
                don_lie__isnull=False,
            ).aggregate(t=Sum('montant'))['t'] or zero
            dons_especes_mois = _dons_especes(
                self.request.user, releve.date_fin.year, self.compte,
            ).filter(date__month=releve.date_fin.month).aggregate(t=Sum('montant'))['t'] or zero
            produits_par_type['DEPOT_ESPECES'] += especes_mois - dons_lies_mois
            produits_par_type['DON'] += dons_lies_mois + dons_especes_mois
            cotisations_mois = CotisationAdherent.objects.filter(
                user=self.request.user, compte=self.compte,
                date__year=releve.date_fin.year, date__month=releve.date_fin.month,
            ).aggregate(t=Sum('montant'))['t'] or zero
            produits_par_type['COTISATION'] += cotisations_mois
            total_charges_mois = sum(charges_par_intitule.values(), zero)
            total_produits_mois = sum(produits_par_type.values(), zero)
            return {
                'releve': releve,
                'mois': MOIS[releve.date_fin.month - 1].capitalize(),
                'annee': releve.date_fin.year,
                'reference': reference,
                'charges': sorted(
                    ({'intitule': nom, 'total': montant}
                     for nom, montant in charges_par_intitule.items()),
                    key=lambda ligne: ligne['intitule'].casefold(),
                ),
                'produits': [
                    {'libelle': PRODUITS.get(code, code), 'total': montant}
                    for code, montant in produits_par_type.items() if montant
                ],
                'total_charges': total_charges_mois,
                'total_produits': total_produits_mois,
                'resultat': total_produits_mois - total_charges_mois,
            }

        bilans_mensuels = []
        if decembre_precedent_compte:
            releve_reference = ReleveBancaire.objects.filter(
                user=self.request.user, compte=self.compte,
                date_fin__year=self.annee - 1, date_fin__month=12,
            ).order_by('-date_fin').prefetch_related('operations').first()
            bilans_mensuels.append(bilan_mensuel(releve_reference, reference=True))
        bilans_mensuels.extend(
            bilan_mensuel(releve)
            for releve in releves.order_by('date_fin').prefetch_related('operations')
        )

        releves_tous = ReleveBancaire.objects.filter(
            user=self.request.user, date_fin__year=self.annee,
        )
        mois_tous = set(releves_tous.values_list('date_fin__month', flat=True))
        decembre_precedent_inclus = ReleveBancaire.objects.filter(
            user=self.request.user, date_fin__year=self.annee - 1, date_fin__month=12,
        ).exists()
        if decembre_precedent_inclus:
            mois_tous.discard(12)
            mois_tous.add(12)
        mois_manquants_tous = [MOIS[mois - 1] for mois in range(1, 13) if mois not in mois_tous]
        operations_tous = OperationBancaire.objects.filter(
            releve__in=releves_tous, date_operation__year=self.annee,
        )
        charges_par_intitule_tous, produits_par_type_tous = defaultdict(D), defaultdict(D)
        for operation in operations_tous.select_related('don_lie'):
            if operation.montant < 0:
                charges_par_intitule_tous[operation.intitule or 'Sans intitulé'] += -operation.montant
            elif operation.type_op == 'DEPOT_ESPECES':
                continue
            else:
                code_produit = (
                    'DON' if getattr(operation, 'don_lie', None)
                    else 'COTISATION' if est_cotisation(
                        f'{operation.intitule} {operation.libelle}'
                    )
                    else operation.type_op
                )
                produits_par_type_tous[code_produit] += operation.montant
        aides_tous = AideFinanciere.objects.filter(
            user=self.request.user, date__year=self.annee,
        )
        total_aides_tous = aides_tous.aggregate(t=Sum('montant'))['t'] or zero
        for aide in aides_tous:
            charges_par_intitule_tous[aide.beneficiaire] += aide.montant
        achats_tous = AchatEspece.objects.filter(
            user=self.request.user, date__year=self.annee,
        )
        total_achats_tous = achats_tous.aggregate(t=Sum('montant'))['t'] or zero
        for achat in achats_tous:
            charges_par_intitule_tous[achat.intitule] += achat.montant
        factures_especes_tous = _factures_especes_sans_rapprochement(
            self.request.user,
        ).filter(date_facture__year=self.annee)
        total_factures_especes_tous = factures_especes_tous.aggregate(
            t=Sum('montant_ttc'),
        )['t'] or zero
        for facture in factures_especes_tous:
            charges_par_intitule_tous[
                facture.nature_affichee
            ] += facture.montant_ttc
        charges_tous = -(
            operations_tous.filter(montant__lt=0).aggregate(t=Sum('montant'))['t'] or zero
        ) + total_aides_tous + total_achats_tous + total_factures_especes_tous
        produits_tous = (
            operations_tous.filter(montant__gt=0).exclude(
                type_op='DEPOT_ESPECES',
            ).aggregate(t=Sum('montant'))['t'] or zero
        )
        especes_tous = EncaissementEspeces.objects.filter(
            user=self.request.user, date__year=self.annee,
        )
        cotisations_tous = CotisationAdherent.objects.filter(
            user=self.request.user, date__year=self.annee,
        )
        total_cotisations_tous = cotisations_tous.aggregate(t=Sum('montant'))['t'] or zero
        produits_especes_tous = especes_tous.aggregate(t=Sum('montant'))['t'] or zero
        dons_lies_tous = especes_tous.filter(
            don_lie__isnull=False,
        ).aggregate(t=Sum('montant'))['t'] or zero
        dons_especes_tous = _dons_especes(
            self.request.user, self.annee,
        ).aggregate(t=Sum('montant'))['t'] or zero
        transferts_especes_tous = operations_tous.filter(
            type_op='DEPOT_ESPECES', montant__gt=0,
        ).aggregate(t=Sum('montant'))['t'] or zero
        total_especes_tous = (
            produits_especes_tous + dons_especes_tous + total_cotisations_tous - total_aides_tous
            - total_achats_tous - total_factures_especes_tous - transferts_especes_tous
        )
        produits_tous += produits_especes_tous + dons_especes_tous + total_cotisations_tous
        produits_par_type_tous['DEPOT_ESPECES'] += produits_especes_tous - dons_lies_tous
        produits_par_type_tous['DON'] += dons_lies_tous + dons_especes_tous
        produits_par_type_tous['COTISATION'] += total_cotisations_tous
        resultat_tous = produits_tous - charges_tous
        charges_lignes_tous = sorted(
            ({'intitule': nom, 'total': montant}
             for nom, montant in charges_par_intitule_tous.items()),
            key=lambda ligne: ligne['intitule'].casefold(),
        )
        produits_lignes_tous = [
            {'libelle': PRODUITS[code], 'total': produits_par_type_tous[code]}
            for code in (*TYPES_CREDIT, 'COTISATION', 'DON') if produits_par_type_tous[code]
        ]

        def tranche_tous(libelle, condition):
            postes = [ligne for ligne in charges_lignes_tous if condition(ligne['total'])]
            return {
                'libelle': libelle,
                'postes': postes,
                'nombre': len(postes),
                'total': sum((ligne['total'] for ligne in postes), zero),
            }

        tranches_tous = [
            tranche_tous('Dépenses > 1000 €', lambda montant: montant > 1000),
            tranche_tous('Dépenses entre 500 € et 1000 €', lambda montant: 500 <= montant <= 1000),
            tranche_tous('Dépenses < 500 €', lambda montant: montant < 500),
        ]
        ouverture_tous = cloture_banque_tous = zero
        controle_ouverture_tous = zero
        nombre_controles_ouverture = 0
        for compte_annuel in releves_tous.order_by().values_list('compte', flat=True).distinct():
            releves_compte = releves_tous.filter(compte=compte_annuel)
            premier_compte = releves_compte.order_by('date_fin').first()
            dernier_compte = releves_compte.order_by('-date_fin').first()
            releve_decembre = ReleveBancaire.objects.filter(
                user=self.request.user, compte=compte_annuel,
                date_fin__year=self.annee - 1, date_fin__month=12,
            ).order_by('-date_fin').first()
            if releve_decembre:
                ouverture_tous += releve_decembre.solde_final
                controle_ouverture_tous += premier_compte.solde_initial - releve_decembre.solde_final
                nombre_controles_ouverture += 1
            else:
                ouverture_tous += premier_compte.solde_initial
            cloture_banque_tous += dernier_compte.solde_final
        actif_tous = cloture_banque_tous + total_especes_tous
        ecart_tous = actif_tous - (ouverture_tous + resultat_tous)
        premier_tous = releves_tous.order_by('date_fin').first()
        dernier_tous = releves_tous.order_by('-date_fin').first()

        context.update({
            'dons_en_attente': Don.objects.filter(
                Q(situation__in=('A_QUALIFIER', 'BANQUE_ATTENTE'))
                | Q(situation='EXISTANT', operation__isnull=True, encaissement__isnull=True),
                user=self.request.user, date__year=self.annee,
            ).count(),
            'dons_especes_tous': dons_especes_tous,
            'charges': charges, 'total_charges': total_charges,
            'produits': produits, 'total_produits': total_produits,
            'resultat': resultat, 'excedent': resultat >= 0, 'resultat_abs': abs(resultat),
            # compte de résultat : charges + excédent = produits + déficit
            'total_total': max(total_charges, total_produits),
            'tranches': tranches, 'premier_releve': premier, 'dernier_releve': dernier,
            'nombre_mois_releves': len(mois_couverts), 'mois_manquants': mois_manquants,
            'decembre_precedent_compte': decembre_precedent_compte,
            'date_debut': date_debut, 'date_fin_exercice': date_fin_exercice,
            'ecart': ecart, 'caisse': caisse, 'total_actif': total_actif,
            'etapes': etapes, 'svg_bilan': svg_bilan,
            'bilans_mensuels': bilans_mensuels,
            'ecritures': ecritures, 'total_debits': total_debits, 'total_credits': total_credits,
            'journal_comptable': journal_comptable,
            'total_journal_debits': total_journal_debits,
            'total_journal_credits': total_journal_credits,
            'nombre_mois_tous': len(mois_tous), 'mois_manquants_tous': mois_manquants_tous,
            'decembre_precedent_inclus': decembre_precedent_inclus,
            'ouverture_tous': ouverture_tous, 'produits_tous': produits_tous,
            'charges_tous': charges_tous, 'resultat_tous': resultat_tous,
            'excedent_tous': resultat_tous >= 0, 'actif_tous': actif_tous, 'ecart_tous': ecart_tous,
            'controle_ouverture_tous': controle_ouverture_tous,
            'nombre_controles_ouverture': nombre_controles_ouverture,
            'annee_precedente': self.annee - 1,
            'date_debut_tous': date(self.annee, 1, 1),
            'premier_tous': premier_tous, 'dernier_tous': dernier_tous,
            'cloture_banque_tous': cloture_banque_tous,
            'total_especes_tous': total_especes_tous,
            'factures_especes_compte_indetermine': (
                _factures_especes_compte_indetermine(self.request.user, self.annee)
            ),
            'charges_lignes_tous': charges_lignes_tous,
            'produits_lignes_tous': produits_lignes_tous,
            'total_total_tous': max(charges_tous, produits_tous),
            'tranches_tous': tranches_tous,
        })
        return context


# ===============================================================
# ESPÈCES ENCAISSÉES HORS RELEVÉ (saisie manuelle)
# ===============================================================
class ValidationDefinitiveView(LoginRequiredMixin, View):
    template_name = 'compta/validation_definitive.html'
    success_url = None
    model = None

    def get_queryset(self):
        return self.model.objects.filter(user=self.request.user)

    def get(self, request, pk):
        objet = get_object_or_404(self.get_queryset(), pk=pk)
        if objet.validee:
            messages.info(request, "Cette entrée est déjà validée définitivement.")
            return redirect(self.success_url)
        return render(request, self.template_name, {
            'object': objet, 'cancel_url': self.success_url,
        })

    def post(self, request, pk):
        objet = get_object_or_404(self.get_queryset(), pk=pk)
        if objet.validee:
            messages.info(request, "Cette entrée est déjà validée définitivement.")
        else:
            updated = self.get_queryset().filter(pk=pk, validee=False).update(
                validee=True, validee_le=timezone.now(), validee_par=request.user,
            )
            if updated:
                messages.success(
                    request,
                    "Entrée validée définitivement : modification et suppression bloquées.",
                )
            else:
                messages.info(request, "Cette entrée a déjà été validée définitivement.")
        return redirect(self.success_url)


class EspecesMixin(LoginRequiredMixin):
    template_name = 'compta/especes_form.html'
    form_class = EspecesForm
    success_url = reverse_lazy('especes')

    def get_queryset(self):
        return EncaissementEspeces.objects.filter(user=self.request.user, validee=False)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['comptes'] = liste_comptes(self.request.user)
        kwargs['user'] = self.request.user
        return kwargs


class EspecesListView(LoginRequiredMixin, ListView):
    template_name = 'compta/especes_list.html'

    def get_queryset(self):
        queryset = EncaissementEspeces.objects.filter(user=self.request.user)
        self.annees, self.annee = _selection_annee(
            self.request, _annees_utilisateur(self.request.user),
        )
        return queryset.filter(date__year=self.annee)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['total'] = sum((e.montant for e in context['object_list']), D('0'))
        context['active_tab'] = 'encaissements'
        context.update({'annees': self.annees, 'annee': self.annee})
        return context


class AchatEspecesListView(LoginRequiredMixin, ListView):
    template_name = 'compta/especes_list.html'

    def get_queryset(self):
        queryset = AchatEspece.objects.filter(user=self.request.user).prefetch_related('factures')
        self.annees, self.annee = _selection_annee(
            self.request, _annees_utilisateur(self.request.user),
        )
        return queryset.filter(date__year=self.annee)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['total'] = sum((achat.montant for achat in context['object_list']), D('0'))
        factures_especes = list(
            _factures_especes_sans_rapprochement(self.request.user)
            .filter(date_facture__year=self.annee).order_by('-date_facture')
        )
        context['factures_especes'] = factures_especes
        context['total_factures_especes'] = sum(
            (facture.montant_ttc for facture in factures_especes), D('0'),
        )
        context['active_tab'] = 'achats'
        context.update({'annees': self.annees, 'annee': self.annee})
        return context


class EspecesCreateView(EspecesMixin, CreateView):
    def get_initial(self):
        initial = super().get_initial()
        if not self.object:
            initial['date'] = date.today()
            compte = self.request.GET.get('compte')
            if compte in liste_comptes(self.request.user):
                initial['compte'] = compte
        return initial

    def form_valid(self, form):
        form.instance.user = self.request.user
        return super().form_valid(form)


class EspecesUpdateView(EspecesMixin, UpdateView):
    pass


class EspecesDeleteView(LoginRequiredMixin, DeleteView):
    template_name = 'compta/especes_confirm_delete.html'
    success_url = reverse_lazy('especes')

    def get_queryset(self):
        return EncaissementEspeces.objects.filter(user=self.request.user, validee=False)


class ValiderEspecesView(ValidationDefinitiveView):
    model = EncaissementEspeces
    success_url = reverse_lazy('especes')


class AchatEspeceMixin(LoginRequiredMixin):
    model = AchatEspece
    form_class = AchatEspeceForm
    template_name = 'compta/achat_espece_form.html'
    success_url = reverse_lazy('achats_especes')

    def get_queryset(self):
        return AchatEspece.objects.filter(user=self.request.user, validee=False)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['comptes'] = liste_comptes(self.request.user)
        kwargs['user'] = self.request.user
        return kwargs


class AchatEspeceCreateView(AchatEspeceMixin, CreateView):
    def get_initial(self):
        initial = super().get_initial()
        initial['date'] = date.today()
        compte = self.request.GET.get('compte')
        if compte in liste_comptes(self.request.user):
            initial['compte'] = compte
        return initial

    def form_valid(self, form):
        form.instance.user = self.request.user
        return super().form_valid(form)


class AchatEspeceUpdateView(AchatEspeceMixin, UpdateView):
    pass


class AchatEspeceDeleteView(LoginRequiredMixin, DeleteView):
    model = AchatEspece
    template_name = 'compta/achat_espece_confirm_delete.html'
    success_url = reverse_lazy('achats_especes')

    def get_queryset(self):
        return AchatEspece.objects.filter(user=self.request.user, validee=False)


class ValiderAchatEspeceView(ValidationDefinitiveView):
    model = AchatEspece
    success_url = reverse_lazy('achats_especes')


class AidesFinancieresListView(LoginRequiredMixin, ListView):
    template_name = 'compta/aides_financieres_list.html'

    def get_queryset(self):
        queryset = AideFinanciere.objects.filter(user=self.request.user)
        self.annees, self.annee = _selection_annee(
            self.request, _annees_utilisateur(self.request.user),
        )
        return queryset.filter(date__year=self.annee)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['total'] = sum((aide.montant for aide in context['object_list']), D('0'))
        context.update({'annees': self.annees, 'annee': self.annee})
        return context


class AidesFinancieresMixin(LoginRequiredMixin):
    form_class = AideFinanciereForm
    template_name = 'compta/aide_financiere_form.html'
    success_url = reverse_lazy('aides_financieres')

    def get_queryset(self):
        return AideFinanciere.objects.filter(user=self.request.user, validee=False)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['comptes'] = liste_comptes(self.request.user)
        kwargs['user'] = self.request.user
        return kwargs


class AideFinanciereCreateView(AidesFinancieresMixin, CreateView):
    model = AideFinanciere

    def get_initial(self):
        initial = super().get_initial()
        initial['date'] = date.today()
        compte = self.request.GET.get('compte')
        if compte in liste_comptes(self.request.user):
            initial['compte'] = compte
        return initial

    def form_valid(self, form):
        form.instance.user = self.request.user
        return super().form_valid(form)


class AideFinanciereUpdateView(AidesFinancieresMixin, UpdateView):
    model = AideFinanciere


class AideFinanciereDeleteView(LoginRequiredMixin, DeleteView):
    model = AideFinanciere
    template_name = 'compta/aide_financiere_confirm_delete.html'
    success_url = reverse_lazy('aides_financieres')

    def get_queryset(self):
        return AideFinanciere.objects.filter(user=self.request.user, validee=False)


class ValiderAideFinanciereView(ValidationDefinitiveView):
    model = AideFinanciere
    success_url = reverse_lazy('aides_financieres')


class CotisationsListView(LoginRequiredMixin, ListView):
    template_name = 'compta/cotisations_list.html'

    def operations_cotisation(self):
        filtres_cotisation = Q()
        for texte in (
                'COTISATION', 'ADHESION', 'ADHÉSION', 'ADHERENT', 'ADHÉRENT',
                'VIR SEPA MR', 'VIR SEPA MME', 'VIR SEPA MLLE'):
            filtres_cotisation |= Q(libelle__icontains=texte) | Q(intitule__icontains=texte)
        return OperationBancaire.objects.filter(
            releve__user=self.request.user, montant__gt=0, don_lie__isnull=True,
        ).filter(filtres_cotisation)

    def get_queryset(self):
        queryset = CotisationAdherent.objects.filter(user=self.request.user)
        operations = self.operations_cotisation()
        self.annees, self.annee = _selection_annee(
            self.request, _annees_utilisateur(self.request.user),
        )
        self.operations_bancaires = operations.filter(
            date_operation__year=self.annee,
        ).select_related('releve').order_by('-date_operation', '-id')
        return queryset.filter(date__year=self.annee)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['total'] = sum((cotisation.montant for cotisation in context['object_list']), D('0'))
        operations_bancaires = self.operations_bancaires
        total_bancaire = sum(
            (operation.montant for operation in operations_bancaires), D('0'),
        )
        context.update({
            'operations_bancaires': operations_bancaires,
            'total_especes': context['total'],
            'total_bancaire': total_bancaire,
            'total_general': context['total'] + total_bancaire,
            'annees': self.annees,
            'annee': self.annee,
        })
        return context


class CotisationsMixin(LoginRequiredMixin):
    form_class = CotisationAdherentForm
    template_name = 'compta/cotisation_form.html'
    success_url = reverse_lazy('cotisations_adherents')

    def get_queryset(self):
        return CotisationAdherent.objects.filter(user=self.request.user)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['comptes'] = liste_comptes(self.request.user)
        kwargs['user'] = self.request.user
        return kwargs


class CotisationCreateView(CotisationsMixin, CreateView):
    model = CotisationAdherent

    def get_initial(self):
        initial = super().get_initial()
        if not self.object:
            initial['date'] = date.today()
            compte = self.request.GET.get('compte')
            if compte in liste_comptes(self.request.user):
                initial['compte'] = compte
        return initial

    def form_valid(self, form):
        form.instance.user = self.request.user
        return super().form_valid(form)


class CotisationUpdateView(CotisationsMixin, UpdateView):
    model = CotisationAdherent


class CotisationDeleteView(LoginRequiredMixin, DeleteView):
    model = CotisationAdherent
    template_name = 'compta/cotisation_confirm_delete.html'
    success_url = reverse_lazy('cotisations_adherents')

    def get_queryset(self):
        return CotisationAdherent.objects.filter(user=self.request.user)


@login_required
def telecharger_justificatif_aide(request, pk):
    aide = get_object_or_404(AideFinanciere, pk=pk, user=request.user)
    if not aide.justificatif:
        raise Http404("Aucun justificatif n’est associé à cette aide.")
    return FileResponse(aide.justificatif.open('rb'), as_attachment=True)


CIBLES = {
    'operation': (OperationBancaire, 'releve__user'),
    'achat_espece': (AchatEspece, 'user'),
    'encaissement': (EncaissementEspeces, 'user'),
}


def candidats(facture):
    """Opérations non justifiées dont le montant et la date correspondent à la pièce."""
    montant, user = facture.montant_ttc, facture.user
    debut = facture.date_facture - timedelta(days=15)
    fin = facture.date_facture + timedelta(days=60)
    depense = facture.type_piece != 'RECU_DON'
    signe = -1 if depense else 1
    liste = [('operation', o.pk, f"Banque {o.date_operation:%d/%m/%Y} — {o.libelle[:30]}")
             for o in OperationBancaire.objects.filter(
                 releve__user=user, factures__isnull=True, montant=signe * montant,
                 date_operation__range=(debut, fin))]
    if depense:
        liste += [('achat_espece', a.pk, f"Espèces {a.date:%d/%m/%Y} — {a.fournisseur}")
                  for a in AchatEspece.objects.filter(
                      user=user, factures__isnull=True, montant=montant, date__range=(debut, fin))]
    else:
        liste += [('encaissement', e.pk, f"Espèces {e.date:%d/%m/%Y} — {e.note or 'encaissement'}")
                  for e in EncaissementEspeces.objects.filter(
                      user=user, factures__isnull=True, montant=montant, date__range=(debut, fin))]
    return liste


class FactureListView(LoginRequiredMixin, TemplateView):
    template_name = 'compta/factures_list.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        annees, annee = _selection_annee(self.request, _annees_utilisateur(user))
        factures = (FactureAchat.objects.filter(user=user).order_by('-date_facture')
                    .filter(date_facture__year=annee)
                    .select_related('operation', 'achat_espece', 'encaissement'))
        context['lignes'] = [{'facture': f, 'candidats': [] if f.rapprochee else candidats(f)}
                             for f in factures]
        context['operations_sans_piece'] = (
            OperationBancaire.objects.filter(releve__user=user, factures__isnull=True)
            .exclude(type_op__in=('FRAIS', 'AGIOS', 'RETRAIT_ESPECES', 'DEPOT_ESPECES'))
            .filter(date_operation__year=annee)
            .select_related('releve').order_by('-date_operation'))
        context.update({'annees': annees, 'annee': annee})
        return context


@login_required
@require_POST
def rapprocher_facture(request, pk):
    facture = get_object_or_404(FactureAchat, pk=pk, user=request.user)
    cible = request.POST.get('cible')
    if cible not in CIBLES:
        raise Http404
    modele, champ_user = CIBLES[cible]
    objet = get_object_or_404(modele, pk=request.POST.get('id'), **{champ_user: request.user})
    for nom in CIBLES:
        setattr(facture, nom, None)
    setattr(facture, cible, objet)
    facture.save(update_fields=list(CIBLES))
    messages.success(request, "Pièce rapprochée.")
    return redirect('factures')


@login_required
@require_POST
def detacher_facture(request, pk):
    facture = get_object_or_404(FactureAchat, pk=pk, user=request.user)
    for nom in CIBLES:
        setattr(facture, nom, None)
    facture.save(update_fields=list(CIBLES))
    return redirect('factures')


@login_required
@require_POST
def rapprocher_auto(request):
    """Lie les pièces qui n'ont qu'un seul candidat possible."""
    nombre = 0
    for f in FactureAchat.objects.filter(user=request.user, operation=None,
                                         achat_espece=None, encaissement=None):
        propositions = candidats(f)
        if len(propositions) == 1:
            cible, identifiant, _ = propositions[0]
            setattr(f, cible + '_id', identifiant)
            f.save(update_fields=[cible])
            nombre += 1
    messages.success(request, f"{nombre} pièce(s) rapprochée(s) automatiquement.")
    return redirect('factures')


class FactureAchatDeleteView(LoginRequiredMixin, DeleteView):
    template_name = 'compta/facture_confirm_delete.html'
    success_url = reverse_lazy('factures')
    context_object_name = 'facture'

    def get_queryset(self):
        return FactureAchat.objects.filter(user=self.request.user)

    def form_valid(self, form):
        fichier = self.object.fichier
        response = super().form_valid(form)
        fichier.delete(save=False)  # supprime aussi le fichier sur le disque
        messages.success(self.request, "Facture supprimée.")
        return response
