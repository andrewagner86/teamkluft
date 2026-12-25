"""Sammelbestellungen für Admins: anlegen, Status steuern, Stand ansehen."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from orders.forms import OrderRoundForm, PickupSlotFormSet
from orders.models import Order, OrderItem, OrderRound
from orders.services import cash_summary, transition_round

from . import reports

from .decorators import admin_required

Status = Order.Status


@admin_required
def rounds(request):
    # Mit Count (GROUP BY) gilt Meta.ordering nicht – die Reihenfolge also ausdrücklich angeben
    items = OrderRound.objects.annotate(
        submitted_count=Count("orders", filter=Q(orders__status=Status.SUBMITTED))
    ).order_by(*OrderRound._meta.ordering)
    return render(request, "backoffice/orders/rounds.html", {"rounds": items})


@admin_required
def round_edit(request, pk=None):
    order_round = get_object_or_404(OrderRound.objects, pk=pk) if pk else None
    form = OrderRoundForm(request.POST or None, instance=order_round)
    formset = PickupSlotFormSet(request.POST or None, instance=order_round, prefix="pickup")
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        with transaction.atomic():
            order_round = form.save()
            formset.instance = order_round
            formset.save()
        messages.success(request, f"Sammelbestellung „{order_round}“ gespeichert.")
        return redirect("backoffice:round_detail", pk=order_round.pk)
    return render(
        request, "backoffice/orders/round_form.html", {"form": form, "formset": formset, "order_round": order_round}
    )


@require_POST
@admin_required
def round_action(request, pk, action):
    order_round = get_object_or_404(OrderRound.objects, pk=pk)
    if action not in OrderRound.TRANSITIONS:
        messages.error(request, "Unbekannte Aktion.")
        return redirect("backoffice:round_detail", pk=pk)
    try:
        transition_round(order_round, action)
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, f"Status: {order_round.get_status_display()}.")
    return redirect("backoffice:round_detail", pk=pk)


@require_POST
@admin_required
def round_delete(request, pk):
    order_round = get_object_or_404(OrderRound.objects, pk=pk)
    if order_round.status != OrderRound.Status.DRAFT or order_round.orders.exists():
        messages.error(request, "Nur Entwürfe ohne Bestellungen können gelöscht werden.")
        return redirect("backoffice:round_detail", pk=pk)
    order_round.delete()
    messages.success(request, f"„{order_round}“ wurde gelöscht.")
    return redirect("backoffice:rounds")


@admin_required
def round_detail(request, pk):
    order_round = get_object_or_404(OrderRound.objects, pk=pk)
    orders = (
        order_round.orders.select_related("user")
        .prefetch_related("items")
        .annotate(position_count=Count("items"))
        .order_by("user__last_name", "user__first_name")
    )
    counts = {status: 0 for status in Status.values}
    for order in orders:
        if order.position_count or order.status != Status.DRAFT:
            counts[order.status] += 1
    submitted = [o for o in orders if o.status == Status.SUBMITTED]
    summary = (
        OrderItem.objects.filter(order__order_round=order_round, order__status=Status.SUBMITTED)
        .values("product_name", "variant_label", "supplier_sku")
        .annotate(quantity=Sum("quantity"))
        .order_by("product_name", "variant_label")
    )
    context = {
        "order_round": order_round,
        "submitted_orders": submitted,
        "counts": counts,
        "cash": cash_summary(submitted),
        "summary": summary,
        "actions": order_round.available_actions(),
        "products": order_round.products.all(),
        "pickup_slots": order_round.pickup_slots.all(),
        "reports": reports.REPORTS,
    }
    return render(request, "backoffice/orders/round_detail.html", context)

