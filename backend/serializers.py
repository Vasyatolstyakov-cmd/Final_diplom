from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as ModelValidationError
from django.db import transaction
from rest_framework import serializers
from rest_framework.authtoken.models import Token

from backend.emails import send_confirmation
from backend.models import (
    Category,
    Contact,
    Order,
    OrderItem,
    Product,
    ProductInfo,
    ProductParameter,
    Shop,
    User,
)


class ProfileSerializer(serializers.ModelSerializer):
    password = serializers.CharField(
        write_only=True, required=False, trim_whitespace=False
    )

    class Meta:
        model = User
        fields = (
            "id",
            "first_name",
            "last_name",
            "middle_name",
            "email",
            "company",
            "position",
            "phone",
            "type",
            "password",
        )
        read_only_fields = ("id", "type")

    def validate_email(self, value):
        value = value.lower()
        users = User.objects.filter(email__iexact=value)
        if self.instance:
            users = users.exclude(pk=self.instance.pk)
        if users.exists():
            raise serializers.ValidationError("Этот email уже зарегистрирован")
        return value

    def validate(self, data):
        if "password" in data:
            user = self.instance or User(
                **{
                    key: value
                    for key, value in data.items()
                    if key in {"email", "first_name", "last_name"}
                }
            )
            try:
                validate_password(data["password"], user)
            except ModelValidationError as error:
                raise serializers.ValidationError(
                    {"password": error.messages}
                ) from error
        return data

    @transaction.atomic
    def update(self, instance, validated_data):
        old_email = instance.email
        password = validated_data.pop("password", None)
        for key, value in validated_data.items():
            setattr(instance, key, value)
        if password:
            instance.set_password(password)
        changed_email = instance.email != old_email
        if changed_email:
            instance.is_active = False
        instance.save()
        if password or changed_email:
            Token.objects.filter(user=instance).delete()
        if changed_email:
            send_confirmation(instance)
        return instance


class RegistrationSerializer(ProfileSerializer):
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150)
    type = serializers.ChoiceField(choices=User.Type.choices, default=User.Type.BUYER)
    shop_name = serializers.CharField(max_length=120, required=False, write_only=True)

    class Meta(ProfileSerializer.Meta):
        fields = (*ProfileSerializer.Meta.fields, "shop_name")
        read_only_fields = ("id",)

    def validate(self, data):
        data = super().validate(data)
        if data["type"] == User.Type.SHOP:
            if not data.get("shop_name"):
                raise serializers.ValidationError(
                    {"shop_name": "Укажите название магазина"}
                )
            if Shop.objects.filter(name=data["shop_name"]).exists():
                raise serializers.ValidationError(
                    {"shop_name": "Название магазина уже используется"}
                )
        elif data.get("shop_name"):
            raise serializers.ValidationError(
                {"shop_name": "Магазин может создать только поставщик"}
            )
        return data

    def create(self, validated_data):
        shop_name = validated_data.pop("shop_name", None)
        user = User.objects.create_user(**validated_data)
        if shop_name:
            Shop.objects.create(user=user, name=shop_name)
        send_confirmation(user)
        return user


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(trim_whitespace=False)


class ConfirmationSerializer(serializers.Serializer):
    email = serializers.EmailField()
    token = serializers.CharField(max_length=64)


class ContactSerializer(serializers.ModelSerializer):
    class Meta:
        model = Contact
        fields = ("id", "city", "street", "house", "building", "structure", "apartment")
        read_only_fields = ("id",)


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ("id", "external_id", "name")


class ShopSerializer(serializers.ModelSerializer):
    class Meta:
        model = Shop
        fields = ("id", "name", "state")


class ProductSerializer(serializers.ModelSerializer):
    category = CategorySerializer()

    class Meta:
        model = Product
        fields = ("id", "name", "description", "category")


class ParameterSerializer(serializers.ModelSerializer):
    name = serializers.CharField(source="parameter.name")

    class Meta:
        model = ProductParameter
        fields = ("name", "value")


class OfferSerializer(serializers.ModelSerializer):
    product = ProductSerializer()
    shop = ShopSerializer()
    parameters = ParameterSerializer(source="product_parameters", many=True)

    class Meta:
        model = ProductInfo
        fields = (
            "id",
            "external_id",
            "product",
            "shop",
            "name",
            "model",
            "quantity",
            "price",
            "price_rrc",
            "parameters",
        )


class ItemSerializer(serializers.ModelSerializer):
    name = serializers.SerializerMethodField()
    shop = serializers.SerializerMethodField()
    total = serializers.DecimalField(max_digits=24, decimal_places=2)

    class Meta:
        model = OrderItem
        fields = ("id", "product_info", "name", "shop", "quantity", "price", "total")

    def get_name(self, item):
        return item.product_name or item.product_info.name

    def get_shop(self, item):
        return {
            "id": item.product_info.shop_id,
            "name": item.shop_name or item.product_info.shop.name,
        }


class OrderSerializer(serializers.ModelSerializer):
    items = serializers.SerializerMethodField()
    total = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = (
            "id",
            "dt",
            "status",
            "contact",
            "delivery_address",
            "contact_phone",
            "items",
            "total",
        )

    def visible_items(self, order):
        items = order.items.all()
        if "shop" in self.context:
            items = [
                item
                for item in items
                if item.product_info.shop_id == self.context["shop"].pk
            ]
        return items

    def get_items(self, order):
        return ItemSerializer(self.visible_items(order), many=True).data

    def get_total(self, order):
        return format(sum((item.total for item in self.visible_items(order)), 0), ".2f")


class BasketAddSerializer(serializers.Serializer):
    product_info = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=1, max_value=2**31 - 1)


class BasketEditSerializer(serializers.Serializer):
    id = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=1, max_value=2**31 - 1)


class CheckoutSerializer(serializers.Serializer):
    id = serializers.IntegerField(min_value=1)
    contact = serializers.IntegerField(min_value=1)


class StatusSerializer(serializers.Serializer):
    status = serializers.ChoiceField(
        choices=[value for value in Order.Status.values if value != Order.Status.BASKET]
    )


class ShopStateSerializer(serializers.Serializer):
    state = serializers.BooleanField()


class ImportSerializer(serializers.Serializer):
    url = serializers.URLField(max_length=2048, required=False)
    file = serializers.FileField(required=False)

    def validate(self, data):
        if bool(data.get("url")) == bool(data.get("file")):
            raise serializers.ValidationError("Укажите либо URL, либо файл прайса")
        if data.get("file") and data["file"].size > 2 * 1024 * 1024:
            raise serializers.ValidationError("Размер прайса превышает 2 МБ")
        return data
