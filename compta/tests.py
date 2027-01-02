from decimal import Decimal
from datetime import date
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

import pymupdf
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from .forms import (AideFinanciereForm, AchatEspeceForm, DepenseForm, DonForm,
                    EspecesForm, FactureAchatForm, ReleveForm)
from .extraction import _norm, _ocr, extraire_texte, trouver_montant
from .models import (AideFinanciere, AchatEspece, CotisationAdherent, Depense, Don,
                     EncaissementEspeces, FactureAchat, OperationBancaire, ReleveBancaire)
from .releve import _configurer_tesseract, _ocr_mots, analyser_releve


class LocalEnvFallbackTests(SimpleTestCase):
    def test_environment_file_in_app_data_directory_is_loaded(self):
        from core import settings

        key = 'COMPTA_TEST_APP_DATA_ENV'
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ):
            os.environ.pop(key, None)
            (Path(directory) / '.env').write_text(f'{key}=loaded\n', encoding='utf-8')
            with patch.object(settings, 'APP_DATA_DIR', Path(directory)):
                settings._load_local_env()
            self.assertEqual(os.environ[key], 'loaded')


class FrenchDateFormatTests(SimpleTestCase):
    def test_cash_forms_display_and_accept_french_short_dates(self):
        forms = [
            EspecesForm(initial={'date': date(2026, 1, 2)}, comptes=["Caisse d'Epargne"]),
            AideFinanciereForm(initial={'date': date(2026, 1, 2)}, comptes=["Caisse d'Epargne"]),
        ]
        for form in forms:
            date_html = str(form['date'])
            self.assertIn('placeholder="jj/mm/aa"', date_html)
            self.assertIn('value="02/01/26"', date_html)

        especes = EspecesForm(data={
            'compte': "Caisse d'Epargne", 'date': '02/01/26',
            'montant': '20.00', 'note': 'Collecte',
        }, comptes=["Caisse d'Epargne"])
        aide = AideFinanciereForm(data={
            'compte': "Caisse d'Epargne", 'date': '02/01/26',
            'beneficiaire': 'Personne aidée', 'type_aide': 'AIDE_DIRECTE',
            'montant': '20.00', 'note': '',
        }, comptes=["Caisse d'Epargne"])
        self.assertTrue(especes.is_valid(), especes.errors)
        self.assertTrue(aide.is_valid(), aide.errors)
        self.assertEqual(especes.cleaned_data['date'], date(2026, 1, 2))
        self.assertEqual(aide.cleaned_data['date'], date(2026, 1, 2))


class InvoiceOcrTests(SimpleTestCase):
    def test_invoice_ocr_configures_tesseract_before_reading(self):
        from PIL import Image

        with (
            patch('compta.extraction._configurer_tesseract') as configure,
            patch('pytesseract.image_to_string', return_value='facture') as image_to_string,
        ):
            result = _ocr(Image.new('RGB', (1, 1)))

        self.assertEqual(result, 'facture')
        configure.assert_called_once()
        image_to_string.assert_called_once()

    def test_scans_pdf_when_ttc_label_has_no_readable_amount(self):
        document = pymupdf.open()
        page = document.new_page()
        page.insert_text((40, 50), 'Total TTC')
        page.insert_text((40, 70), 'TVA 8.16 Montant HT')
        page.insert_text((40, 90), '140.83 EUR')
        pdf = document.tobytes()
        document.close()
        fichier = SimpleUploadedFile('facture.pdf', pdf)

        with patch('compta.extraction._ocr', return_value='Total TTC 48.99 EUR'):
            texte = extraire_texte(fichier)

        lignes = [_norm(l) for l in texte.splitlines()]
        self.assertEqual(trouver_montant(lignes), Decimal('48.99'))

    def test_scanned_pdf_uses_ocr_to_read_ttc_amount(self):
        document = pymupdf.open()
        document.new_page()
        pdf = document.tobytes()
        document.close()
        fichier = SimpleUploadedFile('facture.pdf', pdf)

        with patch('compta.extraction._ocr', return_value='Total TTC 48.99 EUR'):
            texte = extraire_texte(fichier)

        lignes = [_norm(l) for l in texte.splitlines()]
        self.assertEqual(trouver_montant(lignes), Decimal('48.99'))

    def test_receipt_total_excludes_cash_change(self):
        lignes = [
            'total 60.00 eur',
            'especes -60.00 eur',
            'rendu 0.10 eur',
        ]

        self.assertEqual(trouver_montant(lignes), Decimal('59.90'))

    def test_does_not_guess_from_ht_when_ttc_label_has_no_amount(self):
        lignes = [
            'total ttc',
            'tva 8.16 montant ht',
            '140.83 eur',
            'total tva 40.83 eur',
        ]

        self.assertIsNone(trouver_montant(lignes))


class CaisseEpargneReleveTests(SimpleTestCase):
    def test_reads_plural_statement_title_and_first_account_balances(self):
        document = pymupdf.open()
        page = document.new_page(width=595, height=842)
        lignes = [
            (35, 40, "CAISSE D'EPARGNE"),
            (35, 80, 'Votre relevé de comptes mensuel N° 27 au 31/01/2026'),
            (35, 110, 'SOLDE CREDITEUR AU 31/12/2025'), (480, 110, '+ 100,00'),
            (35, 140, '15/01/2026'), (110, 140, '15/01/2026'),
            (175, 140, 'VIR RECU'), (480, 140, '+ 25,00'),
            (35, 260, 'TOTAL DES OPERATIONS EN CREDIT'), (480, 260, '+ 25,00'),
        ]
        for x, y, texte in lignes:
            page.insert_text((x, y), texte, fontsize=9)
        page = document.new_page(width=595, height=842)
        lignes = [
            (35, 50, 'SOLDE CREDITEUR AU 31/01/2026'), (480, 50, '+ 125,00'),
            (35, 80, 'SOLDE CREDITEUR AU 13/11/2025'), (480, 80, '+ 10,00'),
            (35, 110, '02/01/2026'), (110, 110, '02/01/2026'),
            (175, 110, 'OPERATION AUTRE COMPTE'), (480, 110, '- 78,00'),
            (35, 140, 'SOLDE DEBITEUR AU 31/01/2026'), (480, 140, '- 68,00'),
        ]
        for x, y, texte in lignes:
            page.insert_text((x, y), texte, fontsize=9)
        pdf = document.tobytes()
        document.close()

        releve = analyser_releve(pdf)

        self.assertEqual(releve['banque'], 'CAISSE_EPARGNE')
        self.assertEqual(releve['numero'], 27)
        self.assertEqual(releve['date_fin'], date(2026, 1, 31))
        self.assertEqual(releve['date_ouverture'], date(2025, 12, 31))
        self.assertEqual(releve['solde_initial'], Decimal('100.00'))
        self.assertEqual(releve['solde_final'], Decimal('125.00'))
        self.assertEqual([o['montant'] for o in releve['operations']], [Decimal('25.00')])
        self.assertEqual(releve['avertissements'], [])


class SocieteGeneraleReleveTests(SimpleTestCase):
    def test_reads_debit_credit_and_balances(self):
        document = pymupdf.open()
        page = document.new_page(width=595, height=842)
        lignes = [
            (30, 100, 'DATE'), (75, 100, 'VALEUR'), (430, 100, 'DEBIT'), (510, 100, 'CREDIT'),
            (20, 150, 'SOLDE PRECEDENT AU 31/01/2025'), (520, 150, '1 000,00'),
            (30, 200, '05/02'), (75, 200, '05/02'), (124, 200, 'CB FOURNITURE'), (452, 200, '25,00'),
            (30, 230, '10/02'), (75, 230, '10/02'), (124, 230, 'VIR RECU'), (520, 230, '100,00'),
            (20, 300, 'NOUVEAU SOLDE AU 28/02/2025'), (520, 300, '1 075,00'),
            (20, 400, 'SOCIETE GENERALE'),
        ]
        for x, y, texte in lignes:
            page.insert_text((x, y), texte, fontsize=9)
        pdf = document.tobytes()
        document.close()

        releve = analyser_releve(pdf)

        self.assertEqual(releve['banque'], 'SOCIETE_GENERALE')
        self.assertEqual(releve['numero'], 2)
        self.assertEqual(releve['solde_initial'], Decimal('1000.00'))
        self.assertEqual(releve['solde_final'], Decimal('1075.00'))
        self.assertEqual([o['montant'] for o in releve['operations']],
                         [Decimal('-25.00'), Decimal('100.00')])
        self.assertEqual(releve['avertissements'], [])


class LaBanquePostaleReleveTests(SimpleTestCase):
    def test_finds_tesseract_in_standard_windows_install_location(self):
        pytesseract = SimpleNamespace(pytesseract=SimpleNamespace(tesseract_cmd='tesseract'))
        with (
            patch('compta.ocr.os.name', 'nt'),
            patch('compta.ocr.shutil.which', return_value=None),
            patch('compta.ocr.os.environ', {'ProgramFiles': r'C:\Program Files'}),
            patch('compta.ocr.Path.is_file', return_value=True),
        ):
            _configurer_tesseract(pytesseract)

        self.assertEqual(
            pytesseract.pytesseract.tesseract_cmd,
            str(Path(r'C:\Program Files') / 'Tesseract-OCR' / 'tesseract.exe'),
        )

    def test_finds_tesseract_in_documents_folder(self):
        pytesseract = SimpleNamespace(pytesseract=SimpleNamespace(tesseract_cmd='tesseract'))
        with (
            patch('compta.ocr.os.name', 'nt'),
            patch('compta.ocr.shutil.which', return_value=None),
            patch('compta.ocr.os.environ', {'USERPROFILE': r'C:\Users\test'}),
            patch('compta.ocr.Path.is_file', return_value=True),
        ):
            _configurer_tesseract(pytesseract)

        self.assertEqual(
            pytesseract.pytesseract.tesseract_cmd,
            str(Path(r'C:\Users\test') / 'Documents' / 'Tesseract-OCR' / 'tesseract.exe'),
        )

    def test_missing_ocr_package_identifies_active_python_environment(self):
        error = ImportError("No module named 'pytesseract'", name='pytesseract')
        with patch('builtins.__import__', side_effect=error):
            with self.assertRaisesRegex(ValueError, 'pytesseract') as context:
                _ocr_mots(None)

        self.assertIn('requirements.txt', str(context.exception))
        self.assertIn('redémarrez le serveur', str(context.exception))

    def test_reads_operations_and_totals_from_separate_amount_columns(self):
        document = pymupdf.open()
        page = document.new_page(width=595, height=842)
        lignes = [
            (150, 35, 'LA BANQUE POSTALE'),
            (30, 60, 'CCP n° 123456'),
            (30, 100, 'Ancien solde au 30/09/2025 + 1 000,00'),
            (30, 200, '05/10'), (85, 200, 'CARTE FOURNITURE'),
            (400, 200, '25,00'), (85, 215, 'MAGASIN GRENOBLE'),
            (30, 250, '10/10'), (85, 250, 'VIR SEPA DONATEUR'),
            (505, 250, '100,00'),
            (200, 300, 'Total des opérations'),
            (400, 300, '25,00'), (505, 300, '100,00'),
            (30, 730, 'Nouveau solde au 31/10/2025 + 1 075,00'),
        ]
        for x, y, texte in lignes:
            page.insert_text((x, y), texte, fontsize=9)
        pdf = document.tobytes()
        document.close()

        releve = analyser_releve(pdf)

        self.assertEqual(releve['banque'], 'BANQUE_POSTALE')
        self.assertEqual(releve['numero'], 123456)
        self.assertEqual(releve['date_ouverture'].isoformat(), '2025-09-30')
        self.assertEqual(releve['date_fin'].isoformat(), '2025-10-31')
        self.assertEqual(releve['solde_initial'], Decimal('1000.00'))
        self.assertEqual(releve['solde_final'], Decimal('1075.00'))
        self.assertEqual([o['montant'] for o in releve['operations']],
                         [Decimal('-25.00'), Decimal('100.00')])
        self.assertEqual(releve['operations'][0]['detail'], 'MAGASIN GRENOBLE')
        self.assertEqual(releve['total_debit_releve'], Decimal('-25.00'))
        self.assertEqual(releve['total_credit_releve'], Decimal('100.00'))
        self.assertEqual(releve['avertissements'], [])


class DuplicateReviewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='duplicate-test')

    def test_invoice_accepts_and_displays_payment_method(self):
        form = FactureAchatForm(
            data={
                'type_piece': 'FACTURE', 'beneficiaire': 'Fournisseur', 'paye_par': '',
                'nature': 'AUTRE', 'nature_autre': 'Fournitures', 'reference': 'REF-1',
                'date_facture': '2026-01-15', 'montant_ttc': '20.00', 'payee': 'on',
                'mode_paiement': 'CARTE',
            },
            files={'fichier': SimpleUploadedFile('facture.pdf', b'pdf')},
            user=self.user,
        )

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['mode_paiement'], 'CARTE')

        facture = FactureAchat(mode_paiement=form.cleaned_data['mode_paiement'])
        self.assertEqual(facture.get_mode_paiement_display(), 'Carte bancaire')

    def test_duplicate_donation_requires_confirmation_but_can_be_overridden(self):
        Don.objects.create(
            user=self.user, donateur='Association amie', montant=Decimal('50.00'),
            date='2026-01-15', note='Collecte',
        )
        data = {
            'donateur': 'association amie', 'montant': '50.00',
            'date': '2026-01-15', 'note': 'Autre collecte',
        }

        form = DonForm(data=data, user=self.user)
        self.assertFalse(form.is_valid())
        self.assertIn('confirmer_doublon', form.errors)
        data['confirmer_doublon'] = 'on'
        form = DonForm(data=data, user=self.user)
        self.assertTrue(form.is_valid(), form.errors)

    def test_don_tab_lists_donations_for_selected_year(self):
        self.user.set_password('password')
        self.user.save()
        Don.objects.create(
            user=self.user, donateur='Association amie', montant=Decimal('50.00'),
            date='2026-01-15', note='Collecte',
        )
        Don.objects.create(
            user=self.user, donateur='Particulier', montant=Decimal('25.00'),
            date='2025-12-20', note='Don annuel',
        )
        self.client.login(username='duplicate-test', password='password')

        response = self.client.get(reverse('dons'), {'annee': 2026})

        self.assertContains(response, '>Dons</a>')
        self.assertContains(response, 'Association amie')
        self.assertNotContains(response, 'Particulier')
        self.assertContains(response, '50,00 €')


class DonActionsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='don-test')
        self.other_user = User.objects.create_user(username='autre')
        self.don = Don.objects.create(
            user=self.user, donateur='Amina', montant=Decimal('50.00'),
            date=date(2026, 1, 15), note='Collecte',
        )
        self.client.force_login(self.user)

    def test_list_and_detail_show_actions_and_donation(self):
        response = self.client.get(reverse('dons'), {'annee': 2026})
        for name in ('detail_don', 'modifier_don', 'supprimer_don'):
            self.assertContains(response, reverse(name, args=[self.don.pk]))
        detail = self.client.get(reverse('detail_don', args=[self.don.pk]))
        for value in ('Amina', '15/01/2026', '50,00', 'Collecte'):
            self.assertContains(detail, value)
        self.assertContains(detail, 'aria-current="page">Dons</a>')

    def test_update_donation_and_check_duplicates(self):
        url = reverse('modifier_don', args=[self.don.pk])
        self.assertContains(self.client.get(url), 'Modifier un don')
        data = {
            'donateur': 'Amina', 'montant': '70.00',
            'date': '2026-01-15', 'note': 'Modifié',
        }
        response = self.client.post(url, data)
        self.assertRedirects(response, reverse('dons') + '?annee=2026')
        self.don.refresh_from_db()
        self.assertEqual(self.don.montant, Decimal('70.00'))
        self.assertEqual(self.don.note, 'Modifié')
        Don.objects.create(
            user=self.user, donateur='Amina', montant=Decimal('90.00'),
            date=date(2026, 1, 15),
        )
        data['montant'] = '90.00'
        response = self.client.post(url, data)
        self.assertFormError(
            response.context['form'], 'confirmer_doublon',
            "Vérifiez l'enregistrement similaire, puis confirmez pour continuer.",
        )
        self.don.refresh_from_db()
        self.assertEqual(self.don.montant, Decimal('70.00'))

    def test_delete_requires_confirmation(self):
        url = reverse('supprimer_don', args=[self.don.pk])
        self.assertContains(self.client.get(url), 'Amina')
        self.assertTrue(Don.objects.filter(pk=self.don.pk).exists())
        response = self.client.post(url)
        self.assertRedirects(response, reverse('dons') + '?annee=2026')
        self.assertFalse(Don.objects.filter(pk=self.don.pk).exists())

    def test_other_users_cannot_view_modify_or_delete_donation(self):
        self.client.force_login(self.other_user)
        for name in ('detail_don', 'modifier_don', 'supprimer_don'):
            url = reverse(name, args=[self.don.pk])
            self.assertEqual(self.client.get(url).status_code, 404)
            if name != 'detail_don':
                self.assertEqual(self.client.post(url, {}).status_code, 404)
        self.assertTrue(Don.objects.filter(pk=self.don.pk).exists())
        self.client.logout()
        for name in ('detail_don', 'modifier_don', 'supprimer_don'):
            response = self.client.get(reverse(name, args=[self.don.pk]))
            self.assertEqual(response.status_code, 302)
            self.assertTrue(response.url.startswith(reverse('login')))


class DonsBilanTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='dons-bilan')
        self.other = User.objects.create_user(username='autre-dons-bilan')
        self.client.force_login(self.user)
        self.releve = ReleveBancaire.objects.create(
            user=self.user, numero=1, date_fin=date(2026, 10, 31),
            compte='Banque A', solde_initial=Decimal('100.00'),
            solde_final=Decimal('150.00'), fichier='releves/test.pdf',
        )
        self.operation = OperationBancaire.objects.create(
            releve=self.releve, date_operation=date(2026, 10, 10),
            date_valeur=date(2026, 10, 10), libelle='Virement reçu',
            montant=Decimal('50.00'), type_op='VIREMENT_RECU',
        )
        self.cash = EncaissementEspeces.objects.create(
            user=self.user, compte='Banque A', date=date(2026, 10, 11),
            montant=Decimal('20.00'), note='Collecte',
        )

    def test_existing_receipts_and_new_cash_are_counted_once(self):
        Don.objects.create(
            user=self.user, donateur='Banque', date=date(2026, 10, 10),
            montant=Decimal('50.00'), situation='EXISTANT', operation=self.operation,
        )
        Don.objects.create(
            user=self.user, donateur='Collecte', date=date(2026, 10, 11),
            montant=Decimal('20.00'), situation='EXISTANT', encaissement=self.cash,
        )
        Don.objects.create(
            user=self.user, donateur='Espèces', date=date(2026, 10, 12),
            montant=Decimal('30.00'), situation='ESPECES', compte='Banque A',
        )
        Don.objects.create(
            user=self.user, donateur='À qualifier', date=date(2026, 10, 13),
            montant=Decimal('40.00'),
        )
        response = self.client.get(reverse('bilan_banque'), {'annee': 2026, 'compte': 'Banque A'})
        self.assertEqual(response.context['total_produits'], Decimal('100.00'))
        self.assertEqual(response.context['produits_tous'], Decimal('100.00'))
        self.assertEqual(response.context['caisse'], Decimal('50.00'))
        self.assertEqual(response.context['total_especes_tous'], Decimal('50.00'))
        self.assertEqual(response.context['bilans_mensuels'][0]['total_produits'], Decimal('100.00'))
        self.assertEqual(response.context['total_credits'], Decimal('100.00'))
        self.assertEqual(response.context['total_journal_debits'], Decimal('100.00'))
        self.assertEqual(response.context['total_journal_credits'], Decimal('100.00'))
        self.assertContains(response, 'Don — Banque')
        self.assertContains(response, 'Don — Collecte')
        self.assertContains(response, 'Don — Espèces')
        self.assertEqual(response.context['dons_en_attente'], 1)
        dashboard = self.client.get(reverse('dashboard'), {'annee': 2026})
        self.assertEqual(dashboard.context['comptes_bancaires'][0]['encaissements'], Decimal('100.00'))
        encaissements = self.client.get(reverse('encaissements'), {'annee': 2026, 'compte': 'Banque A'})
        self.assertEqual(encaissements.context['total_general'], Decimal('100.00'))

    def test_pending_bank_donation_counts_only_after_linking(self):
        don = Don.objects.create(
            user=self.user, donateur='Bénévole', date=date(2026, 10, 10),
            montant=Decimal('50.00'), situation='BANQUE_ATTENTE', compte='Banque A',
        )
        url = reverse('bilan_banque')
        response = self.client.get(url, {'annee': 2026})
        self.assertEqual(response.context['total_produits'], Decimal('70.00'))
        self.assertEqual(response.context['dons_en_attente'], 1)
        response = self.client.post(reverse('modifier_don', args=[don.pk]), {
            'donateur': 'Bénévole', 'date': '2026-10-10', 'montant': '50.00',
            'note': '', 'situation': 'EXISTANT', 'compte': '',
            'operation': str(self.operation.pk),
        })
        self.assertEqual(response.status_code, 302)
        response = self.client.get(url, {'annee': 2026})
        self.assertEqual(response.context['total_produits'], Decimal('70.00'))
        self.assertEqual(response.context['dons_en_attente'], 0)
        self.assertContains(response, 'Don — Bénévole')

    def test_link_must_be_owned_unique_and_match_amount_and_year(self):
        data = {
            'donateur': 'Test', 'date': '2026-10-10', 'montant': '50.00',
            'note': '', 'situation': 'EXISTANT', 'compte': '',
            'operation': str(self.operation.pk),
        }
        url = reverse('ajouter_don')
        data['montant'] = '40.00'
        self.assertEqual(self.client.post(url, data).status_code, 200)
        data['montant'] = '50.00'
        data['date'] = '2025-10-10'
        self.assertEqual(self.client.post(url, data).status_code, 200)
        data['date'] = '2026-10-10'
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertEqual(self.client.post(url, data).status_code, 200)
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(url, data).status_code, 200)
        self.assertEqual(Don.objects.count(), 1)

    def test_duplicate_cash_receipt_requires_confirmation(self):
        data = {
            'donateur': 'Test', 'date': '2026-10-11', 'montant': '20.00',
            'note': '', 'situation': 'ESPECES', 'compte': 'Banque A',
        }
        response = self.client.post(reverse('ajouter_don'), data)
        self.assertFormError(
            response.context['form'], 'confirmer_recette_distincte',
            'Vérifiez la recette existante ou confirmez.',
        )
        self.assertFalse(Don.objects.exists())

    def test_receipt_edit_cannot_change_linked_amount_or_year(self):
        Don.objects.create(
            user=self.user, donateur='Test', date=date(2026, 10, 11),
            montant=Decimal('20.00'), situation='EXISTANT', encaissement=self.cash,
        )
        form = EspecesForm(
            data={'compte': 'Banque A', 'date': '2027-10-11',
                  'montant': '25.00', 'note': 'Collecte'},
            instance=self.cash, user=self.user, comptes=['Banque A'],
        )
        self.assertFalse(form.is_valid())
        self.assertIn('date', form.errors)
        self.assertIn('montant', form.errors)

    def test_deleted_receipt_leaves_donation_pending(self):
        Don.objects.create(
            user=self.user, donateur='Test', date=date(2026, 10, 11),
            montant=Decimal('20.00'), situation='EXISTANT', encaissement=self.cash,
        )
        self.cash.delete()
        response = self.client.get(reverse('bilan_banque'), {'annee': 2026})
        self.assertEqual(response.context['dons_en_attente'], 1)
        self.assertEqual(response.context['total_produits'], Decimal('50.00'))
        self.assertContains(self.client.get(reverse('dons'), {'annee': 2026}), 'recette supprimée')

    def test_cash_donation_remains_visible_without_a_statement(self):
        self.releve.delete()
        Don.objects.create(
            user=self.user, donateur='Test', date=date(2026, 10, 12),
            montant=Decimal('30.00'), situation='ESPECES', compte='Banque A',
        )
        response = self.client.get(reverse('bilan_banque'), {'annee': 2026})
        self.assertContains(response, 'Dons en espèces enregistrés')
        self.assertContains(response, '30,00')

    def test_cash_donations_are_scoped_to_account_in_detail_and_all_in_total(self):
        ReleveBancaire.objects.create(
            user=self.user, numero=1, date_fin=date(2026, 10, 31),
            compte='Banque B', solde_initial=Decimal('0.00'),
            solde_final=Decimal('0.00'), fichier='releves/autre.pdf',
        )
        for compte, montant in (('Banque A', '30.00'), ('Banque B', '40.00')):
            Don.objects.create(
                user=self.user, donateur=compte, date=date(2026, 10, 12),
                montant=Decimal(montant), situation='ESPECES', compte=compte,
            )
        response = self.client.get(reverse('bilan_banque'), {'annee': 2026, 'compte': 'Banque A'})
        self.assertEqual(response.context['total_produits'], Decimal('100.00'))
        self.assertEqual(response.context['produits_tous'], Decimal('140.00'))
        response = self.client.get(reverse('bilan_banque'), {'annee': 2026, 'compte': 'Banque B'})
        self.assertEqual(response.context['total_produits'], Decimal('40.00'))
        self.assertEqual(response.context['produits_tous'], Decimal('140.00'))

    def test_new_donation_must_have_a_positive_amount(self):
        response = self.client.post(reverse('ajouter_don'), {
            'donateur': 'Test', 'date': '2026-10-12', 'montant': '-30.00',
            'note': '', 'situation': 'ESPECES', 'compte': 'Banque A',
        })
        self.assertEqual(response.status_code, 200)
        self.assertIn('montant', response.context['form'].errors)
        self.assertFalse(Don.objects.exists())

    def test_duplicate_don_warns_when_entering_cash_receipt(self):
        Don.objects.create(
            user=self.user, donateur='Test', date=date(2026, 10, 12),
            montant=Decimal('30.00'), situation='ESPECES', compte='Banque A',
        )
        form = EspecesForm(
            data={'compte': 'Banque A', 'date': '2026-10-12',
                  'montant': '30.00', 'note': ''},
            user=self.user, comptes=['Banque A'],
        )
        self.assertFalse(form.is_valid())
        self.assertIn('confirmer_don_distinct', form.errors)

    def test_upload_and_private_download(self):
        with tempfile.TemporaryDirectory() as media, self.settings(MEDIA_ROOT=media):
            response = self.client.post(reverse('ajouter_don'), {
                'donateur': 'Test', 'date': '2026-10-12', 'montant': '30.00',
                'note': '', 'situation': 'ESPECES', 'compte': 'Banque A',
                'justificatif': SimpleUploadedFile('preuve.pdf', b'preuve', content_type='application/pdf'),
            })
            self.assertEqual(response.status_code, 302)
            don = Don.objects.get()
            url = reverse('justificatif_don', args=[don.pk])
            self.assertContains(self.client.get(reverse('dons'), {'annee': 2026}), url)
            fichier = self.client.get(url)
            self.assertEqual(b''.join(fichier.streaming_content), b'preuve')
            self.client.force_login(self.other)
            self.assertEqual(self.client.get(url).status_code, 404)
            self.client.logout()
            self.assertEqual(self.client.get(url).status_code, 302)


class BilanEcrituresTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='bilan-test', password='password')
        self.releve = ReleveBancaire.objects.create(
            user=self.user, numero=1, date_fin='2026-10-31', date_ouverture='2026-09-30',
            compte="Caisse d'Epargne", solde_initial=Decimal('100.00'),
            solde_final=Decimal('125.00'), fichier='releves/test.pdf',
        )

    def test_tab_lists_banked_and_cash_entries_for_selected_account(self):
        OperationBancaire.objects.create(
            releve=self.releve, date_operation='2026-10-10', date_valeur='2026-10-10',
            libelle='PAIEMENT FOURNITURES', detail='Papeterie', montant=Decimal('-15.00'),
            type_op='CARTE', intitule='Fournitures',
        )
        OperationBancaire.objects.create(
            releve=self.releve, date_operation='2026-10-12', date_valeur='2026-10-12',
            libelle='VIREMENT RECU', detail='', montant=Decimal('40.00'),
            type_op='VIREMENT_RECU', intitule='',
        )
        EncaissementEspeces.objects.create(
            user=self.user, compte="Caisse d'Epargne", date='2026-10-13',
            montant=Decimal('5.00'), note='Collecte',
        )
        second_releve = ReleveBancaire.objects.create(
            user=self.user, numero=1, date_fin='2026-10-31', date_ouverture='2026-09-30',
            compte='Deuxième compte', solde_initial=Decimal('200.00'),
            solde_final=Decimal('290.00'), fichier='releves/autre-compte.pdf',
        )
        OperationBancaire.objects.create(
            releve=second_releve, date_operation='2026-10-15', date_valeur='2026-10-15',
            libelle='VIREMENT RECU', detail='', montant=Decimal('100.00'),
            type_op='VIREMENT_RECU', intitule='Dons',
        )
        OperationBancaire.objects.create(
            releve=second_releve, date_operation='2026-10-20', date_valeur='2026-10-20',
            libelle='PAIEMENT FOURNITURES', detail='', montant=Decimal('-10.00'),
            type_op='CARTE', intitule='Fournitures',
        )
        ReleveBancaire.objects.create(
            user=self.user, numero=12, date_fin='2025-12-31', date_ouverture='2025-11-30',
            compte="Caisse d'Epargne", solde_initial=Decimal('90.00'),
            solde_final=Decimal('100.00'), fichier='releves/decembre2025.pdf',
        )
        self.client.login(username='bilan-test', password='password')

        response = self.client.get(reverse('bilan_banque'), {'annee': 2026})

        self.assertEqual(response.status_code, 200)
        bilan_annuel = response.content.decode().split(
            '<section class="bilan-tabpanel" id="bilan-panel"', 1,
        )[1].split('</section>', 1)[0]
        self.assertNotIn('BILAN FINANCIER — EXERCICE', bilan_annuel)
        self.assertNotIn('Répartition par poste', bilan_annuel)
        self.assertIn('Détail des relevés mensuels', bilan_annuel)
        self.assertContains(response, 'Bilan général')
        bilan_general = response.content.decode().split(
            '<section class="bilan-tabpanel" id="bilan-general-panel"', 1,
        )[1]
        self.assertLess(
            bilan_general.index('Association Musulmane Dauphinoise — Mosquée Ibn Badis'),
            bilan_general.index('BILAN FINANCIER — EXERCICE'),
        )
        self.assertContains(
            response, 'id="bilan-tab" type="button" role="tab" aria-selected="true"',
        )
        self.assertContains(
            response, 'id="bilan-general-tab" type="button" role="tab" aria-selected="false"',
        )
        self.assertContains(response, 'id="bilan-general-panel" role="tabpanel"')
        self.assertContains(response, 'IV. BILAN FINAL CONSOLIDÉ')
        self.assertNotContains(response, 'id="bilan-final-tab"')
        self.assertNotContains(response, 'BILAN FINAL — EXERCICE')
        self.assertContains(response, 'Écritures comptables')
        self.assertContains(response, 'Fournitures')
        self.assertContains(response, 'VIREMENT RECU')
        self.assertContains(response, 'Collecte')
        self.assertContains(response, '2/12 mois regroupés')
        self.assertEqual(response.context['total_debits'], Decimal('15.00'))
        self.assertEqual(response.context['total_credits'], Decimal('45.00'))
        self.assertContains(response, 'N° compte')
        self.assertContains(response, '606300')
        self.assertEqual(response.context['total_journal_debits'], Decimal('60.00'))
        self.assertEqual(response.context['total_journal_credits'], Decimal('60.00'))
        self.assertEqual(response.context['resultat'], Decimal('30.00'))
        self.assertEqual(response.context['date_debut'], date(2026, 1, 1))
        self.assertEqual(response.context['date_fin_exercice'], date(2026, 12, 31))
        self.assertContains(response, 'du 01/01/2026 au 31/12/2026')
        self.assertEqual(response.context['date_debut_tous'], date(2026, 1, 1))
        self.assertContains(response, 'Tous les comptes — du 01/01/2026 au 31/12/2026')
        self.assertContains(response, 'Détail des relevés mensuels')
        self.assertEqual(len(response.context['bilans_mensuels']), 2)
        self.assertEqual(response.context['bilans_mensuels'][-1]['total_charges'], Decimal('15.00'))
        self.assertEqual(response.context['bilans_mensuels'][-1]['total_produits'], Decimal('45.00'))
        self.assertEqual(response.context['ouverture_tous'], Decimal('300.00'))
        self.assertEqual(response.context['produits_tous'], Decimal('145.00'))
        self.assertEqual(response.context['charges_tous'], Decimal('25.00'))
        self.assertEqual(response.context['resultat_tous'], Decimal('120.00'))
        self.assertEqual(response.context['actif_tous'], Decimal('420.00'))
        self.assertEqual(response.context['controle_ouverture_tous'], Decimal('0.00'))
        self.assertNotContains(response, 'Contrôle clôture décembre 2025 / ouverture 2026')

    def test_expenses_table_includes_cash_spending_without_duplicate_invoices(self):
        achat = AchatEspece.objects.create(
            user=self.user, compte="Caisse d'Epargne", date='2026-10-13',
            fournisseur='Papeterie', intitule='Matériel', montant=Decimal('20.00'),
        )
        FactureAchat.objects.create(
            user=self.user, type_piece='FACTURE', beneficiaire='Papeterie',
            nature='MATERIEL', date_facture='2026-10-13', montant_ttc=Decimal('20.00'),
            mode_paiement='ESPECES', payee=True, fichier='factures/papeterie.pdf',
            achat_espece=achat,
        )
        FactureAchat.objects.create(
            user=self.user, type_piece='FACTURE', beneficiaire='Leroy Merlin',
            nature='MATERIEL', reference='REF-11', date_facture='2026-10-15',
            montant_ttc=Decimal('48.99'), mode_paiement='ESPECES', payee=True,
            fichier='factures/leroy-merlin.pdf',
        )
        AideFinanciere.objects.create(
            user=self.user, compte="Caisse d'Epargne", date='2026-10-16',
            beneficiaire='Bénéficiaire test', type_aide='AIDE_DIRECTE',
            montant=Decimal('15.00'),
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse('depenses_banque'), {'annee': 2026})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['totaux'][2], Decimal('83.99'))
        self.assertEqual(response.context['total_general'], Decimal('83.99'))
        self.assertEqual(len(response.context['lignes']), 3)
        self.assertContains(response, 'Papeterie — Matériel')
        self.assertContains(response, 'Leroy Merlin — Matériel / outillage (REF-11)')
        self.assertContains(response, 'Bénéficiaire test')
        self.assertNotContains(response, 'Les frais bancaires et agios sont regroupés par mois')

    def test_journal_exports_csv_and_pdf_for_selected_year(self):
        OperationBancaire.objects.create(
            releve=self.releve, date_operation='2026-10-10', date_valeur='2026-10-10',
            libelle='PAIEMENT FOURNITURES', detail='', montant=Decimal('-15.00'),
            type_op='CARTE', intitule='Fournitures',
        )
        self.client.login(username='bilan-test', password='password')

        csv_response = self.client.get(reverse('journal_comptable_csv'), {'annee': 2026})
        self.assertEqual(csv_response.status_code, 200)
        self.assertIn('text/csv', csv_response['Content-Type'])
        contenu_csv = csv_response.content.decode('utf-8-sig')
        self.assertIn('N° compte', contenu_csv)
        self.assertIn('606300', contenu_csv)
        self.assertIn('512000', contenu_csv)
        self.assertIn('15.00', contenu_csv)

        pdf_response = self.client.get(reverse('journal_comptable_pdf'), {'annee': 2026})
        self.assertEqual(pdf_response.status_code, 200)
        self.assertEqual(pdf_response['Content-Type'], 'application/pdf')
        self.assertTrue(pdf_response.content.startswith(b'%PDF'))

    def test_cash_aid_and_organization_donation_are_journalled_and_reduce_cash(self):
        EncaissementEspeces.objects.create(
            user=self.user, compte="Caisse d'Epargne", date='2026-10-01',
            montant=Decimal('2000.00'), note='Collecte',
        )
        aid = AideFinanciere.objects.create(
            user=self.user, compte="Caisse d'Epargne", date='2026-10-10',
            beneficiaire='Personne aidée', type_aide='AIDE_DIRECTE',
            montant=Decimal('1400.00'), note='Secours',
        )
        donation = AideFinanciere.objects.create(
            user=self.user, compte="Caisse d'Epargne", date='2026-10-11',
            beneficiaire='Organisme', type_aide='DON_ORGANISME',
            montant=Decimal('100.00'), note='Don',
        )
        OperationBancaire.objects.create(
            releve=self.releve, date_operation='2026-10-12', date_valeur='2026-10-12',
            libelle='VIREMENT DON ORGANISME', detail='', montant=Decimal('-25.00'),
            type_op='VIREMENT', intitule='Don organisme d’intérêt général',
        )
        self.client.login(username='bilan-test', password='password')

        response = self.client.get(reverse('bilan_banque'), {'annee': 2026})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '657000')
        self.assertContains(response, '623800')
        self.assertEqual(response.context['caisse'], Decimal('500.00'))
        self.assertEqual(response.context['total_charges'], Decimal('1525.00'))
        self.assertEqual(response.context['total_journal_debits'], Decimal('3525.00'))
        self.assertEqual(response.context['total_journal_credits'], Decimal('3525.00'))
        self.assertEqual(response.context['resultat'], Decimal('475.00'))
        self.assertEqual(response.context['bilans_mensuels'][-1]['total_charges'], Decimal('1525.00'))
        self.assertEqual(aid.type_aide, 'AIDE_DIRECTE')
        self.assertEqual(donation.type_aide, 'DON_ORGANISME')

    def test_aid_form_saves_a_direct_cash_aid_for_the_logged_in_user(self):
        self.client.login(username='bilan-test', password='password')

        response = self.client.post(reverse('ajouter_aide_financiere'), {
            'compte': "Caisse d'Epargne",
            'date': '2026-10-15',
            'beneficiaire': 'Personne aidée',
            'type_aide': 'AIDE_DIRECTE',
            'montant': '1400.00',
            'note': 'Aide exceptionnelle',
        })

        self.assertEqual(response.status_code, 302)
        aide = AideFinanciere.objects.get()
        self.assertEqual(aide.user, self.user)
        self.assertEqual(aide.montant, Decimal('1400.00'))

    def test_member_dues_are_distinct_cash_and_bank_income_in_the_bilan(self):
        self.client.login(username='bilan-test', password='password')
        create_response = self.client.post(reverse('ajouter_cotisation'), {
            'compte': "Caisse d'Epargne",
            'date': '2026-10-10',
            'adherent': 'Adhérent test',
            'montant': '50.00',
            'note': 'Cotisation annuelle',
        })
        self.assertEqual(create_response.status_code, 302)
        CotisationAdherent.objects.get(adherent='Adhérent test')
        OperationBancaire.objects.create(
            releve=self.releve, date_operation='2026-10-11', date_valeur='2026-10-11',
            libelle='VIREMENT RECU', detail='', montant=Decimal('100.00'),
            type_op='VIREMENT_RECU', intitule='Cotisation adhérent',
        )

        response = self.client.get(reverse('bilan_banque'), {'annee': 2026})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Cotisations et adhésions')
        self.assertContains(response, '756000')
        self.assertEqual(response.context['caisse'], Decimal('50.00'))
        self.assertEqual(response.context['total_produits'], Decimal('150.00'))
        self.assertEqual(response.context['produits_tous'], Decimal('150.00'))
        self.assertEqual(response.context['total_journal_debits'], Decimal('150.00'))
        self.assertEqual(response.context['total_journal_credits'], Decimal('150.00'))

    def test_named_sepa_transfers_appear_as_dues_but_association_card_receipts_do_not(self):
        matching = OperationBancaire.objects.create(
            releve=self.releve, date_operation='2026-11-07', date_valeur='2026-11-07',
            libelle='VIR SEPA MR ADDAD TAYEB', detail='',
            montant=Decimal('80.00'), type_op='VIREMENT_RECU',
            intitule='Virement reçu',
        )
        CotisationAdherent.objects.create(
            user=self.user, compte="Caisse d'Epargne", date='2026-11-06',
            adherent='Adhérent espèces', montant=Decimal('20.00'),
        )
        OperationBancaire.objects.create(
            releve=self.releve, date_operation='2026-11-08', date_valeur='2026-11-08',
            libelle='CB ASSOC MUSULMANE 271126', detail='',
            montant=Decimal('30.00'), type_op='CARTE_ENCAISSEMENT',
            intitule='Encaissement cartes',
        )
        self.client.login(username='bilan-test', password='password')

        response = self.client.get(reverse('cotisations_adherents'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'VIR SEPA MR ADDAD TAYEB')
        self.assertNotContains(response, 'CB ASSOC MUSULMANE 271126')
        self.assertEqual(list(response.context['operations_bancaires']), [matching])
        self.assertEqual(response.context['total_especes'], Decimal('20.00'))
        self.assertEqual(response.context['total_bancaire'], Decimal('80.00'))
        self.assertEqual(response.context['total_general'], Decimal('100.00'))
        self.assertContains(response, '100,00 €')

        bilan_response = self.client.get(reverse('bilan_banque'), {'annee': 2026})
        self.assertContains(bilan_response, '756000')
        self.assertTrue(any(
            ligne['compte'] == '756000' and ligne['credit'] == Decimal('80.00')
            for ligne in bilan_response.context['journal_comptable']
        ))
        self.assertTrue(any(
            ligne['compte'] == '706000' and ligne['credit'] == Decimal('30.00')
            for ligne in bilan_response.context['journal_comptable']
        ))

    def test_dashboard_shows_aid_costs_in_expense_chart_and_dues_as_income(self):
        CotisationAdherent.objects.create(
            user=self.user, compte="Caisse d'Epargne", date='2026-10-10',
            adherent='Adhérent espèces', montant=Decimal('50.00'),
        )
        OperationBancaire.objects.create(
            releve=self.releve, date_operation='2026-10-11', date_valeur='2026-10-11',
            libelle='VIR SEPA MR TEST', detail='', montant=Decimal('80.00'),
            type_op='VIREMENT_RECU',
        )
        AideFinanciere.objects.create(
            user=self.user, compte="Caisse d'Epargne", date='2026-10-12',
            beneficiaire='Personne aidée', type_aide='AIDE_DIRECTE',
            montant=Decimal('30.00'),
        )
        self.client.login(username='bilan-test', password='password')

        response = self.client.get(reverse('dashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Imprimer l’évolution du solde')
        self.assertNotContains(response, 'class="btn btn-blue btn-small">Relevés</a>')
        self.assertNotContains(response, 'class="btn btn-green btn-small">Encaissements</a>')
        self.assertNotContains(response, 'class="btn btn-dark btn-small">Dépenses</a>')
        self.assertNotContains(response, 'style="background: #8e44ad;">Bilan</a>')
        compte = response.context['comptes_bancaires'][0]
        self.assertEqual(compte['cotisations'], Decimal('130.00'))
        self.assertEqual(compte['depenses'], Decimal('30.00'))
        self.assertIn('Aides versées', compte['svg_repartition'])
        self.assertContains(response, 'dont adhésions : 130,00 €')

    def test_cash_purchases_and_bank_deposits_are_balanced_as_transfers(self):
        self.releve.solde_final = Decimal('120.00')
        self.releve.save(update_fields=['solde_final'])
        OperationBancaire.objects.create(
            releve=self.releve, date_operation='2026-10-15', date_valeur='2026-10-15',
            libelle='VERSEMENT ESPECES', detail='', montant=Decimal('20.00'),
            type_op='DEPOT_ESPECES', intitule='Dépôt espèces',
        )
        EncaissementEspeces.objects.create(
            user=self.user, compte="Caisse d'Epargne", date='2026-10-10',
            montant=Decimal('50.00'), note='Collecte',
        )
        CotisationAdherent.objects.create(
            user=self.user, compte="Caisse d'Epargne", date='2026-10-11',
            adherent='Membre', montant=Decimal('10.00'),
        )
        AideFinanciere.objects.create(
            user=self.user, compte="Caisse d'Epargne", date='2026-10-12',
            beneficiaire='Personne aidée', type_aide='AIDE_DIRECTE',
            montant=Decimal('5.00'),
        )
        achat = AchatEspece.objects.create(
            user=self.user, compte="Caisse d'Epargne", date='2026-10-13',
            fournisseur='Papeterie', intitule='Matériel', montant=Decimal('20.00'),
        )
        self.client.login(username='bilan-test', password='password')

        dashboard = self.client.get(reverse('dashboard'))
        compte = dashboard.context['comptes_bancaires'][0]
        self.assertEqual(compte['encaissements'], Decimal('60.00'))
        self.assertEqual(compte['depenses'], Decimal('25.00'))
        self.assertEqual(compte['especes'], Decimal('15.00'))
        self.assertEqual(compte['encaissements_especes'], Decimal('60.00'))
        self.assertEqual(compte['depenses_caisse'], Decimal('25.00'))
        self.assertEqual(compte['variation_caisse'], Decimal('15.00'))
        self.assertContains(dashboard, 'dont recettes en espèces : 60,00 €')
        self.assertContains(dashboard, 'dont dépenses de caisse : 25,00 €')
        self.assertEqual(compte['resultat'], Decimal('35.00'))
        self.assertEqual(compte['dernier'].solde_final + compte['especes'], Decimal('135.00'))

        bilan = self.client.get(reverse('bilan_banque'), {'annee': 2026})
        self.assertEqual(bilan.context['total_produits'], Decimal('60.00'))
        self.assertEqual(bilan.context['total_charges'], Decimal('25.00'))
        self.assertEqual(bilan.context['caisse'], Decimal('15.00'))
        self.assertEqual(bilan.context['total_actif'], Decimal('135.00'))
        self.assertEqual(bilan.context['ecart'], Decimal('0.00'))
        self.assertTrue(any(
            ligne['compte'] == '606300' and ligne['debit'] == Decimal('20.00')
            for ligne in bilan.context['journal_comptable']
        ))
        self.assertTrue(any(
            ligne['compte'] == '530000' and ligne['credit'] == Decimal('20.00')
            and ligne['libelle'] == 'Dépôt espèces'
            for ligne in bilan.context['journal_comptable']
        ))

        encaissements = self.client.get(reverse('encaissements'), {'annee': 2026})
        self.assertEqual(encaissements.context['total_general'], Decimal('50.00'))
        self.assertEqual(
            next(ligne['total'] for ligne in encaissements.context['lignes']
                 if ligne['libelle'] == 'Espèces encaissées hors relevé'),
            Decimal('50.00'),
        )
        self.assertEqual(achat.montant, Decimal('20.00'))

    def test_unlinked_cash_invoice_enters_balance_and_journal_once(self):
        achat = AchatEspece.objects.create(
            user=self.user, compte="Caisse d'Epargne", date='2026-10-13',
            fournisseur='Papeterie', intitule='Matériel', montant=Decimal('20.00'),
        )
        FactureAchat.objects.create(
            user=self.user, type_piece='FACTURE', beneficiaire='Papeterie',
            nature='MATERIEL', date_facture='2026-10-13', montant_ttc=Decimal('20.00'),
            mode_paiement='ESPECES', payee=True, fichier='factures/papeterie.pdf',
            achat_espece=achat,
        )
        facture = FactureAchat.objects.create(
            user=self.user, type_piece='FACTURE', beneficiaire='Leroy Merlin',
            nature='MATERIEL', reference='REF-11', date_facture='2026-10-15',
            montant_ttc=Decimal('48.99'), mode_paiement='ESPECES', payee=True,
            fichier='factures/leroy-merlin.pdf',
        )
        self.client.force_login(self.user)

        dashboard = self.client.get(reverse('dashboard'))
        compte = dashboard.context['comptes_bancaires'][0]
        bilan = self.client.get(reverse('bilan_banque'), {'annee': 2026})
        journal = bilan.context['journal_comptable']

        self.assertNotContains(dashboard, 'dont recettes en espèces')
        self.assertContains(dashboard, 'dont dépenses de caisse : 68,99 €')
        self.assertContains(dashboard, 'Variation de caisse')
        self.assertEqual(bilan.context['total_charges'], Decimal('68.99'))
        self.assertEqual(bilan.context['charges_tous'], Decimal('68.99'))
        self.assertEqual(bilan.context['caisse'], Decimal('-68.99'))
        self.assertEqual(bilan.context['total_especes_tous'], Decimal('-68.99'))
        self.assertEqual(compte['depenses'], Decimal('68.99'))
        self.assertEqual(compte['especes'], Decimal('-68.99'))
        self.assertEqual(compte['encaissements_especes'], Decimal('0.00'))
        self.assertEqual(compte['depenses_caisse'], Decimal('68.99'))
        self.assertEqual(compte['variation_caisse'], Decimal('-68.99'))
        self.assertEqual(
            sum((ligne['credit'] for ligne in journal if ligne['compte'] == '530000'),
                Decimal('0.00')),
            Decimal('68.99'),
        )
        self.assertTrue(any(facture.reference in e['libelle'] for e in bilan.context['ecritures']))
        self.assertEqual(
            sum((ligne['total'] for ligne in bilan.context['bilans_mensuels'][0]['charges']),
                Decimal('0')),
            Decimal('68.99'),
        )

    def test_cash_purchase_creation_and_final_lock(self):
        self.client.login(username='bilan-test', password='password')
        response = self.client.post(reverse('ajouter_achat_espece'), {
            'compte': "Caisse d'Epargne", 'date': '13/10/26',
            'fournisseur': 'Papeterie', 'intitule': 'Matériel',
            'montant': '20.00', 'note': '',
        })
        self.assertRedirects(response, reverse('achats_especes'))
        achat = AchatEspece.objects.get(user=self.user)
        self.assertEqual(achat.date, date(2026, 10, 13))

        listing = self.client.get(reverse('achats_especes'))
        self.assertContains(listing, 'Espèces encaissées')
        self.assertContains(listing, 'Achats en espèces')
        self.assertContains(listing, 'Papeterie')
        self.assertContains(listing, 'Valider définitivement')

        confirmation = self.client.get(reverse('valider_achat_espece', args=[achat.pk]))
        self.assertEqual(confirmation.status_code, 200)
        response = self.client.post(reverse('valider_achat_espece', args=[achat.pk]))
        self.assertRedirects(response, reverse('achats_especes'))
        achat.refresh_from_db()
        self.assertTrue(achat.validee)
        self.assertEqual(achat.validee_par, self.user)
        self.assertEqual(
            self.client.get(reverse('modifier_achat_espece', args=[achat.pk])).status_code, 404,
        )
        self.assertEqual(
            self.client.get(reverse('supprimer_achat_espece', args=[achat.pk])).status_code, 404,
        )

    def test_cash_purchase_tab_displays_paid_cash_invoices_without_duplicates(self):
        manual_purchase = AchatEspece.objects.create(
            user=self.user, compte="Caisse d'Epargne", date='2026-10-13',
            fournisseur='Papeterie', intitule='Matériel', montant=Decimal('20.00'),
        )
        linked_invoice = FactureAchat.objects.create(
            user=self.user, type_piece='FACTURE', beneficiaire='Papeterie',
            nature='MATERIEL', date_facture='2026-10-13', montant_ttc=Decimal('20.00'),
            mode_paiement='ESPECES', payee=True, fichier='factures/papeterie.pdf',
            achat_espece=manual_purchase,
        )
        cash_invoice = FactureAchat.objects.create(
            user=self.user, type_piece='AUTRE', beneficiaire='KM ISOLATION',
            nature='AUTRE', date_facture='2026-10-15', montant_ttc=Decimal('950.40'),
            mode_paiement='ESPECES', payee=True, fichier='factures/isolation.pdf',
        )
        FactureAchat.objects.create(
            user=self.user, type_piece='FACTURE', beneficiaire='À payer',
            nature='AUTRE', date_facture='2026-10-16', montant_ttc=Decimal('10.00'),
            mode_paiement='ESPECES', payee=False, fichier='factures/impayee.pdf',
        )
        FactureAchat.objects.create(
            user=self.user, type_piece='FACTURE', beneficiaire='Virement',
            nature='AUTRE', date_facture='2026-10-17', montant_ttc=Decimal('15.00'),
            mode_paiement='VIREMENT', payee=True, fichier='factures/virement.pdf',
        )
        FactureAchat.objects.create(
            user=self.user, type_piece='RECU_DON', beneficiaire='Donateur',
            nature='AUTRE', date_facture='2026-10-18', montant_ttc=Decimal('25.00'),
            mode_paiement='ESPECES', payee=True, fichier='factures/don.pdf',
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse('achats_especes'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context['factures_especes']), [cash_invoice])
        self.assertEqual(response.context['total_factures_especes'], Decimal('950.40'))
        self.assertContains(response, 'KM ISOLATION')
        self.assertContains(response, 'Papeterie')
        self.assertContains(response, 'Factures payées en espèces')
        self.assertContains(response, 'Total TTC')
        self.assertEqual(manual_purchase.factures.get(), linked_invoice)

    def test_cash_entry_final_validation_locks_edit_and_delete(self):
        encaissement = EncaissementEspeces.objects.create(
            user=self.user, compte="Caisse d'Epargne", date='2026-10-10',
            montant=Decimal('25.00'), note='Collecte',
        )
        self.client.login(username='bilan-test', password='password')

        confirmation = self.client.get(reverse('valider_especes', args=[encaissement.pk]))
        self.assertEqual(confirmation.status_code, 200)
        self.assertContains(confirmation, 'ne pourra plus être modifiée ni supprimée')
        response = self.client.post(reverse('valider_especes', args=[encaissement.pk]))
        self.assertEqual(response.status_code, 302)

        encaissement.refresh_from_db()
        self.assertTrue(encaissement.validee)
        self.assertIsNotNone(encaissement.validee_le)
        self.assertEqual(encaissement.validee_par, self.user)
        self.assertEqual(
            self.client.get(reverse('modifier_especes', args=[encaissement.pk])).status_code, 404,
        )
        self.assertEqual(
            self.client.get(reverse('supprimer_especes', args=[encaissement.pk])).status_code, 404,
        )
        date_validation = encaissement.validee_le
        self.client.post(reverse('valider_especes', args=[encaissement.pk]))
        encaissement.refresh_from_db()
        self.assertEqual(encaissement.validee_le, date_validation)

    def test_aid_final_validation_locks_edit_and_delete(self):
        aide = AideFinanciere.objects.create(
            user=self.user, compte="Caisse d'Epargne", date='2026-10-10',
            beneficiaire='Personne aidée', type_aide='AIDE_DIRECTE',
            montant=Decimal('140.00'),
        )
        self.client.login(username='bilan-test', password='password')

        confirmation = self.client.get(reverse('valider_aide_financiere', args=[aide.pk]))
        self.assertEqual(confirmation.status_code, 200)
        response = self.client.post(reverse('valider_aide_financiere', args=[aide.pk]))
        self.assertEqual(response.status_code, 302)

        aide.refresh_from_db()
        self.assertTrue(aide.validee)
        self.assertIsNotNone(aide.validee_le)
        self.assertEqual(aide.validee_par, self.user)
        self.assertEqual(
            self.client.get(
                reverse('modifier_aide_financiere', args=[aide.pk]),
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse('supprimer_aide_financiere', args=[aide.pk]),
            ).status_code,
            404,
        )

    def test_annual_bilan_reports_all_twelve_statement_months(self):
        for month in range(1, 13):
            if month == 10:
                continue
            ReleveBancaire.objects.create(
                user=self.user, numero=month, date_fin=date(2026, month, 28),
                date_ouverture='2026-01-01', compte="Caisse d'Epargne",
                solde_initial=Decimal('100.00'), solde_final=Decimal('100.00'),
                fichier=f'releves/{month}.pdf',
            )
        self.client.login(username='bilan-test', password='password')

        response = self.client.get(reverse('bilan_banque'), {'annee': 2026})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['nombre_mois_releves'], 12)
        self.assertEqual(response.context['mois_manquants'], [])
        self.assertEqual(len(response.context['bilans_mensuels']), 12)
        self.assertEqual(response.context['date_debut_tous'], date(2026, 1, 1))
        self.assertContains(response, '12/12 mois regroupés')
        self.assertEqual(response.context['ouverture_tous'], Decimal('100.00'))
        self.assertEqual(response.context['actif_tous'], Decimal('100.00'))

    def test_december_previous_year_completes_the_twelve_month_coverage(self):
        for month in range(1, 12):
            if month == 10:
                continue
            ReleveBancaire.objects.create(
                user=self.user, numero=month, date_fin=date(2026, month, 28),
                date_ouverture='2025-12-31', compte="Caisse d'Epargne",
                solde_initial=Decimal('100.00'), solde_final=Decimal('100.00'),
                fichier=f'releves/{month}.pdf',
            )
        ReleveBancaire.objects.create(
            user=self.user, numero=12, date_fin='2025-12-31', date_ouverture='2025-11-30',
            compte="Caisse d'Epargne", solde_initial=Decimal('90.00'),
            solde_final=Decimal('100.00'), fichier='releves/decembre2025.pdf',
        )
        self.client.login(username='bilan-test', password='password')

        response = self.client.get(reverse('bilan_banque'), {'annee': 2026})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['nombre_mois_tous'], 12)
        self.assertEqual(response.context['mois_manquants_tous'], [])
        self.assertTrue(response.context['decembre_precedent_inclus'])
        self.assertEqual(len(response.context['bilans_mensuels']), 12)
        self.assertTrue(response.context['bilans_mensuels'][0]['reference'])
        self.assertContains(response, '12/12 mois regroupés')
        self.assertNotContains(response, 'Décembre 2025 est inclus')
        self.assertNotContains(response, 'Relevés manquants : Déc.')

    def test_duplicate_expense_is_flagged(self):
        Depense.objects.create(
            user=self.user, titre='Fournitures', montant_ht=Decimal('10.00'),
            tva_taux=Decimal('20.00'), categorie='MATERIEL', date='2026-01-15',
        )
        form = DepenseForm(data={
            'titre': 'fournitures', 'montant_ht': '10.00', 'tva_taux': '20.00',
            'categorie': 'MATERIEL', 'autre_details': '', 'date': '2026-01-15',
        }, user=self.user)

        self.assertFalse(form.is_valid())
        self.assertIn('confirmer_doublon', form.errors)

    def test_duplicate_cash_receipt_is_flagged(self):
        EncaissementEspeces.objects.create(
            user=self.user, compte="Caisse d'Epargne", date='2026-01-15',
            montant=Decimal('20.00'), note='Collecte',
        )
        form = EspecesForm(data={
            'compte': "Caisse d'Epargne", 'date': '2026-01-15',
            'montant': Decimal('20.00'), 'note': 'Collecte',
        }, user=self.user)

        self.assertFalse(form.is_valid())
        self.assertIn('confirmer_doublon', form.errors)

    def test_duplicate_invoice_is_flagged(self):
        FactureAchat.objects.create(
            user=self.user, beneficiaire='Fournisseur', paye_par='', nature='AUTRE',
            reference='REF-1', date_facture='2026-01-15', montant_ttc=Decimal('20.00'),
            payee=True, fichier='factures/test.pdf',
        )
        form = FactureAchatForm(
            data={
                'beneficiaire': 'fournisseur', 'paye_par': '', 'nature': 'AUTRE',
                'reference': 'ref-1', 'date_facture': '2026-01-15',
                'montant_ttc': '20.00', 'payee': 'on',
            },
            files={'fichier': SimpleUploadedFile('facture.pdf', b'pdf')},
            user=self.user,
        )

        self.assertFalse(form.is_valid())
        self.assertIn('confirmer_doublon', form.errors)

    def test_invoice_other_nature_requires_and_saves_details(self):
        data = {
            'type_piece': 'FACTURE', 'beneficiaire': 'Fournisseur précis', 'paye_par': '',
            'nature': 'AUTRE', 'nature_autre': '', 'reference': 'REF-AUTRE',
            'date_facture': '2026-01-15', 'montant_ttc': '20.00', 'payee': 'on',
        }
        form = FactureAchatForm(
            data=data, files={'fichier': SimpleUploadedFile('facture.pdf', b'pdf')},
            user=self.user,
        )
        self.assertFalse(form.is_valid())
        self.assertIn('nature_autre', form.errors)

        data['nature_autre'] = ' Tapis '
        form = FactureAchatForm(
            data=data, files={'fichier': SimpleUploadedFile('facture.pdf', b'pdf')},
            user=self.user,
        )
        self.assertTrue(form.is_valid(), form.errors)
        facture = form.save(commit=False)
        facture.user = self.user
        facture.fichier = 'factures/test.pdf'
        facture.save()
        self.assertEqual(facture.nature_affichee, 'Autre — Tapis')

    def test_invoice_donation_nature_is_accepted(self):
        form = FactureAchatForm(
            data={
                'type_piece': 'FACTURE', 'beneficiaire': 'Association CPI', 'paye_par': '',
                'nature': 'DON', 'nature_autre': '', 'reference': 'DON-1',
                'date_facture': '2026-01-15', 'montant_ttc': '20.00', 'payee': 'on',
            },
            files={'fichier': SimpleUploadedFile('don.pdf', b'pdf')},
            user=self.user,
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['nature'], 'DON')


class ReleveImportBatchTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='releve-batch', password='password')
        self.client.login(username='releve-batch', password='password')
        self.media_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.media_dir.cleanup)
        settings_override = override_settings(MEDIA_ROOT=self.media_dir.name)
        settings_override.enable()
        self.addCleanup(settings_override.disable)

    def _info(self, numero, date_fin):
        return {
            'banque': 'CAISSE_EPARGNE',
            'numero': numero,
            'date_fin': date_fin,
            'date_ouverture': date(2025, 12, 31),
            'solde_initial': Decimal('100.00'),
            'solde_final': Decimal('100.00'),
            'avertissements': [],
            'operations': [],
        }

    def _fichier(self, nom, contenu):
        return SimpleUploadedFile(nom, contenu, content_type='application/pdf')

    def test_imports_multiple_pdf_statements_in_one_submission(self):
        form_response = self.client.get(reverse('importer_releve'))
        self.assertContains(form_response, 'multiple')

        with patch(
            'compta.views.analyser_releve',
            side_effect=lambda contenu: self._info(
                int(contenu.decode()), date(2026, int(contenu.decode()), 28),
            ),
        ) as analyser:
            response = self.client.post(reverse('importer_releve'), {
                'compte': 'janvier2026',
                'fichiers': [
                    self._fichier('janvier.pdf', b'1'),
                    self._fichier('fevrier.pdf', b'2'),
                ],
            })

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('releves'))
        self.assertEqual(analyser.call_count, 2)
        releves = ReleveBancaire.objects.filter(user=self.user).order_by('numero')
        self.assertEqual(releves.count(), 2)
        self.assertEqual(list(releves.values_list('numero', flat=True)), [1, 2])
        self.assertEqual(set(releves.values_list('compte', flat=True)), {"Caisse d'Epargne"})
        self.assertNotContains(self.client.get(reverse('releves')), 'Bilan annuel consolidé')

    def test_rejects_duplicate_statements_in_batch_without_importing_any(self):
        info = self._info(1, date(2026, 1, 31))
        with patch('compta.views.analyser_releve', return_value=info):
            response = self.client.post(reverse('importer_releve'), {
                'compte': "Caisse d'Epargne",
                'fichiers': [
                    self._fichier('releve-a.pdf', b'a'),
                    self._fichier('releve-b.pdf', b'b'),
                ],
            })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'déjà importé ou sélectionné')
        self.assertFalse(ReleveBancaire.objects.filter(user=self.user).exists())

    def test_releve_form_validates_each_file_extension(self):
        form = ReleveForm(files={
            'fichiers': [
                self._fichier('releve.pdf', b'pdf'),
                self._fichier('document.txt', b'txt'),
            ],
        })

        self.assertFalse(form.is_valid())
        self.assertIn('fichiers', form.errors)

    def test_existing_month_named_releve_is_regrouped_using_pdf_bank_detection(self):
        releve = ReleveBancaire.objects.create(
            user=self.user, numero=1, date_fin='2026-01-31', date_ouverture='2025-12-31',
            compte='janvier2026', solde_initial=Decimal('100.00'),
            solde_final=Decimal('100.00'),
            fichier=self._fichier('janvier2026.pdf', b'pdf'),
        )
        info = self._info(1, date(2026, 1, 31))
        with patch('compta.views.analyser_releve', return_value=info):
            response = self.client.post(reverse('regrouper_releves_auto'))

        self.assertEqual(response.status_code, 302)
        releve.refresh_from_db()
        self.assertEqual(releve.compte, "Caisse d'Epargne")


class ExerciceComptableTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='exercice-test', password='password')
        self.client.login(username='exercice-test', password='password')

    def creer_releve(self, numero, date_fin, ouverture, solde_initial, solde_final):
        return ReleveBancaire.objects.create(
            user=self.user, numero=numero, date_fin=date_fin, date_ouverture=ouverture,
            compte="Caisse d'Epargne", solde_initial=Decimal(solde_initial),
            solde_final=Decimal(solde_final), fichier=f'releves/{date_fin}.pdf',
        )

    def test_bilan_2027_carries_forward_2026_closing_balance(self):
        releve_2026 = self.creer_releve(12, '2026-12-31', '2026-11-30', '90.00', '100.00')
        OperationBancaire.objects.create(
            releve=releve_2026, date_operation='2026-12-15', date_valeur='2026-12-15',
            libelle='PAIEMENT', detail='', montant=Decimal('-50.00'),
            type_op='CARTE', intitule='Dépense 2026',
        )
        releve_2027 = self.creer_releve(1, '2027-01-31', '2026-12-31', '100.00', '125.00')
        OperationBancaire.objects.create(
            releve=releve_2027, date_operation='2027-01-10', date_valeur='2027-01-10',
            libelle='VIREMENT RECU', detail='', montant=Decimal('25.00'),
            type_op='VIREMENT_RECU', intitule='Cotisation',
        )

        response = self.client.get(reverse('bilan_banque'), {'annee': 2027})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['annee'], 2027)
        self.assertIn(2027, response.context['annees'])
        self.assertTrue({2026, 2027, 2028}.issubset(response.context['annees']))
        for annee in (2026, 2027, 2028):
            self.assertContains(response, f'<option value="{annee}"')
        self.assertEqual(response.context['ouverture_tous'], Decimal('100.00'))
        self.assertEqual(response.context['cloture_banque_tous'], Decimal('125.00'))
        self.assertEqual(response.context['resultat_tous'], Decimal('25.00'))
        self.assertEqual(response.context['total_credits'], Decimal('25.00'))
        self.assertEqual(response.context['total_debits'], Decimal('0.00'))
        self.assertEqual(response.context['nombre_mois_releves'], 2)

    def test_statement_list_is_filtered_by_selected_year(self):
        self.creer_releve(12, '2026-12-31', '2026-11-30', '90.00', '100.00')
        self.creer_releve(1, '2027-01-31', '2026-12-31', '100.00', '125.00')

        response = self.client.get(reverse('releves'), {'annee': 2026})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['annee'], 2026)
        self.assertEqual(list(response.context['object_list'].values_list('date_fin', flat=True)),
                         [date(2026, 12, 31)])

    def test_year_is_selectable_from_statement_even_without_operations(self):
        self.creer_releve(1, '2027-01-31', '2026-12-31', '100.00', '100.00')

        response = self.client.get(reverse('encaissements'), {'annee': 2027})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['annee'], 2027)
        self.assertIn(2027, response.context['annees'])

    def test_invoice_list_is_filtered_by_selected_year(self):
        for year in (2026, 2027):
            FactureAchat.objects.create(
                user=self.user, beneficiaire=f'Fournisseur {year}',
                date_facture=date(year, 2, 1), montant_ttc=Decimal('20.00'),
                fichier=f'factures/facture-{year}.pdf',
            )

        response = self.client.get(reverse('factures'), {'annee': 2026})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['annee'], 2026)
        self.assertEqual(
            [ligne['facture'].date_facture.year for ligne in response.context['lignes']],
            [2026],
        )
        response_2027 = self.client.get(reverse('factures'), {'annee': 2027})
        self.assertEqual(response_2027.context['annee'], 2027)
        self.assertEqual(
            [ligne['facture'].date_facture.year for ligne in response_2027.context['lignes']],
            [2027],
        )

    def test_dashboard_uses_the_selected_year_for_bank_data_and_totals(self):
        releve_2025 = self.creer_releve(12, '2025-12-31', '2025-11-30', '90.00', '100.00')
        self.creer_releve(12, '2026-12-31', '2026-11-30', '100.00', '120.00')
        for year, amount in ((2025, '15.00'), (2026, '25.00')):
            FactureAchat.objects.create(
                user=self.user, beneficiaire=f'Fournisseur {year}',
                date_facture=date(year, 2, 1), montant_ttc=Decimal(amount),
                fichier=f'factures/facture-{year}.pdf',
            )
        response = self.client.get(reverse('dashboard'), {'annee': 2025})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['annee'], 2025)
        self.assertEqual(response.context['total_factures'], Decimal('15.00'))
        self.assertEqual(response.context['comptes_bancaires'][0]['dernier'], releve_2025)
        self.assertContains(response, '<select name="annee"')
        self.assertContains(
            response,
            f'href="{reverse("cotisations_adherents")}?annee=2025"',
        )

    def test_cash_receipts_are_filtered_by_selected_year(self):
        for year in (2025, 2026):
            EncaissementEspeces.objects.create(
                user=self.user, compte="Caisse d'Epargne", date=date(year, 1, 15),
                montant=Decimal('10.00'), note=f'Collecte {year}',
            )

        response = self.client.get(reverse('especes'), {'annee': 2026})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['annee'], 2026)
        self.assertContains(response, '<select name="annee"')
        self.assertEqual(
            [entree.date.year for entree in response.context['object_list']],
            [2026],
        )

    def test_selected_year_remains_available_on_a_tab_without_data_that_year(self):
        FactureAchat.objects.create(
            user=self.user, beneficiaire='Facture 2025',
            date_facture=date(2025, 2, 1), montant_ttc=Decimal('20.00'),
            fichier='factures/facture-2025.pdf',
        )
        EncaissementEspeces.objects.create(
            user=self.user, compte="Caisse d'Epargne", date=date(2026, 1, 15),
            montant=Decimal('10.00'), note='Collecte 2026',
        )

        response = self.client.get(reverse('especes'), {'annee': 2025})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['annee'], 2025)
        self.assertEqual(list(response.context['object_list']), [])

    def test_cash_purchases_and_unlinked_cash_invoices_are_filtered_by_year(self):
        for year in (2025, 2026):
            AchatEspece.objects.create(
                user=self.user, compte="Caisse d'Epargne", date=date(year, 2, 1),
                fournisseur=f'Fournisseur {year}', intitule='Fournitures',
                montant=Decimal('10.00'),
            )
            FactureAchat.objects.create(
                user=self.user, beneficiaire=f'Facture espèces {year}',
                date_facture=date(year, 3, 1), montant_ttc=Decimal('20.00'),
                mode_paiement='ESPECES', fichier=f'factures/especes-{year}.pdf',
            )

        response = self.client.get(reverse('achats_especes'), {'annee': 2026})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['annee'], 2026)
        self.assertContains(response, '<select name="annee"')
        self.assertEqual(
            [achat.date.year for achat in response.context['object_list']],
            [2026],
        )
        self.assertEqual(
            [facture.date_facture.year for facture in response.context['factures_especes']],
            [2026],
        )

    def test_aids_are_filtered_by_selected_year(self):
        for year in (2025, 2026):
            AideFinanciere.objects.create(
                user=self.user, compte="Caisse d'Epargne", date=date(year, 2, 1),
                beneficiaire=f'Bénéficiaire {year}', type_aide='AIDE_DIRECTE',
                montant=Decimal('10.00'),
            )

        response = self.client.get(reverse('aides_financieres'), {'annee': 2026})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['annee'], 2026)
        self.assertContains(response, '<select name="annee"')
        self.assertEqual(
            [aide.date.year for aide in response.context['object_list']],
            [2026],
        )
        self.assertEqual(response.context['total'], Decimal('10.00'))

    def test_cash_and_bank_dues_are_filtered_by_selected_year(self):
        releves = {
            year: self.creer_releve(
                12, f'{year}-12-31', f'{year}-11-30', '90.00', '100.00',
            )
            for year in (2025, 2026)
        }
        for year in (2025, 2026):
            CotisationAdherent.objects.create(
                user=self.user, compte="Caisse d'Epargne", date=date(year, 2, 1),
                adherent=f'Adhérent {year}', montant=Decimal('10.00'),
            )
            OperationBancaire.objects.create(
                releve=releves[year], date_operation=date(year, 2, 2),
                date_valeur=date(year, 2, 2), libelle='VIR SEPA MR TEST',
                detail='', montant=Decimal('20.00'), type_op='VIREMENT_RECU',
                intitule=f'Cotisation {year}',
            )

        response = self.client.get(reverse('cotisations_adherents'), {'annee': 2026})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['annee'], 2026)
        self.assertContains(response, '<select name="annee"')
        self.assertEqual(
            [cotisation.date.year for cotisation in response.context['object_list']],
            [2026],
        )
        self.assertEqual(
            [operation.date_operation.year
             for operation in response.context['operations_bancaires']],
            [2026],
        )
        self.assertEqual(response.context['total_general'], Decimal('30.00'))

