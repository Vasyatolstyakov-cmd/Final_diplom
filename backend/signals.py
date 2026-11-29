from smtplib import SMTPException

from django.conf import settings
from django.core.mail import send_mail
from django.dispatch import receiver
from django_rest_passwordreset.signals import (
    post_password_reset,
    reset_password_token_created,
)
from rest_framework.authtoken.models import Token

from backend.emails import MailUnavailable


@receiver(reset_password_token_created)
def password_reset_email(sender, reset_password_token, **kwargs):
    try:
        send_mail(
            "Восстановление пароля",
            f"Токен: {reset_password_token.key}\nТокен действует 24 часа.",
            settings.DEFAULT_FROM_EMAIL,
            [reset_password_token.user.email],
        )
    except (OSError, SMTPException) as error:
        raise MailUnavailable() from error


@receiver(post_password_reset)
def revoke_auth_token(sender, user, **kwargs):
    Token.objects.filter(user=user).delete()
