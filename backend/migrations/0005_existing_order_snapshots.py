from django.db import migrations


def fill_snapshots(apps, schema_editor):
    Order = apps.get_model("backend", "Order")
    OrderItem = apps.get_model("backend", "OrderItem")
    alias = schema_editor.connection.alias
    for order in (
        Order.objects.using(alias)
        .exclude(status="basket")
        .select_related("contact", "user")
        .iterator()
    ):
        if order.contact:
            contact = order.contact
            parts = [contact.city, contact.street, f"д. {contact.house}"]
            for field, prefix in (
                ("building", "корп."),
                ("structure", "стр."),
                ("apartment", "кв."),
            ):
                value = getattr(contact, field)
                if value:
                    parts.append(f"{prefix} {value}")
            order.delivery_address = ", ".join(parts)
        order.contact_phone = order.user.phone
        order.save(using=alias, update_fields=("delivery_address", "contact_phone"))
    for item in (
        OrderItem.objects.using(alias)
        .exclude(order__status="basket")
        .select_related("product_info__shop")
        .iterator()
    ):
        item.product_name = item.product_info.name
        item.shop_name = item.product_info.shop.name
        item.save(using=alias, update_fields=("product_name", "shop_name"))


class Migration(migrations.Migration):
    dependencies = [
        ("backend", "0004_order_contact_phone_order_delivery_address_and_more")
    ]
    operations = [migrations.RunPython(fill_snapshots, migrations.RunPython.noop)]
