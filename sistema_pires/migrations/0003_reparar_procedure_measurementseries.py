from django.db import migrations


def reparar_coluna_procedure(apps, schema_editor):
    """Acrescenta a coluna ausente usando a definição histórica do campo."""
    MeasurementSeries = apps.get_model(
        "sistema_pires",
        "MeasurementSeries",
    )
    field = MeasurementSeries._meta.get_field("procedure")
    connection = schema_editor.connection

    with connection.cursor() as cursor:
        columns = {
            column.name
            for column in connection.introspection.get_table_description(
                cursor,
                MeasurementSeries._meta.db_table,
            )
        }

    # Em bancos novos, a 0002 já cria a coluna.
    # No banco antigo, acrescenta coluna, índice e vínculo da ForeignKey.
    if field.column not in columns:
        schema_editor.add_field(MeasurementSeries, field)


class Migration(migrations.Migration):
    dependencies = [
        (
            "sistema_pires",
            "0002_assetcomponent_measurementseries_and_more",
        ),
    ]

    operations = [
        migrations.RunPython(
            reparar_coluna_procedure,
            reverse_code=migrations.RunPython.noop,
        ),
    ]