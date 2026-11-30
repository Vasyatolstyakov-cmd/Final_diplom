from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class ProductMigrationTests(TransactionTestCase):
    def test_merge_duplicate_products_keeps_offer_and_order(self):
        old = [
            (
                "backend",
                "0002_category_confirmemailtoken_contact_order_orderitem_and_more",
            )
        ]
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        self.addCleanup(self.migrate, latest)
        executor.migrate(old)
        apps = executor.loader.project_state(old).apps

        user = apps.get_model("backend", "User").objects.create(
            email="buyer@example.com"
        )
        supplier = apps.get_model("backend", "User").objects.create(
            email="shop@example.com"
        )
        shop = apps.get_model("backend", "Shop").objects.create(
            name="Магазин", user=supplier
        )
        category = apps.get_model("backend", "Category").objects.create(
            name="Смартфоны"
        )
        products = apps.get_model("backend", "Product").objects
        first = products.create(
            category=category, name="Телефон", description="Первая модель"
        )
        second = products.create(
            category=category, name="Телефон", description="Цвет синий"
        )
        products.create(category=category, name="Телефон", description="Цвет синий")
        offer = apps.get_model("backend", "ProductInfo").objects.create(
            shop=shop,
            product=second,
            external_id=42,
            name="Телефон",
            quantity=3,
            price=10,
            price_rrc=12,
        )
        order = apps.get_model("backend", "Order").objects.create(
            user=user, status="new"
        )
        item = apps.get_model("backend", "OrderItem").objects.create(
            order=order,
            product_info=offer,
            quantity=2,
            price=10,
        )

        apps = self.migrate(latest)
        products = apps.get_model("backend", "Product").objects
        self.assertEqual(products.count(), 1)
        self.assertEqual(
            products.get(pk=first.pk).description, "Первая модель\n\nЦвет синий"
        )
        migrated_offer = apps.get_model("backend", "ProductInfo").objects.get(
            pk=offer.pk
        )
        self.assertEqual(migrated_offer.product_id, first.pk)
        self.assertEqual(migrated_offer.quantity, 3)
        migrated_item = apps.get_model("backend", "OrderItem").objects.get(pk=item.pk)
        self.assertEqual(migrated_item.product_info_id, offer.pk)
        self.assertEqual(migrated_item.order_id, order.pk)
        self.assertEqual(migrated_item.quantity, 2)
        self.assertEqual(migrated_item.price, 10)

    @staticmethod
    def migrate(targets):
        executor = MigrationExecutor(connection)
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps
