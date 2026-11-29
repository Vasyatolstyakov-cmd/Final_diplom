import logging
from smtplib import SMTPException

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import APIException

from backend.models import ConfirmEmailToken, OrderEmail

logger = logging.getLogger(__name__)


class MailUnavailable(APIException):
    status_code = 503
    default_detail = "Не удалось отправить письмо. Повторите запрос позже"


def send_confirmation(user):
    user.confirmation_tokens.all().delete()
    token = ConfirmEmailToken.objects.create(user=user)
    try:
        send_mail(
            "Подтверждение email",
            f"Подтвердите email {user.email}.\nТокен: {token.key}\nТокен действует 24 часа.",
            settings.DEFAULT_FROM_EMAIL,
            [user.email],
        )
    except (OSError, SMTPException) as error:
        raise MailUnavailable() from error


@transaction.atomic
def send_order_email(pk):
    message = OrderEmail.objects.select_for_update().get(pk=pk)
    if message.sent_at:
        return
    try:
        send_mail(
            message.subject,
            message.body,
            settings.DEFAULT_FROM_EMAIL,
            [message.recipient],
        )
    except (OSError, SMTPException):
        logger.exception(
            "Не отправлено письмо %s по заказу %s", message.pk, message.order_id
        )
        return
    message.sent_at = timezone.now()
    message.save(update_fields=("sent_at",))


def queue_order_email(order, recipient, subject):
    lines = [f"Заказ {order.pk}", f"Статус: {order.get_status_display()}"]
    for item in order.items.all():
        lines.append(
            f"{item.product_name}, {item.shop_name}: {item.quantity} шт. по {item.price}, сумма {item.total}"
        )
    lines.extend(
        [
            f"Итого: {order.total}",
            f"Адрес: {order.delivery_address}",
            f"Телефон: {order.contact_phone}",
        ]
    )
    message = OrderEmail.objects.create(
        order=order, recipient=recipient, subject=subject, body="\n".join(lines)
    )
    transaction.on_commit(lambda: send_order_email(message.pk))
