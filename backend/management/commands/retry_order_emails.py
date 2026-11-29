from django.core.management.base import BaseCommand

from backend.emails import send_order_email
from backend.models import OrderEmail


class Command(BaseCommand):
    help = "Повторяет отправку писем по заказам"

    def handle(self, *args, **options):
        for pk in OrderEmail.objects.filter(sent_at__isnull=True).values_list(
            "pk", flat=True
        ):
            send_order_email(pk)
        self.stdout.write("Попытка отправки завершена")
