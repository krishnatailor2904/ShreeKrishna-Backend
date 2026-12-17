
from rest_framework import serializers
from products.models import Product
from .models import Order, OrderItem


class OrderItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = OrderItem
        fields = [
            "id",
            "product",
            "product_name",
            "price",
            "quantity",
            "custom_name",
            "custom_subtitle",
        ]


class OrderItemInputSerializer(serializers.Serializer):
    product_id = serializers.IntegerField()
    quantity = serializers.IntegerField(min_value=1)

    custom_name = serializers.CharField(
        max_length=100,
        required=False,
        allow_blank=True,
        default="",
    )

    custom_subtitle = serializers.CharField(
        max_length=100,
        required=False,
        allow_blank=True,
        default="",
    )


class OrderSerializer(serializers.ModelSerializer):
    items = OrderItemSerializer(many=True, read_only=True)

    class Meta:
        model = Order
        fields = [
            "id",
            "full_name",
            "phone",
            "address_line",
            "city",
            "state",
            "pincode",
            "total_amount",
            "payment_method",
            "payment_status",
            "order_status",
            "payment_screenshot",
            "upi_ref_note",
            "created_at",
            "items",
            "guest_token",
        ]

        read_only_fields = [
            "total_amount",
            "payment_status",
            "order_status",
            "created_at",
            "guest_token",
        ]


class CreateOrderSerializer(serializers.Serializer):
    PAYMENT_METHODS = ["upi", "cod"]

    full_name = serializers.CharField(max_length=150)
    phone = serializers.CharField(max_length=15)
    address_line = serializers.CharField(max_length=255)
    city = serializers.CharField(max_length=100)
    state = serializers.CharField(max_length=100)
    pincode = serializers.CharField(max_length=10)

    payment_method = serializers.ChoiceField(
        choices=PAYMENT_METHODS,
        default="upi",
    )

    items = OrderItemInputSerializer(many=True)

    def validate_items(self, items):
        if not items:
            raise serializers.ValidationError("Cart is empty.")

        product_ids = [item["product_id"] for item in items]

        products = Product.objects.filter(
            id__in=product_ids,
            is_active=True,
        ).select_related("category")

        product_map = {product.id: product for product in products}

        for item in items:
            product = product_map.get(item["product_id"])

            if not product:
                raise serializers.ValidationError(
                    f"Product {item['product_id']} not found."
                )

            slug = (product.category.slug or "").lower()
            category_name = (product.category.name or "").lower()

            is_nameplate = (
                "name-plates" in slug
                or "nameplate" in slug
                or "name plate" in category_name
                or "nameplate" in category_name
            )

            if is_nameplate and not item.get("custom_name", "").strip():
                raise serializers.ValidationError(
                    f"Please provide engraving name for {product.name}."
                )

            if not is_nameplate and (
                item.get("custom_name", "").strip()
                or item.get("custom_subtitle", "").strip()
            ):
                raise serializers.ValidationError(
                    f"Customization is not available for {product.name}."
                )

        self.context["products"] = product_map
        return items

    def validate(self, attrs):
        products = self.context.get("products", {})

        has_nameplate = any(
            (
                "name-plates" in (product.category.slug or "").lower()
                or "nameplate" in (product.category.slug or "").lower()
                or "name plate" in (product.category.name or "").lower()
                or "nameplate" in (product.category.name or "").lower()
            )
            for product in products.values()
        )

        if has_nameplate and attrs["payment_method"] != "upi":
            raise serializers.ValidationError({
                "payment_method": (
                    "Name Plate orders require full online payment. "
                    "Cash on Delivery is not available."
                )
            })

        return attrs
