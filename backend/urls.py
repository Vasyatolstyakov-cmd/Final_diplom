from django.urls import path
from django_rest_passwordreset.views import (
    reset_password_confirm,
    reset_password_request_token,
    reset_password_validate_token,
)

from backend import views

urlpatterns = [
    path("user/register", views.RegisterView.as_view()),
    path("user/register/confirm", views.ConfirmView.as_view()),
    path("user/login", views.LoginView.as_view()),
    path("user/details", views.ProfileView.as_view()),
    path("user/contact", views.ContactView.as_view()),
    path("user/password_reset", reset_password_request_token),
    path("user/password_reset/confirm", reset_password_confirm),
    path("password_reset/validate_token/", reset_password_validate_token),
    path("categories", views.CategoriesView.as_view()),
    path("shops", views.ShopsView.as_view()),
    path("products", views.ProductsView.as_view()),
    path("products/<int:pk>", views.ProductDetailView.as_view()),
    path("basket", views.BasketView.as_view()),
    path("order", views.OrdersView.as_view()),
    path("order/<int:pk>", views.OrderDetailView.as_view()),
    path("partner/update", views.PartnerUpdateView.as_view()),
    path("partner/state", views.PartnerStateView.as_view()),
    path("partner/orders", views.PartnerOrdersView.as_view()),
]
