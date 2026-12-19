from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Count
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.decorators import member_required
from accounts.emails import send_tenant_mail
from catalog.models import Attribute
from catalog.personalization import render_preview
from catalog.services import preview_image_for
from catalog.views import render_product, shop_products

from . import services
from .models import Order, OrderItem, OrderItemPersonalization


def _parse_int(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


@require_POST
@member_required
def cart_add(request, product_pk):
    product = get_object_or_404(shop_products(), pk=product_pk)
    order_round = services.current_round()

    attribute_ids = Attribute.objects.filter(values__product_options__product=product).values_list("pk", flat=True).distinct()
    value_ids = [v for v in (_parse_int(request.POST.get(f"attr_{a}")) for a in attribute_ids) if v is not None]
    personalization = {
        field.pk: (request.POST.get(f"pers_{field.pk}", ""), request.POST.get(f"pers_{field.pk}_color", ""))
        for field in product.personalization_fields.all()
    }
    quantity = _parse_int(request.POST.get("quantity"), 0)
    recipient = request.POST.get("recipient", "")

    try:
        item = services.add_to_cart(order_round, request.user, product, value_ids, personalization, quantity, recipient)
    except ValidationError as error:
        errors = error.message_dict if hasattr(error, "error_dict") else {"__all__": error.messages}
        return render_product(request, product, errors=errors, posted=request.POST, status=400)

    order = item.order
    if order.status == Order.Status.SUBMITTED:
        messages.success(request, f"„{item.product_name}“ wurde deiner abgeschickten Bestellung hinzugefügt.")
    else:
        messages.success(request, f"„{item.product_name}“ liegt im Warenkorb. Vergiss nicht, die Bestellung abzuschicken.")
    return redirect("cart")


@member_required
def cart(request):
    order_round = services.current_round()
    order = services.get_order(order_round, request.user) if order_round else None
    has_personalization = bool(order) and OrderItemPersonalization.objects.filter(item__order=order).exists()
    return render(
        request,
        "orders/cart.html",
        {"order_round": order_round, "order": order, "has_personalization": has_personalization},
    )


def _own_order(request, pk):
    return get_object_or_404(Order.objects.select_related("order_round"), pk=pk, user=request.user)


def _own_item(request, pk):
    return get_object_or_404(
        OrderItem.objects.select_related("order__order_round"),
        pk=pk,
        order__user=request.user,
        order__tenant=request.tenant,
    )


def _back_to(order):
    return reverse("cart") if order.order_round.accepting_orders else reverse("order_detail", args=[order.pk])


@require_POST
@member_required
def item_update(request, pk):
    item = _own_item(request, pk)
    if not item.order.editable:
        messages.error(request, "Der Bestellschluss ist erreicht, Änderungen sind nicht mehr möglich.")
        return redirect(_back_to(item.order))
    quantity = _parse_int(request.POST.get("quantity"), 0)
    if not 1 <= quantity <= 20:
        messages.error(request, "Bitte eine Menge zwischen 1 und 20 angeben.")
    else:
        item.quantity = quantity
        item.recipient = request.POST.get("recipient", item.recipient).strip()[:100]
        item.save(update_fields=["quantity", "recipient"])
        messages.success(request, "Position aktualisiert.")
    return redirect("cart")


@require_POST
@member_required
def item_delete(request, pk):
    item = _own_item(request, pk)
    order = item.order
    if not order.editable:
        messages.error(request, "Der Bestellschluss ist erreicht, Änderungen sind nicht mehr möglich.")
        return redirect(_back_to(order))
    item.delete()
    if order.status == Order.Status.SUBMITTED and not order.items.exists():
        services.cancel(order)
        send_tenant_mail(request, "order_cancelled", [request.user.email], {"order": order, "user": request.user})
        messages.info(request, "Die letzte Position wurde entfernt, deine Bestellung ist damit storniert.")
    else:
        messages.success(request, "Position entfernt.")
    return redirect("cart")


@require_POST
@member_required
def order_submit(request, pk):
    order = _own_order(request, pk)
    has_personalization = OrderItemPersonalization.objects.filter(item__order=order).exists()
    if has_personalization and not request.POST.get("confirm_spelling"):
        messages.error(request, "Bitte bestätige, dass du die Schreibweise der Personalisierung geprüft hast.")
        return redirect("cart")
    order.comment = request.POST.get("comment", "").strip()[:2000]
    try:
        services.submit(order)
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
        return redirect("cart")
    send_tenant_mail(
        request,
        "order_submitted",
        [request.user.email],
        {"order": order, "user": request.user, "order_url": request.build_absolute_uri(reverse("order_detail", args=[order.pk]))},
    )
    messages.success(request, "Danke! Deine Bestellung ist abgeschickt. Du bekommst eine Bestätigung per E-Mail.")
    return redirect("order_detail", pk=order.pk)


@require_POST
@member_required
def order_cancel(request, pk):
    order = _own_order(request, pk)
    try:
        services.cancel(order)
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
        return redirect("order_detail", pk=pk)
    send_tenant_mail(request, "order_cancelled", [request.user.email], {"order": order, "user": request.user})
    messages.success(request, "Deine Bestellung wurde storniert.")
    return redirect("order_detail", pk=pk)


@member_required
def my_orders(request):
    # Leere Warenkörbe ausblenden
    orders = (
        Order.objects.filter(user=request.user)
        .annotate(position_count=Count("items"))
        .exclude(status=Order.Status.DRAFT, position_count=0)
        .select_related("order_round")
        .prefetch_related("items")
    )
    return render(request, "orders/my_orders.html", {"orders": orders})


@member_required
def order_detail(request, pk):
    order = get_object_or_404(
        Order.objects.select_related("order_round").prefetch_related("items__personalizations"), pk=pk, user=request.user
    )
    return render(request, "orders/order_detail.html", {"order": order})


@member_required
def personalization_preview(request, pk):
    """Vorschaubild einer personalisierten Position, für Besteller und Mandanten-Admins."""
    is_admin = request.membership.is_tenant_admin
    lookup = {"item__order__tenant": request.tenant}
    if not is_admin:
        lookup["item__order__user"] = request.user
    personalization = get_object_or_404(
        OrderItemPersonalization.objects.select_related("field__font", "item__variant", "item__product"), pk=pk, **lookup
    )
    if personalization.field is None:
        raise Http404
    item = personalization.item
    image = preview_image_for(item.product, item.variant.value_ids)
    png = render_preview(
        personalization.field, personalization.text, personalization.color_hex or "#000000", image.image.path if image else None
    )
    response = HttpResponse(png, content_type="image/png")
    response["Cache-Control"] = "private, max-age=3600"
    return response
