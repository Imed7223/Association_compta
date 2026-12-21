from django.contrib import admin

from .models import (Depense, Don, EncaissementEspeces, FactureAchat, OperationBancaire,
                     RegleClassement, ReleveBancaire, ReportAnterieur)


@admin.register(FactureAchat)
class FactureAchatAdmin(admin.ModelAdmin):
    list_display = ('beneficiaire', 'paye_par', 'nature', 'reference', 'date_facture',
                    'montant_ttc', 'mode_paiement', 'payee', 'user')
    list_filter = ('payee', 'mode_paiement', 'nature', 'date_facture', 'user')
    search_fields = ('beneficiaire', 'paye_par', 'reference')
    ordering = ('-date_facture',)


@admin.register(Depense)
class DepenseAdmin(admin.ModelAdmin):
    list_display = ('titre', 'user', 'montant_ht', 'tva_taux', 'categorie', 'date')
    list_filter = ('categorie', 'date', 'user')
    search_fields = ('titre', 'user__username')
    ordering = ('-date',)


@admin.register(Don)
class DonAdmin(admin.ModelAdmin):
    list_display = ('donateur', 'montant', 'date', 'user')
    list_filter = ('date', 'user')
    search_fields = ('donateur',)
    ordering = ('-date',)


@admin.register(ReportAnterieur)
class ReportAnterieurAdmin(admin.ModelAdmin):
    list_display = ('user', 'montant', 'note')


class OperationInline(admin.TabularInline):
    model = OperationBancaire
    extra = 0


@admin.register(ReleveBancaire)
class ReleveBancaireAdmin(admin.ModelAdmin):
    list_display = ('numero', 'date_fin', 'solde_initial', 'solde_final', 'user')
    inlines = [OperationInline]


@admin.register(RegleClassement)
class RegleClassementAdmin(admin.ModelAdmin):
    list_display = ('motif', 'intitule', 'user')
    search_fields = ('motif', 'intitule')


@admin.register(EncaissementEspeces)
class EncaissementEspecesAdmin(admin.ModelAdmin):
    list_display = ('date', 'montant', 'compte', 'note', 'user')
    list_filter = ('compte', 'date')
