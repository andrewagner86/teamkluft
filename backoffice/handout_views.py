"""Auswertungen, Abholtermine, Ausgabe und Korrekturen für Mandanten-Admins."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from accounts.emails import send_tenant_mail
from orders import services
from orders.forms import OrderItemCorrectionForm, OrderNoteForm
from orders.models import Order, OrderItem, OrderRound

from . import reports
from .decorators import tenant_admin_required


def _round(pk):
    return get_object_or_404(OrderRound.objects, pk=pk)


def _order(pk):
    return get_object_or_404(
        Order.objects.select_related("order_round", "user").prefetch_related("items__personalizations"), pk=pk
    )


def _error(request, error):
    messages.error(request, " ".join(error.messages))


def _redirect_back(request, fallback):
    target = request.POST.get("next", "")
    if url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(target)
    return redirect(fallback)


# --- Auswertungen ----------------------------------------------------------


@tenant_admin_required
def report(request, pk, report, fmt):
    if report not in reports.REPORTS or fmt not in reports.FORMATS:
        raise Http404
    order_round = _round(pk)
    data = reports.build(report, order_round)
    response = HttpResponse(reports.render(data, fmt), content_type=reports.FORMATS[fmt])
    disposition = "inline" if fmt == "pdf" else "attachment"
    response["Content-Disposition"] = f'{disposition}; filename="{data.filename(report, fmt)}"'
    return response


# --- Abholtermine bekanntgeben ---------------------------------------------


@require_POST
@tenant_admin_required
def announce_pickup(request, pk):
    order_round = _round(pk)
    slots = list(order_round.pickup_slots.all())
    if not slots:
        messages.error(request, "Bitte zuerst Abholtermine eintragen.")
        return redirect("backoffice:round_detail", pk=pk)
    orders = order_round.submitted_orders().select_related("user").prefetch_related("items__personalizations")
    sent = 0
    for order in orders:
        if order.is_picked_up:
            continue
        send_tenant_mail(
            request,
            "pickup_announcement",
            [order.user.email],
            {
                "order": order,
                "user": order.user,
                "slots": slots,
                "order_url": request.build_absolute_uri(reverse("order_detail", args=[order.pk])),
            },
        )
        sent += 1
    order_round.pickup_announced_at = timezone.now()
    order_round.save(update_fields=["pickup_announced_at"])
    messages.success(request, f"Abholtermine an {sent} Besteller verschickt.")
    return redirect("backoffice:round_detail", pk=pk)


# --- Ausgabe ---------------------------------------------------------------


@tenant_admin_required
def handout(request, pk):
    """Ausgabe-Ansicht fürs Handy: suchen, „bezahlt und abgeholt“ antippen, Kasse im Blick."""
    order_round = _round(pk)
    orders = list(
        order_round.submitted_orders()
        .select_related("user")
        .prefetch_related("items__personalizations")
        .order_by("user__last_name", "user__first_name", "user__email")
    )
    summary = services.cash_summary(orders)
    query = request.GET.get("q", "").strip()
    show = request.GET.get("show", "open")
    if query:
        needle = query.casefold()
        orders = [
            o for o in orders
            if needle in o.customer_name.casefold()
            or needle in o.user.email.casefold()
            or any(needle in (i.recipient or "").casefold() for i in o.items.all())
            or str(o.pk) == query
        ]
    done = [o for o in orders if o.is_paid and o.is_picked_up and not o.open_amount]
    pending = [o for o in orders if o not in done]
    visible = {"open": pending, "done": done}.get(show, orders)
    context = {
        "order_round": order_round,
        "orders": visible,
        "summary": summary,
        "query": query,
        "show": show,
        "open_count": len(pending),
        "done_count": len(done),
        "all_count": len(orders),
        "next_url": request.get_full_path(),
    }
    return render(request, "backoffice/orders/handout.html", context)


HANDOUT_ACTIONS = {
    "hand_out": (lambda order, user: services.hand_out(order, user), "Bezahlt und abgeholt: {name}."),
    "paid": (lambda order, user: services.set_paid(order, user, True), "Bezahlt: {name}."),
    "unpaid": (lambda order, user: services.set_paid(order, user, False), "Zahlung zurückgenommen: {name}."),
    "picked_up": (lambda order, user: services.set_picked_up(order, user, True), "Abgeholt: {name}."),
    "not_picked_up": (lambda order, user: services.set_picked_up(order, user, False), "Abholung zurückgenommen: {name}."),
    "settle": (lambda order, user: services.settle_difference(order, user), "Differenz verbucht: {name}."),
}


@require_POST
@tenant_admin_required
def handout_action(request, pk, action):
    if action not in HANDOUT_ACTIONS:
        raise Http404
    order = _order(pk)
    func, message = HANDOUT_ACTIONS[action]
    try:
        func(order, request.user)
    except ValidationError as error:
        _error(request, error)
    else:
        messages.success(request, message.format(name=order.customer_name))
    return _redirect_back(request, reverse("backoffice:order_detail", args=[pk]))


# --- Korrekturen -----------------------------------------------------------


@tenant_admin_required
def order_detail(request, pk):
    order = _order(pk)
    context = {
        "order": order,
        "note_form": OrderNoteForm(initial={"admin_note": order.admin_note}),
        "corrections_allowed": services.corrections_allowed(order),
        "status_actions": services.order_actions(order),
        "log_entries": order.log_entries.select_related("user")[:50],
        "next_url": request.get_full_path(),
    }
    return render(request, "backoffice/orders/order_detail.html", context)


@require_POST
@tenant_admin_required
def order_note(request, pk):
    order = _order(pk)
    form = OrderNoteForm(request.POST)
    if form.is_valid():
        order.admin_note = form.cleaned_data["admin_note"]
        order.save(update_fields=["admin_note", "updated_at"])
        messages.success(request, "Notiz gespeichert.")
    return redirect("backoffice:order_detail", pk=pk)


@require_POST
@tenant_admin_required
def order_status(request, pk, action):
    if action not in services.ORDER_ACTIONS:
        raise Http404
    order = _order(pk)
    try:
        services.change_order_status(order, request.user, action)
    except ValidationError as error:
        _error(request, error)
    else:
        messages.success(request, f"Status: {order.get_status_display()}.")
    return redirect("backoffice:order_detail", pk=pk)


def _item(order_pk, item_pk):
    order = _order(order_pk)
    item = get_object_or_404(OrderItem.objects.select_related("order"), pk=item_pk, order=order)
    return order, item


@tenant_admin_required
def item_edit(request, pk, item_pk):
    order, item = _item(pk, item_pk)
    if not services.corrections_allowed(order):
        messages.error(request, "Die Sammelbestellung ist abgeschlossen, Korrekturen sind nicht mehr möglich.")
        return redirect("backoffice:order_detail", pk=pk)
    form = OrderItemCorrectionForm(request.POST or None, instance=item)
    if request.method == "POST" and form.is_valid():
        changes = form.changes()
        if changes:
            form.save()
            services.log(order, request.user, f"Korrektur {item.product_name}: " + "; ".join(changes))
            if form.cleaned_data["notify"]:
                order = _order(pk)  # Positionen neu laden, damit die Summe stimmt
                send_tenant_mail(
                    request,
                    "order_corrected",
                    [order.user.email],
                    {
                        "order": order,
                        "user": order.user,
                        "item": item,
                        "changes": changes,
                        "order_url": request.build_absolute_uri(reverse("order_detail", args=[order.pk])),
                    },
                )
            messages.success(request, "Position korrigiert.")
        else:
            messages.info(request, "Keine Änderungen.")
        return redirect("backoffice:order_detail", pk=pk)
    return render(request, "backoffice/orders/item_form.html", {"order": order, "item": item, "form": form})


@require_POST
@tenant_admin_required
def item_delete(request, pk, item_pk):
    order, item = _item(pk, item_pk)
    try:
        services.delete_item(item, request.user)
    except ValidationError as error:
        _error(request, error)
    else:
        messages.success(request, f"Position „{item}“ entfernt.")
    return redirect("backoffice:order_detail", pk=pk)

