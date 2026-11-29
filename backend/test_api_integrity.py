import socket
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.db import connections
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from rest_framework.exceptions import ValidationError

from backend.importers import import_price_list
from backend.models import Contact, Order, OrderEmail, OrderItem, ProductInfo, User
from backend.order_services import checkout
from backend.price_sources import public_address
from backend.test_import import price_list


class PriceAddressTests(SimpleTestCase):
    def test_rejects_private_addresses_and_bad_urls(self):
        for url in (
            "http://127.0.0.1/price.yaml",
            "http://[::1]/price.yaml",
            "file:///tmp/price.yaml",
            "http://user:password@example.com/a",
            "http://example.com:wrong/a",
        ):
            with self.subTest(url=url), self.assertRaises(ValidationError):
                public_address(url)

    @patch("backend.price_sources.socket.getaddrinfo")
    def test_rejects_host_if_any_dns_address_is_private(self, resolver):
        resolver.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443))
            for ip in ("8.8.8.8", "10.0.0.1")
        ]
        with self.assertRaises(ValidationError):
            public_address("https://supplier.example/price.yaml")

    @patch("backend.price_sources.socket.getaddrinfo")
    def test_accepts_public_dns_address(self, resolver):
        resolver.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443))
        ]
        self.assertEqual(
            public_address("https://supplier.example/price.yaml"), "8.8.8.8"
        )


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    ADMIN_EMAIL="admin@example.com",
)
class ConcurrentCheckoutTests(TransactionTestCase):
    def test_only_one_buyer_can_order_last_item(self):
        supplier = User.objects.create_user("supplier@example.com", type=User.Type.SHOP)
        document = price_list()
        document["goods"][0]["quantity"] = 1
        import_price_list(supplier, document)
        offer = ProductInfo.objects.get()
        orders = []
        for index in range(2):
            buyer = User.objects.create_user(
                f"buyer{index}@example.com", phone="+79991234567", is_active=True
            )
            contact = Contact.objects.create(
                user=buyer, city="Москва", street="Мира", house="1"
            )
            order = Order.objects.create(user=buyer, contact=contact)
            OrderItem.objects.create(
                order=order, product_info=offer, quantity=1, price=offer.price
            )
            orders.append(order)
        barrier = Barrier(2)

        def place(order):
            try:
                barrier.wait(timeout=10)
                checkout(order.user, order.pk, order.contact_id)
                return True
            except ValidationError:
                return False
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(place, orders))
        self.assertCountEqual(results, [True, False])
        offer.refresh_from_db()
        self.assertEqual(offer.quantity, 0)
        self.assertEqual(Order.objects.filter(status=Order.Status.NEW).count(), 1)
        self.assertEqual(Order.objects.filter(status=Order.Status.BASKET).count(), 1)
        self.assertEqual(OrderEmail.objects.count(), 2)
