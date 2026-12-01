"""
- `creado_por` y `creado_en` en artículos, licencias y PDF adjuntos (RF-20).
  Los registros que ya existen quedan sin ese dato.
- Topes: si los días se cuentan hábiles o corridos, y si el tope se cambió a
  mano. Arrancan en hábiles, como se contaban hasta ahora, salvo los artículos
  que el nomenclador da claramente en días corridos («60 días corridos por
  año»). «45 días corridos o no» quiere decir seguidos o salteados: no cambia.
- PDF adjunto: formulario DL-01 o resolución. Los que ya existen son
  resoluciones.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def marcar_dias_corridos(apps, schema_editor):
    LicenciaArticulo = apps.get_model("licencias", "LicenciaArticulo")
    LicenciaArticulo.objects.filter(plazo__contains="días corridos").exclude(
        plazo__contains="corridos o no"
    ).update(tope_computo="CORRIDOS")


class Migration(migrations.Migration):

    dependencies = [
        ('licencias', '0014_renglon_injustificada'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='licenciaarticulo',
            name='creado_en',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='licenciaarticulo',
            name='creado_por',
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='licenciaarticulo',
            name='tope_computo',
            field=models.CharField(choices=[('HABILES', 'Hábiles'), ('CORRIDOS', 'Corridos')], db_default='HABILES', default='HABILES', max_length=10, verbose_name='Días del tope'),
        ),
        migrations.AddField(
            model_name='licenciaarticulo',
            name='tope_editado',
            field=models.BooleanField(db_default=False, default=False, editable=False),
        ),
        migrations.AddField(
            model_name='licenciaotorgada',
            name='creado_en',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='licenciaotorgada',
            name='creado_por',
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='resolucionadjunta',
            name='creado_en',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='resolucionadjunta',
            name='creado_por',
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='resolucionadjunta',
            name='tipo',
            field=models.CharField(choices=[('DL-01', 'Formulario DL-01'), ('RESOLUCION', 'Resolución ministerial o externa')], db_default='RESOLUCION', default='RESOLUCION', max_length=12),
        ),
        migrations.AlterField(
            model_name='resolucionadjunta',
            name='descripcion',
            field=models.CharField(help_text='Por ejemplo: DL-01 firmado o Resolución ministerial N° 123/2026.', max_length=200),
        ),
        migrations.RunPython(marcar_dias_corridos, migrations.RunPython.noop),
    ]
