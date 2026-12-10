import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("todos", "0001_initial"),
    ]

    operations = [
        migrations.AlterField(
            model_name="todo",
            name="task",
            field=models.TextField(
                max_length=500,
                validators=[django.core.validators.MaxLengthValidator(500)],
            ),
        ),
    ]
