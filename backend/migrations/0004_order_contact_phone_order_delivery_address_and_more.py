import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("backend", "0003_category_external_id_product_unique_category_product"),
    ]

    operations = [
        migrations.AddField(
            model_name="order",
            name="contact_phone",
            field=models.CharField(
                blank=True, max_length=20, verbose_name="Телефон при оформлении"
            ),
        ),
        migrations.AddField(
            model_name="order",
            name="delivery_address",
            field=models.TextField(blank=True, verbose_name="Адрес при оформлении"),
        ),
        migrations.AddField(
            model_name="orderitem",
            name="product_name",
            field=models.CharField(
                blank=True, max_length=255, verbose_name="Название при оформлении"
            ),
        ),
        migrations.AddField(
            model_name="orderitem",
            name="shop_name",
            field=models.CharField(
                blank=True, max_length=120, verbose_name="Магазин при оформлении"
            ),
        ),
        migrations.CreateModel(
            name="OrderEmail",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "recipient",
                    models.EmailField(max_length=254, verbose_name="Получатель"),
                ),
                ("subject", models.CharField(max_length=255, verbose_name="Тема")),
                ("body", models.TextField(verbose_name="Текст")),
                (
                    "sent_at",
                    models.DateTimeField(
                        blank=True, null=True, verbose_name="Отправлено"
                    ),
                ),
                (
                    "order",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="emails",
                        to="backend.order",
                    ),
                ),
            ],
            options={
                "verbose_name": "Письмо по заказу",
                "verbose_name_plural": "Письма по заказам",
            },
        ),
    ]
