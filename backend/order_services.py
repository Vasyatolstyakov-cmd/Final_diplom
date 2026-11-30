import ujson
from django.conf import settings
from django.db import transaction
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from backend.emails import queue_order_email
from backend.models import Contact, Order, OrderItem, ProductInfo, Shop, User
from backend.serializers import BasketAddSerializer, BasketEditSerializer


def parse_items(value, *, editing=False):
    if isinstance(value, str):
        try:
            value = ujson.loads(value)
        except ValueError as error:
            raise ValidationError({"items": "Ожидается JSON-список позиций"}) from error
    serializer = (BasketEditSerializer if editing else BasketAddSerializer)(
        data=value, many=True, allow_empty=False
    )
    serializer.is_valid(raise_exception=True)
    key = "id" if editing else "product_info"
    ids = [row[key] for row in serializer.validated_data]
    if len(ids) != len(set(ids)):
        raise ValidationError({"items": "Позиции не должны повторяться"})
    return serializer.validated_data


def parse_ids(value):
    if isinstance(value, str):
        value = value.split(",")
    field = serializers.ListField(
        child=serializers.IntegerField(min_value=1), allow_empty=False
    )
    return list(dict.fromkeys(field.run_validation(value)))


def lock_offers(ids):
    shop_ids = ProductInfo.objects.filter(pk__in=ids).values_list("shop_id", flat=True)
    # При одновременном обновлении прайса и оформлении заказа записи блокируются по-порядку, магазин, затем его товары.
    list(Shop.objects.select_for_update().filter(pk__in=shop_ids).order_by("pk"))
    offers = {
        offer.pk: offer
        for offer in ProductInfo.objects.select_for_update(of=("self",))
        .filter(pk__in=ids)
        .select_related("shop", "product")
        .order_by("pk")
    }
    if len(offers) != len(set(ids)):
        raise ValidationError("Одно из предложений не найдено")
    return offers


def check_available(offer, quantity):
    if not offer.shop.state:
        raise ValidationError(f"Магазин '{offer.shop.name}' не принимает заказы")
    if quantity > offer.quantity:
        raise ValidationError(f"Недостаточно товара '{offer.name}'")


@transaction.atomic
def change_basket(user, rows, *, editing=False):
    User.objects.select_for_update().get(pk=user.pk)
    basket, _ = Order.objects.get_or_create(user=user, status=Order.Status.BASKET)
    if editing:
        current = {item.pk: item for item in basket.items.all()}
        if any(row["id"] not in current for row in rows):
            raise ValidationError("Позиция не найдена в вашей корзине")
        offer_ids = [current[row["id"]].product_info_id for row in rows]
    else:
        offer_ids = [row["product_info"] for row in rows]
    offers = lock_offers(offer_ids)
    for row in rows:
        if editing:
            item = current[row["id"]]
            offer = offers[item.product_info_id]
            quantity = row["quantity"]
        else:
            offer = offers[row["product_info"]]
            item = basket.items.filter(product_info=offer).first()
            quantity = row["quantity"] + (item.quantity if item else 0)
        check_available(offer, quantity)
        if quantity > 2**31 - 1:
            raise ValidationError("Слишком большое количество товара")
        OrderItem.objects.update_or_create(
            order=basket,
            product_info=offer,
            defaults={"quantity": quantity, "price": offer.price},
        )
    return basket


@transaction.atomic
def delete_basket_items(user, ids):
    User.objects.select_for_update().get(pk=user.pk)
    items = OrderItem.objects.filter(
        order__user=user, order__status=Order.Status.BASKET, pk__in=ids
    )
    if items.count() != len(ids):
        raise ValidationError("Позиция не найдена в вашей корзине")
    return items.delete()[0]


@transaction.atomic
def checkout(user, basket_id, contact_id):
    user = User.objects.select_for_update().get(pk=user.pk)
    try:
        order = Order.objects.get(pk=basket_id, user=user, status=Order.Status.BASKET)
        contact = Contact.objects.get(pk=contact_id, user=user)
    except (Order.DoesNotExist, Contact.DoesNotExist) as error:
        raise ValidationError("Корзина или адрес не найдены") from error
    items = list(order.items.all())
    if not items or not user.phone:
        raise ValidationError("Заполните корзину и укажите телефон")
    offers = lock_offers([item.product_info_id for item in items])
    for item in items:
        offer = offers[item.product_info_id]
        check_available(offer, item.quantity)
        offer.quantity -= item.quantity
        offer.save(update_fields=("quantity",))
        item.price = offer.price
        item.product_name = offer.name
        item.shop_name = offer.shop.name
        item.save(update_fields=("price", "product_name", "shop_name"))
    order.status = Order.Status.NEW
    order.contact = contact
    order.delivery_address = str(contact)
    order.contact_phone = user.phone
    order.save(update_fields=("status", "contact", "delivery_address", "contact_phone"))
    queue_order_email(order, user.email, f"Заказ {order.pk} принят")
    queue_order_email(order, settings.ADMIN_EMAIL, f"Накладная по заказу {order.pk}")
    return order


@transaction.atomic
def change_order_status(pk, status):
    try:
        order = (
            Order.objects.select_for_update()
            .exclude(status=Order.Status.BASKET)
            .get(pk=pk)
        )
    except Order.DoesNotExist as error:
        raise ValidationError("Заказ не найден") from error
    if order.status != status:
        order.status = status
        order.save(update_fields=("status",))
        queue_order_email(order, order.user.email, f"Изменён статус заказа {order.pk}")
    return order
