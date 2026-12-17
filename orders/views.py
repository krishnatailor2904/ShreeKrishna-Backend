
import uuid

from django.db import transaction
from django.http import HttpResponse

from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from products.models import Product
from .models import Order, OrderItem
from .serializers import CreateOrderSerializer, OrderSerializer
from .utils import generate_upi_qr_png, notify_admin_new_order


@api_view(["POST"])
@permission_classes([AllowAny])
def create_order_view(request):
    serializer = CreateOrderSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data

    product_ids = [i["product_id"] for i in data["items"]]

    products = {
        p.id: p
        for p in Product.objects.filter(
            id__in=product_ids,
            is_active=True
        ).select_related("category")
    }

    # Calculate total using trusted database prices
    total = sum(
        products[i["product_id"]].price * i["quantity"]
        for i in data["items"]
    )

    payment_method = data.get("payment_method", "upi")

    # Server-side safety check: Name Plates cannot use COD
    has_nameplate = any(
        (
            "name-plates" in (product.category.slug or "").lower()
            or "nameplate" in (product.category.slug or "").lower()
            or "name plate" in (product.category.name or "").lower()
            or "nameplate" in (product.category.name or "").lower()
        )
        for product in products.values()
    )

    if has_nameplate and payment_method == "cod":
        return Response(
            {
                "detail": "Name Plate orders require full online payment. COD is not available."
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    is_guest = not request.user.is_authenticated

    # COD orders are directly confirmed.
    # Online orders wait for payment proof and admin verification.
    initial_payment_status = (
        "cod_pending" if payment_method == "cod" else "pending"
    )

    initial_order_status = (
        "confirmed" if payment_method == "cod" else "pending"
    )

    with transaction.atomic():
        order = Order.objects.create(
            user=None if is_guest else request.user,
            guest_token=uuid.uuid4().hex if is_guest else "",
            full_name=data["full_name"],
            phone=data["phone"],
            address_line=data["address_line"],
            city=data["city"],
            state=data["state"],
            pincode=data["pincode"],
            total_amount=total,
            payment_method=payment_method,
            payment_status=initial_payment_status,
            order_status=initial_order_status,
            upi_ref_note="ORDER",
        )

        order.upi_ref_note = f"SK-ORDER-{order.id}"
        order.save(update_fields=["upi_ref_note"])

        for item in data["items"]:
            product = products[item["product_id"]]

            OrderItem.objects.create(
                order=order,
                product=product,
                product_name=product.name,
                price=product.price,
                quantity=item["quantity"],
                custom_name=item.get("custom_name", ""),
                custom_subtitle=item.get("custom_subtitle", ""),
            )

    # Notify admin after order creation
    try:
        notify_admin_new_order(order)
    except Exception:
        pass

    return Response(
        OrderSerializer(
            order,
            context={"request": request}
        ).data,
        status=status.HTTP_201_CREATED
    )


def _get_order_for_request(request, pk):
    """Allow only the owning user or guest with matching token."""

    try:
        order = Order.objects.get(pk=pk)
    except Order.DoesNotExist:
        return None

    if request.user.is_authenticated:
        if order.user_id == request.user.id:
            return order
        return None

    token = (
        request.data.get("guest_token")
        or request.GET.get("guest_token")
    )

    if order.guest_token and token == order.guest_token:
        return order

    return None


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def my_orders_view(request):
    orders = Order.objects.filter(user=request.user)

    return Response(
        OrderSerializer(
            orders,
            many=True,
            context={"request": request}
        ).data
    )


@api_view(["POST"])
@permission_classes([AllowAny])
def guest_orders_view(request):
    """Return guest orders only when both ID and secret token match."""

    entries = request.data.get("orders") or []

    if not isinstance(entries, list):
        return Response([])

    matched = []

    for entry in entries[:50]:
        if not isinstance(entry, dict):
            continue

        try:
            order = Order.objects.get(pk=int(entry.get("id")))
        except (Order.DoesNotExist, TypeError, ValueError):
            continue

        token = entry.get("token")

        if order.guest_token and token == order.guest_token:
            matched.append(order)

    matched.sort(key=lambda o: o.created_at, reverse=True)

    return Response(
        OrderSerializer(
            matched,
            many=True,
            context={"request": request}
        ).data
    )


@api_view(["GET"])
@permission_classes([AllowAny])
def order_detail_view(request, pk):
    order = _get_order_for_request(request, pk)

    if order is None:
        return Response({"detail": "Not found."}, status=404)

    return Response(
        OrderSerializer(
            order,
            context={"request": request}
        ).data
    )


@api_view(["POST"])
@permission_classes([AllowAny])
def mark_paid_view(request, pk):
    """Customer submits UPI payment proof for admin verification."""

    order = _get_order_for_request(request, pk)

    if order is None:
        return Response({"detail": "Not found."}, status=404)

    # COD orders must never enter online payment verification.
    if order.payment_method == "cod":
        return Response(
            {"detail": "This is a Cash on Delivery order. Online payment proof is not required."},
            status=status.HTTP_400_BAD_REQUEST
        )

    if order.payment_status in ("verified", "rejected"):
        return Response(
            {"detail": "This order cannot accept payment proof in its current status."},
            status=status.HTTP_400_BAD_REQUEST
        )

    if "payment_screenshot" in request.FILES:
        order.payment_screenshot = request.FILES["payment_screenshot"]

    order.payment_status = "awaiting_verification"
    order.save()

    return Response(
        OrderSerializer(
            order,
            context={"request": request}
        ).data
    )


@api_view(["GET"])
@permission_classes([AllowAny])
def upi_qr_view(request):
    """Return the existing static UPI QR for the requested order amount."""

    try:
        amount = float(request.GET.get("amount", "0"))
    except (ValueError, TypeError):
        amount = 0

    note = request.GET.get("note", "Shree Krishnaa Order")

    png_bytes = generate_upi_qr_png(amount, note)

    return HttpResponse(
        png_bytes,
        content_type="image/png"
    )
