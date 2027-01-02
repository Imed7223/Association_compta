import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('compta', '0013_alter_factureachat_mode_paiement'),
    ]

    operations = [
        migrations.AddField(
            model_name='don',
            name='compte',
            field=models.CharField(blank=True, max_length=100, verbose_name='Compte associé'),
        ),
        migrations.AddField(
            model_name='don',
            name='encaissement',
            field=models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='don_lie', to='compta.encaissementespeces'),
        ),
        migrations.AddField(
            model_name='don',
            name='justificatif',
            field=models.FileField(blank=True, upload_to='justificatifs/dons/', validators=[django.core.validators.FileExtensionValidator(['pdf', 'jpg', 'jpeg', 'png'])]),
        ),
        migrations.AddField(
            model_name='don',
            name='operation',
            field=models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='don_lie', to='compta.operationbancaire'),
        ),
        migrations.AddField(
            model_name='don',
            name='situation',
            field=models.CharField(choices=[('A_QUALIFIER', 'À qualifier'), ('ESPECES', 'Nouveau don en espèces'), ('BANQUE_ATTENTE', 'Nouveau don bancaire en attente de relevé'), ('EXISTANT', 'Recette déjà enregistrée')], default='A_QUALIFIER', max_length=20, verbose_name='Comptabilisation'),
        ),
    ]
