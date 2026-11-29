from datetime import timedelta
from io import StringIO
from smtplib import SMTPException
from unittest.mock import patch

import ujson
import yaml
from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone
from django_rest_passwordreset.models import ResetPasswordToken
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from backend.importers import import_price_list
from backend.models import (
    ConfirmEmailToken,
    Contact,
    Order,
    OrderEmail,
    OrderItem,
    ProductInfo,
    Shop,
    User,
)
from backend.test_import import price_list

PASSWORD = "Strong-password-742!"


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    ADMIN_EMAIL="admin@example.com",
)
class AccountApiTests(APITestCase):
    def setUp(self):
        cache.clear()

    def register(self, **extra):
        data = {
            "email": "buyer@example.com",
            "password": PASSWORD,
            "first_name": "Иван",
            "last_name": "Петров",
            "company": "Компания",
            "position": "Менеджер",
        }
        data.update(extra)
        return self.client.post("/api/v1/user/register", data, format="multipart")

    def test_registration_confirmation_login_and_profile(self):
        self.assertEqual(self.register().status_code, 201)
        user = User.objects.get(email="buyer@example.com")
        self.assertFalse(user.is_active)
        self.assertTrue(user.check_password(PASSWORD))
        token = ConfirmEmailToken.objects.get(user=user)
        self.assertIn(token.key, mail.outbox[0].body)
        self.assertEqual(mail.outbox[0].to, [user.email])
        denied = self.client.post(
            "/api/v1/user/login", {"email": user.email, "password": PASSWORD}
        )
        self.assertIn(denied.status_code, (401, 403))
        confirmed = self.client.post(
            "/api/v1/user/register/confirm",
            {"email": user.email, "token": token.key},
            format="multipart",
        )
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(
            self.client.post(
                "/api/v1/user/register/confirm",
                {"email": user.email, "token": token.key},
            ).status_code,
            400,
        )
        login = self.client.post(
            "/api/v1/user/login", {"email": user.email.upper(), "password": PASSWORD}
        )
        self.assertEqual(login.status_code, 200)
        self.client.credentials(HTTP_AUTHORIZATION="Token " + login.data["Token"])
        profile = self.client.get("/api/v1/user/details")
        self.assertEqual(profile.data["company"], "Компания")
        self.assertNotIn("password", profile.data)

    def test_registration_rejects_invalid_password_duplicate_and_missing_name(self):
        self.assertEqual(self.register(password="123").status_code, 400)
        self.assertEqual(self.register(first_name="").status_code, 400)
        self.assertEqual(self.register().status_code, 201)
        self.assertEqual(self.register(email="BUYER@EXAMPLE.COM").status_code, 400)
        self.assertEqual(User.objects.count(), 1)

    def test_confirmation_checks_user_and_expiry(self):
        self.register()
        token = ConfirmEmailToken.objects.get()
        self.assertEqual(
            self.client.post(
                "/api/v1/user/register/confirm",
                {"email": "other@example.com", "token": token.key},
            ).status_code,
            400,
        )
        ConfirmEmailToken.objects.update(created_at=timezone.now() - timedelta(days=2))
        self.assertEqual(
            self.client.post(
                "/api/v1/user/register/confirm",
                {"email": "buyer@example.com", "token": token.key},
            ).status_code,
            400,
        )
        self.assertFalse(User.objects.get().is_active)

    def test_supplier_registration_creates_owned_shop(self):
        self.assertEqual(self.register(type="shop").status_code, 400)
        response = self.register(type="shop", shop_name="Магазин")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(Shop.objects.get().user.type, User.Type.SHOP)

    def test_email_change_requires_confirmation_and_revokes_token(self):
        user = User.objects.create_user("buyer@example.com", PASSWORD, is_active=True)
        token = Token.objects.create(user=user)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")
        changed = self.client.post(
            "/api/v1/user/details",
            {"email": "new@example.com", "middle_name": "Иванович"},
        )
        self.assertEqual(changed.status_code, 200)
        user.refresh_from_db()
        self.assertFalse(user.is_active)
        self.assertEqual(user.middle_name, "Иванович")
        self.assertEqual(self.client.get("/api/v1/user/details").status_code, 401)
        self.assertEqual(mail.outbox[0].to, ["new@example.com"])

    def test_password_reset_changes_password_and_revokes_old_token(self):
        user = User.objects.create_user("buyer@example.com", PASSWORD, is_active=True)
        auth = Token.objects.create(user=user)
        response = self.client.post(
            "/api/v1/user/password_reset", {"email": user.email}, format="multipart"
        )
        self.assertEqual(response.status_code, 200)
        reset = ResetPasswordToken.objects.get(user=user)
        self.assertIn(reset.key, mail.outbox[0].body)
        self.assertEqual(
            self.client.post(
                "/api/v1/password_reset/validate_token/", {"token": reset.key}
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/user/password_reset/confirm",
                {"token": reset.key, "password": "123"},
            ).status_code,
            400,
        )
        changed = self.client.post(
            "/api/v1/user/password_reset/confirm",
            {"token": reset.key, "password": "Changed-password-753!"},
        )
        self.assertEqual(changed.status_code, 200)
        user.refresh_from_db()
        self.assertTrue(user.check_password("Changed-password-753!"))
        self.assertFalse(user.check_password(PASSWORD))
        self.assertFalse(Token.objects.filter(pk=auth.pk).exists())
        self.assertEqual(
            self.client.post(
                "/api/v1/user/password_reset/confirm",
                {"token": reset.key, "password": PASSWORD},
            ).status_code,
            404,
        )

    def test_unknown_email_reset_does_not_reveal_account(self):
        response = self.client.post(
            "/api/v1/user/password_reset", {"email": "missing@example.com"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(mail.outbox), 0)

    @patch("backend.emails.send_mail", side_effect=SMTPException("SMTP unavailable"))
    def test_registration_failure_does_not_leave_inactive_account(self, send_mail):
        self.assertEqual(self.register().status_code, 503)
        self.assertFalse(User.objects.exists())


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    ADMIN_EMAIL="admin@example.com",
)
class OrderApiTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.buyer = User.objects.create_user(
            "buyer@example.com", PASSWORD, is_active=True, phone="+79991234567"
        )
        self.other = User.objects.create_user(
            "other@example.com", PASSWORD, is_active=True
        )
        self.suppliers = [
            User.objects.create_user(
                f"supplier{i}@example.com",
                PASSWORD,
                type=User.Type.SHOP,
                is_active=True,
            )
            for i in (1, 2)
        ]
        for i, supplier in enumerate(self.suppliers, 1):
            document = price_list()
            document["shop"] = f"Магазин {i}"
            document["goods"][0]["price"] = str(100 * i)
            import_price_list(supplier, document)
        self.offers = list(ProductInfo.objects.order_by("pk"))
        self.contact = Contact.objects.create(
            user=self.buyer, city="Москва", street="Лесная", house="1"
        )
        self.login(self.buyer)

    def login(self, user):
        token, _ = Token.objects.get_or_create(user=user)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")

    def basket(self):
        data = [{"product_info": offer.pk, "quantity": 2} for offer in self.offers]
        response = self.client.post(
            "/api/v1/basket", {"items": ujson.dumps(data)}, format="multipart"
        )
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def place(self):
        basket = self.basket()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                "/api/v1/order",
                {"id": basket["id"], "contact": self.contact.pk},
                format="multipart",
            )
        self.assertEqual(response.status_code, 201, response.data)
        return response.data

    def test_catalog_search_filters_and_detail(self):
        self.client.credentials()
        self.assertEqual(len(self.client.get("/api/v1/products").data), 2)
        shop = self.suppliers[0].shop
        category = self.offers[0].product.category
        filtered = self.client.get(
            "/api/v1/products",
            {"shop_id": shop.pk, "category_id": category.pk, "search": "чёрный"},
        )
        self.assertEqual(len(filtered.data), 1)
        self.assertEqual(filtered.data[0]["shop"]["id"], shop.pk)
        detail = self.client.get(f"/api/v1/products/{self.offers[0].pk}")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(len(detail.data["parameters"]), 4)
        self.assertEqual(
            self.client.get("/api/v1/products", {"shop_id": "wrong"}).status_code, 400
        )
        self.assertEqual(self.client.get("/api/v1/categories").status_code, 200)
        self.assertEqual(self.client.get("/api/v1/shops").status_code, 200)

    def test_contact_create_edit_delete_with_single_phone(self):
        payload = {
            "city": "Тула",
            "street": "Мира",
            "house": "2",
            "building": "3",
            "structure": "4",
            "apartment": "5",
            "first_name": "Иван",
            "last_name": "Петров",
            "middle_name": "Иванович",
            "phone": "+79997654321",
            "email": self.buyer.email,
        }
        response = self.client.post("/api/v1/user/contact", payload, format="multipart")
        self.assertEqual(response.status_code, 201)
        self.buyer.refresh_from_db()
        self.assertEqual(self.buyer.phone, payload["phone"])
        self.assertEqual(self.buyer.middle_name, payload["middle_name"])
        self.assertEqual(
            self.client.put(
                "/api/v1/user/contact", {"id": response.data["id"], "house": "10"}
            ).status_code,
            200,
        )
        self.assertEqual(len(self.client.get("/api/v1/user/contact").data), 2)
        self.assertEqual(
            self.client.delete(
                "/api/v1/user/contact", {"items": str(response.data["id"])}
            ).status_code,
            200,
        )

    def test_contact_limit_and_ownership(self):
        for _ in range(4):
            Contact.objects.create(
                user=self.buyer, city="Москва", street="Мира", house="2"
            )
        self.assertEqual(
            self.client.post(
                "/api/v1/user/contact", {"city": "Тула", "street": "Мира", "house": "3"}
            ).status_code,
            400,
        )
        self.login(self.other)
        self.assertEqual(
            self.client.put(
                "/api/v1/user/contact", {"id": self.contact.pk, "house": "100"}
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.delete(
                "/api/v1/user/contact", {"items": str(self.contact.pk)}
            ).status_code,
            400,
        )
        self.contact.refresh_from_db()
        self.assertEqual(self.contact.house, "1")

    def test_basket_edit_delete_and_owner_isolation(self):
        basket = self.basket()
        item = basket["items"][0]
        response = self.client.put(
            "/api/v1/basket",
            {"items": ujson.dumps([{"id": item["id"], "quantity": 3}])},
            format="multipart",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(OrderItem.objects.get(pk=item["id"]).quantity, 3)
        self.login(self.other)
        self.assertEqual(
            self.client.put(
                "/api/v1/basket",
                {"items": [{"id": item["id"], "quantity": 1}]},
                format="json",
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.delete(
                "/api/v1/basket", {"items": str(item["id"])}
            ).status_code,
            400,
        )
        self.login(self.buyer)
        self.assertEqual(
            self.client.delete(
                "/api/v1/basket", {"items": str(item["id"])}
            ).status_code,
            200,
        )
        self.assertEqual(Order.objects.get(pk=basket["id"]).items.count(), 1)

    def test_bad_basket_batch_rolls_back(self):
        for items in (
            "bad",
            [],
            [{"product_info": self.offers[0].pk, "quantity": 0}],
            [
                {"product_info": self.offers[0].pk, "quantity": 2},
                {"product_info": self.offers[1].pk, "quantity": 999},
            ],
        ):
            with self.subTest(items=items):
                response = self.client.post(
                    "/api/v1/basket", {"items": items}, format="json"
                )
                self.assertEqual(response.status_code, 400)
        self.assertEqual(OrderItem.objects.count(), 0)

    def test_order_stock_email_history_supplier_isolation_and_snapshot(self):
        order = self.place()
        self.assertEqual(order["status"], "new")
        self.assertEqual(order["total"], "600.00")
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(
            {m.to[0] for m in mail.outbox}, {self.buyer.email, "admin@example.com"}
        )
        for message in mail.outbox:
            self.assertIn("600.00", message.body)
            self.assertIn("Магазин 1", message.body)
            self.assertIn("Магазин 2", message.body)
        self.assertEqual(
            list(ProductInfo.objects.order_by("pk").values_list("quantity", flat=True)),
            [3, 3],
        )
        self.assertEqual(len(self.client.get("/api/v1/order").data), 1)
        self.login(self.other)
        self.assertEqual(
            self.client.get(f"/api/v1/order/{order['id']}").status_code, 404
        )
        for index, supplier in enumerate(self.suppliers, 1):
            self.login(supplier)
            result = self.client.get("/api/v1/partner/orders")
            self.assertEqual(len(result.data), 1)
            self.assertEqual(len(result.data[0]["items"]), 1)
            self.assertEqual(result.data[0]["total"], f"{200 * index}.00")
        self.contact.house = "99"
        self.contact.save()
        self.contact.delete()
        ProductInfo.objects.update(name="Новое название", price=999)
        self.login(self.buyer)
        saved = self.client.get(f"/api/v1/order/{order['id']}").data
        self.assertEqual(saved["total"], "600.00")
        self.assertEqual(saved["items"][0]["name"], "Телефон")
        self.assertIn("д. 1", saved["delivery_address"])

    def test_checkout_rejects_repeated_request_and_foreign_contact(self):
        basket = self.basket()
        foreign = Contact.objects.create(
            user=self.other, city="Тула", street="Мира", house="1"
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/order", {"id": basket["id"], "contact": foreign.pk}
            ).status_code,
            400,
        )
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(
                self.client.post(
                    "/api/v1/order", {"id": basket["id"], "contact": self.contact.pk}
                ).status_code,
                201,
            )
        self.assertEqual(
            self.client.post(
                "/api/v1/order", {"id": basket["id"], "contact": self.contact.pk}
            ).status_code,
            400,
        )
        self.assertEqual(OrderEmail.objects.count(), 2)

    def test_checkout_checks_current_stock_and_shop_state(self):
        basket = self.basket()
        ProductInfo.objects.filter(pk=self.offers[1].pk).update(quantity=1)
        self.assertEqual(
            self.client.post(
                "/api/v1/order", {"id": basket["id"], "contact": self.contact.pk}
            ).status_code,
            400,
        )
        self.offers[0].refresh_from_db()
        self.assertEqual(self.offers[0].quantity, 5)
        self.assertEqual(Order.objects.get(pk=basket["id"]).status, "basket")
        self.assertFalse(OrderEmail.objects.exists())
        self.login(self.suppliers[0])
        self.assertEqual(
            self.client.post(
                "/api/v1/partner/state", {"state": "false"}, format="multipart"
            ).status_code,
            200,
        )
        self.assertFalse(self.client.get("/api/v1/partner/state").data["state"])
        self.login(self.buyer)
        self.assertEqual(
            self.client.post(
                "/api/v1/basket",
                {"items": [{"product_info": self.offers[0].pk, "quantity": 1}]},
                format="json",
            ).status_code,
            400,
        )

    def test_status_change_only_by_admin_and_sends_email(self):
        order = self.place()
        url = f"/api/v1/order/{order['id']}"
        self.assertEqual(self.client.put(url, {"status": "sent"}).status_code, 403)
        admin = User.objects.create_superuser("admin@example.com", PASSWORD)
        self.login(admin)
        for state in ("confirmed", "assembled", "sent", "delivered", "canceled", "new"):
            before = len(mail.outbox)
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.put(url, {"status": state})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data["status"], state)
            self.assertEqual(len(mail.outbox), before + 1)
        self.assertEqual(self.client.put(url, {"status": "basket"}).status_code, 400)

    def test_order_survives_smtp_failure_and_letters_can_be_retried(self):
        with (
            patch("backend.emails.send_mail", side_effect=SMTPException("unavailable")),
            self.assertLogs("backend.emails", level="ERROR"),
        ):
            order = self.place()
        self.assertEqual(Order.objects.get(pk=order["id"]).status, "new")
        self.assertEqual(OrderEmail.objects.filter(sent_at__isnull=True).count(), 2)
        call_command("retry_order_emails", stdout=StringIO())
        self.assertEqual(len(mail.outbox), 2)
        call_command("retry_order_emails", stdout=StringIO())
        self.assertEqual(len(mail.outbox), 2)

    def test_supplier_import_file_and_url(self):
        self.login(self.suppliers[0])
        document = price_list()
        document["shop"] = "Магазин 1"
        raw = yaml.safe_dump(document, allow_unicode=True).encode()
        response = self.client.post(
            "/api/v1/partner/update",
            {"file": SimpleUploadedFile("new.yaml", raw)},
            format="multipart",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Shop.objects.get(user=self.suppliers[0]).filename, "new.yaml")
        with patch(
            "backend.views.download_price_list",
            return_value=(raw, "https://example.com/final.yaml"),
        ):
            response = self.client.post(
                "/api/v1/partner/update",
                {"url": "https://example.com/price.yaml"},
                format="multipart",
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            Shop.objects.get(user=self.suppliers[0]).url,
            "https://example.com/final.yaml",
        )
        self.assertEqual(Shop.objects.get(user=self.suppliers[0]).filename, "")

    def test_roles_and_anonymous_access(self):
        self.assertEqual(
            self.client.post("/api/v1/partner/update", {}).status_code, 403
        )
        self.login(self.suppliers[0])
        self.assertEqual(self.client.get("/api/v1/basket").status_code, 403)
        self.assertEqual(self.client.get("/api/v1/order").status_code, 403)
        self.client.credentials()
        for url in (
            "/api/v1/basket",
            "/api/v1/order",
            "/api/v1/user/contact",
            "/api/v1/user/details",
            "/api/v1/partner/orders",
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 401)
