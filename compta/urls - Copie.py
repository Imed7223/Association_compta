from django.urls import path

from . import views

urlpatterns = [
    path('', views.DashboardView.as_view(), name='dashboard'),
    path('inscription/', views.InscriptionView.as_view(), name='signup'),
    path('depense/ajouter/', views.DepenseCreateView.as_view(), name='ajouter_depense'),
    path('facture/ajouter/', views.FactureAchatCreateView.as_view(), name='ajouter_facture'),
    path('facture/<int:pk>/modifier/', views.FactureAchatUpdateView.as_view(), name='modifier_facture'),
    path('report/', views.ReportUpdateView.as_view(), name='modifier_report'),
    path('releves/', views.ReleveListView.as_view(), name='releves'),
    path('releves/importer/', views.ReleveImportView.as_view(), name='importer_releve'),
    path('releves/<int:pk>/', views.ReleveDetailView.as_view(), name='releve_detail'),
    path('releves/<int:pk>/supprimer/', views.ReleveDeleteView.as_view(), name='supprimer_releve'),
    path('operations/<int:pk>/modifier/', views.OperationUpdateView.as_view(), name='modifier_operation'),
    path('especes/', views.EspecesListView.as_view(), name='especes'),
    path('especes/ajouter/', views.EspecesCreateView.as_view(), name='ajouter_especes'),
    path('especes/<int:pk>/modifier/', views.EspecesUpdateView.as_view(), name='modifier_especes'),
    path('especes/<int:pk>/supprimer/', views.EspecesDeleteView.as_view(), name='supprimer_especes'),
    path('encaissements/', views.EncaissementsView.as_view(), name='encaissements'),
    path('depenses/', views.DepensesBanqueView.as_view(), name='depenses_banque'),
    path('bilan/', views.BilanBanqueView.as_view(), name='bilan_banque'),
    path('don/ajouter/', views.DonCreateView.as_view(), name='ajouter_don'),
    path('facture/<int:pk>/imprimer/', views.imprimer_facture, name='imprimer_facture'),
    path('facture/<int:pk>/fichier/', views.telecharger_facture, name='telecharger_facture'),
]
