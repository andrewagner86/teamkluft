from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.decorators import member_required
from accounts.emails import send_tenant_mail
from catalog.models import Attribute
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

    try:
        item = services.add_to_cart(order_round, request.user, product, value_ids, personalization, quantity)
    except ValidationError as error:
        errors = error.message_dict if hasattr(error, "error_dict") else {"__all__": error.messages}
        return render_product(request, product, errors=errors, posted=request.POST, status=400)

    messages.success(request, f"„{item.product_name}“ liegt im Warenkorb. Vergiss nicht, die Bestellung abzuschicken.")
    return redirect("cart")


@member_required
def cart(request):
    order_round = services.current_round()
    order = services.get_cart(order_round, request.user) if order_round else None
    has_personalization = bool(order) and OrderItemPersonalization.objects.filter(item__order=order).exists()
    submitted = (
        order_round.submitted_orders().filter(user=request.user).prefetch_related("items").order_by("submitted_at")
        if order_round
        else []
    )
    return render(
        request,
        "orders/cart.html",
        {"order_round": order_round, "order": order, "has_personalization": has_personalization, "submitted": submitted},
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
    """Warenkorb-Positionen zurück zum Warenkorb, Positionen abgeschickter Bestellungen zur Bestellung."""
    if order.status == Order.Status.DRAFT and order.order_round.accepting_orders:
        return reverse("cart")
    return reverse("order_detail", args=[order.pk])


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
        item.save(update_fields=["quantity"])
        messages.success(request, "Position aktualisiert.")
    return redirect(_back_to(item.order))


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
    return redirect(_back_to(order))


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
    messages.success(
        request, f"Danke! Deine Bestellung Nr. {order.pk} ist abgeschickt. Du bekommst eine Bestätigung per E-Mail."
    )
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
    messages.success(request, f"Deine Bestellung Nr. {order.pk} wurde storniert.")
    return redirect("order_detail", pk=pk)


@member_required
def my_orders(request):
    # Warenkörbe stehen im Warenkorb, hier nur abgeschickte und stornierte Bestellungen
    orders = (
        Order.objects.filter(user=request.user)
        .exclude(status=Order.Status.DRAFT)
        .select_related("order_round")
        .prefetch_related("items")
        .order_by("-order_round__starts_at", "-submitted_at", "-pk")
    )
    return render(request, "orders/my_orders.html", {"orders": orders})


@member_required
def order_detail(request, pk):
    order = get_object_or_404(
        Order.objects.select_related("order_round").prefetch_related("items__personalizations", "order_round__pickup_slots"),
        pk=pk,
        user=request.user,
    )
    if order.status == Order.Status.DRAFT:
        return redirect("cart")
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
    png = services.personalization_png(personalization)
    if png is None:
        raise Http404
    response = HttpResponse(png, content_type="image/png")
    response["Cache-Control"] = "private, max-age=3600"
    return response
