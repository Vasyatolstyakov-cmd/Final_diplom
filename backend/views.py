from datetime import timedelta

from django.contrib.auth import authenticate
from django.core.exceptions import ValidationError as ModelValidationError
from django.db import IntegrityError, transaction
from django.db.models import Prefetch, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.authtoken.models import Token
from rest_framework.exceptions import (
    AuthenticationFailed,
    ValidationError,
)
from rest_framework.permissions import AllowAny, BasePermission, IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from backend.importers import import_price_list, load_price_list
from backend.models import (
    Category,
    ConfirmEmailToken,
    Contact,
    Order,
    OrderItem,
    ProductInfo,
    Shop,
    User,
)
from backend.order_services import (
    change_basket,
    change_order_status,
    checkout,
    delete_basket_items,
    parse_ids,
    parse_items,
)
from backend.price_sources import download_price_list
from backend.serializers import (
    CategorySerializer,
    CheckoutSerializer,
    ConfirmationSerializer,
    ContactSerializer,
    ImportSerializer,
    LoginSerializer,
    OfferSerializer,
    OrderSerializer,
    ProfileSerializer,
    RegistrationSerializer,
    ShopSerializer,
    ShopStateSerializer,
    StatusSerializer,
)


class IsBuyer(BasePermission):
    def has_permission(self, request, view):
        return bool(
            request.user.is_authenticated and request.user.type == User.Type.BUYER
        )


class IsSupplier(BasePermission):
    def has_permission(self, request, view):
        return bool(
            request.user.is_authenticated and request.user.type == User.Type.SHOP
        )


class RegisterView(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()

    def post(self, request):
        serializer = RegistrationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                serializer.save()
        except IntegrityError as error:
            raise ValidationError(
                "Email или название магазина уже используются"
            ) from error
        return Response({"Status": True}, status=201)


class ConfirmView(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()

    @transaction.atomic
    def post(self, request):
        serializer = ConfirmationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        user = (
            User.objects.select_for_update().filter(email__iexact=data["email"]).first()
        )
        token = ConfirmEmailToken.objects.filter(
            user=user,
            key=data["token"],
            created_at__gte=timezone.now() - timedelta(hours=24),
        ).first()
        if not token:
            raise ValidationError("Токен недействителен или срок его действия истёк")
        user.is_active = True
        user.save(update_fields=("is_active",))
        user.confirmation_tokens.all().delete()
        return Response({"Status": True})


class LoginView(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()

    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        user = authenticate(
            request, username=data["email"].lower(), password=data["password"]
        )
        if user is None:
            raise AuthenticationFailed(
                "Проверьте email, пароль и подтверждение регистрации"
            )
        token, _ = Token.objects.get_or_create(user=user)
        return Response({"Status": True, "Token": token.key})


class ProfileView(APIView):
    def get(self, request):
        return Response(ProfileSerializer(request.user).data)

    @transaction.atomic
    def post(self, request):
        user = User.objects.select_for_update().get(pk=request.user.pk)
        serializer = ProfileSerializer(user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            serializer.save()
        except IntegrityError as error:
            raise ValidationError(
                {"email": "Этот email уже зарегистрирован"}
            ) from error
        return Response(serializer.data)


class ContactView(APIView):
    permission_classes = (IsBuyer,)

    def get(self, request):
        return Response(
            ContactSerializer(
                request.user.contacts.all().order_by("pk"), many=True
            ).data
        )

    def post(self, request):
        return self.save_contact(request, editing=False)

    def put(self, request):
        return self.save_contact(request, editing=True)

    @transaction.atomic
    def save_contact(self, request, *, editing):
        user = User.objects.select_for_update().get(pk=request.user.pk)
        address = None
        if editing:
            pk = serializers.IntegerField(min_value=1).run_validation(
                request.data.get("id")
            )
            address = get_object_or_404(Contact, pk=pk, user=user)
        address_data = {
            key: value
            for key, value in request.data.items()
            if key in ContactSerializer.Meta.fields and key != "id"
        }
        profile_data = {
            key: value
            for key, value in request.data.items()
            if key in {"first_name", "last_name", "middle_name", "email", "phone"}
        }
        serializer = ContactSerializer(address, data=address_data, partial=editing)
        profile = ProfileSerializer(user, data=profile_data, partial=True)
        serializer.is_valid(raise_exception=True)
        profile.is_valid(raise_exception=True)
        try:
            serializer.save(user=user)
            profile.save()
        except ModelValidationError as error:
            raise ValidationError(error.messages) from error
        except IntegrityError as error:
            raise ValidationError(
                "Не удалось сохранить контакт: email уже используется"
            ) from error
        return Response(serializer.data, status=200 if editing else 201)

    @transaction.atomic
    def delete(self, request):
        User.objects.select_for_update().get(pk=request.user.pk)
        ids = parse_ids(request.data.get("items"))
        contacts = request.user.contacts.filter(pk__in=ids)
        if contacts.count() != len(ids):
            raise ValidationError("Адрес не найден в ваших контактах")
        contacts.delete()
        return Response({"Status": True, "deleted": len(ids)})


def available_offers():
    return (
        ProductInfo.objects.filter(shop__state=True, quantity__gt=0)
        .select_related("product__category", "shop")
        .prefetch_related("product_parameters__parameter")
        .order_by("pk")
    )


class CategoriesView(APIView):
    permission_classes = (AllowAny,)

    def get(self, request):
        return Response(CategorySerializer(Category.objects.all(), many=True).data)


class ShopsView(APIView):
    permission_classes = (AllowAny,)

    def get(self, request):
        return Response(ShopSerializer(Shop.objects.filter(state=True), many=True).data)


class ProductsView(APIView):
    permission_classes = (AllowAny,)

    def get(self, request):
        offers = available_offers()
        for parameter, field in (
            ("shop_id", "shop_id"),
            ("category_id", "product__category_id"),
        ):
            if parameter in request.query_params:
                value = serializers.IntegerField(min_value=1).run_validation(
                    request.query_params[parameter]
                )
                offers = offers.filter(**{field: value})
        search = request.query_params.get("search", "").strip()
        if search:
            offers = offers.filter(
                Q(name__icontains=search)
                | Q(model__icontains=search)
                | Q(product__description__icontains=search)
                | Q(product_parameters__value__icontains=search)
            ).distinct()
        return Response(OfferSerializer(offers, many=True).data)


class ProductDetailView(APIView):
    permission_classes = (AllowAny,)

    def get(self, request, pk):
        return Response(
            OfferSerializer(get_object_or_404(available_offers(), pk=pk)).data
        )


def order_queryset():
    return Order.objects.select_related("user", "contact").prefetch_related(
        Prefetch(
            "items",
            queryset=OrderItem.objects.select_related("product_info__shop").order_by(
                "pk"
            ),
        )
    )


class BasketView(APIView):
    permission_classes = (IsBuyer,)

    def get(self, request):
        with transaction.atomic():
            User.objects.select_for_update().get(pk=request.user.pk)
            basket, _ = Order.objects.get_or_create(
                user=request.user, status=Order.Status.BASKET
            )
        return Response(OrderSerializer(order_queryset().get(pk=basket.pk)).data)

    def post(self, request):
        basket = change_basket(request.user, parse_items(request.data.get("items")))
        return Response(OrderSerializer(order_queryset().get(pk=basket.pk)).data)

    def put(self, request):
        basket = change_basket(
            request.user,
            parse_items(request.data.get("items"), editing=True),
            editing=True,
        )
        return Response(OrderSerializer(order_queryset().get(pk=basket.pk)).data)

    def delete(self, request):
        return Response(
            {
                "Status": True,
                "deleted": delete_basket_items(
                    request.user, parse_ids(request.data.get("items"))
                ),
            }
        )


class OrdersView(APIView):
    permission_classes = (IsBuyer,)

    def get(self, request):
        return Response(
            OrderSerializer(
                order_queryset()
                .filter(user=request.user)
                .exclude(status=Order.Status.BASKET),
                many=True,
            ).data
        )

    def post(self, request):
        serializer = CheckoutSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        order = checkout(request.user, data["id"], data["contact"])
        return Response(
            OrderSerializer(order_queryset().get(pk=order.pk)).data, status=201
        )


class OrderDetailView(APIView):
    def get_permissions(self):
        return [IsAdminUser()] if self.request.method == "PUT" else [IsBuyer()]

    def get(self, request, pk):
        orders = order_queryset().exclude(status=Order.Status.BASKET)
        if not request.user.is_staff:
            orders = orders.filter(user=request.user)
        return Response(OrderSerializer(get_object_or_404(orders, pk=pk)).data)

    def put(self, request, pk):
        serializer = StatusSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        order = change_order_status(pk, serializer.validated_data["status"])
        return Response(OrderSerializer(order_queryset().get(pk=order.pk)).data)


class PartnerUpdateView(APIView):
    permission_classes = (IsSupplier,)

    def post(self, request):
        serializer = ImportSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if "url" in data:
            content, url = download_price_list(data["url"])
            filename = ""
        else:
            content = data["file"].read()
            filename = data["file"].name
            url = ""
        with transaction.atomic():
            result = import_price_list(
                request.user, load_price_list(content), filename=filename
            )
            Shop.objects.filter(user=request.user).update(url=url, filename=filename)
        return Response({"Status": True, **result})


class PartnerStateView(APIView):
    permission_classes = (IsSupplier,)

    def get(self, request):
        return Response(ShopSerializer(get_object_or_404(Shop, user=request.user)).data)

    @transaction.atomic
    def post(self, request):
        serializer = ShopStateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        shop = get_object_or_404(Shop.objects.select_for_update(), user=request.user)
        shop.state = serializer.validated_data["state"]
        shop.save(update_fields=("state",))
        return Response(ShopSerializer(shop).data)


class PartnerOrdersView(APIView):
    permission_classes = (IsSupplier,)

    def get(self, request):
        shop = get_object_or_404(Shop, user=request.user)
        orders = (
            order_queryset()
            .filter(items__product_info__shop=shop)
            .exclude(status=Order.Status.BASKET)
            .distinct()
        )
        return Response(OrderSerializer(orders, many=True, context={"shop": shop}).data)
