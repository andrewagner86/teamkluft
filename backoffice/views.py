from django.contrib import messages
from django.db.models import Count
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.emails import send_tenant_mail
from accounts.forms import GrantAccessForm, InviteCodeForm
from accounts.models import InviteCode, Membership, User

from .decorators import tenant_admin_required

Status = Membership.Status
Role = Membership.Role

# Aktionen, die ein Admin am eigenen Zugang nicht ausführen darf (er würde sich aussperren).
SELF_FORBIDDEN = {"block", "reject", "make_customer"}

ACTION_MESSAGES = {
    "approve": "{user} wurde freigeschaltet.",
    "reject": "Die Registrierung von {user} wurde abgelehnt.",
    "block": "{user} wurde gesperrt.",
    "unblock": "{user} wurde entsperrt.",
    "make_admin": "{user} ist jetzt Mandanten-Admin.",
    "make_customer": "{user} ist jetzt Besteller.",
}


@tenant_admin_required
def index(request):
    return redirect("backoffice:members")


@tenant_admin_required
def members(request):
    tenant_members = Membership.objects.filter(tenant=request.tenant).select_related("user", "invite_code")
    # order_by() leert die Standardsortierung, sonst würde nach ihr mitgruppiert.
    counts = dict(tenant_members.order_by().values_list("status").annotate(n=Count("id")))

    status = request.GET.get("status")
    if status not in {*Status.values, "all"}:
        status = Status.PENDING if counts.get(Status.PENDING) else Status.ACTIVE
    shown = tenant_members if status == "all" else tenant_members.filter(status=status)
    shown = shown.order_by("-created_at") if status == Status.PENDING else shown.order_by("user__last_name", "user__first_name")

    tabs = [(value, label, counts.get(value, 0)) for value, label in Status.choices]
    return render(
        request,
        "backoffice/members.html",
        {"memberships": shown, "status": status, "tabs": tabs, "total": sum(counts.values())},
    )


@require_POST
@tenant_admin_required
def member_action(request, pk, action):
    membership = get_object_or_404(Membership.objects.select_related("user"), pk=pk, tenant=request.tenant)
    back = request.POST.get("next") or reverse("backoffice:members")

    if action not in ACTION_MESSAGES:
        raise Http404
    if membership.pk == request.membership.pk and action in SELF_FORBIDDEN:
        messages.error(request, "Diese Aktion kannst du nicht für deinen eigenen Zugang ausführen.")
        return redirect(back)

    if action in Membership.TRANSITIONS:
        if not membership.can(action):
            messages.error(request, "Diese Aktion ist im aktuellen Status nicht möglich.")
            return redirect(back)
        membership.transition(action, by=request.user)
        if action == "approve":
            send_tenant_mail(request, "access_approved", [membership.user.email], {"user": membership.user})
        elif action == "reject":
            send_tenant_mail(request, "access_rejected", [membership.user.email], {"user": membership.user})
    else:
        membership.role = Role.ADMIN if action == "make_admin" else Role.CUSTOMER
        membership.save(update_fields=["role"])

    messages.success(request, ACTION_MESSAGES[action].format(user=membership.user))
    return redirect(back)


@tenant_admin_required
def grant_access(request):
    """Ein bestehendes Konto (z. B. von einem anderen Mandanten) für diesen Mandanten berechtigen."""
    form = GrantAccessForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = User.objects.filter(email__iexact=form.cleaned_data["email"]).first()
        if user is None:
            form.add_error("email", "Zu dieser E-Mail-Adresse gibt es kein Konto. Die Person kann sich selbst registrieren.")
        else:
            membership, created = Membership.objects.get_or_create(user=user, tenant=request.tenant)
            if not created and membership.is_active:
                form.add_error("email", "Dieses Konto hat bereits einen aktiven Zugang.")
            elif not created and membership.status == Status.BLOCKED:
                form.add_error("email", "Dieser Zugang ist gesperrt. Entsperre ihn in der Liste.")
            else:
                membership.role = form.cleaned_data["role"]
                membership.save(update_fields=["role"])
                membership.transition("approve", by=request.user)
                send_tenant_mail(request, "access_granted", [user.email], {"user": user})
                messages.success(request, f"{user} hat jetzt Zugang zu {request.tenant.name}.")
                return redirect("backoffice:members")
    return render(request, "backoffice/grant_access.html", {"form": form})


# --- Einladungscodes -------------------------------------------------------------


@tenant_admin_required
def invites(request, pk=None):
    """Liste der Einladungscodes, daneben das Formular zum Anlegen oder Bearbeiten."""
    codes = InviteCode.objects.filter(tenant=request.tenant).annotate(use_count=Count("memberships"))
    editing = get_object_or_404(codes, pk=pk) if pk else None
    form = InviteCodeForm(request.POST or None, instance=editing, tenant=request.tenant)
    if request.method == "POST" and form.is_valid():
        if editing is None:
            form.instance.created_by = request.user
        invite = form.save()
        messages.success(request, f"Einladungscode {invite.code} wurde gespeichert.")
        return redirect("backoffice:invites")

    register_url = request.build_absolute_uri(reverse("register"))
    for code in codes:
        code.link = f"{register_url}?code={code.code}"
    return render(
        request,
        "backoffice/invites.html",
        {"codes": codes, "form": form, "editing": editing, "registration_open": request.tenant.registration_open},
    )


@require_POST
@tenant_admin_required
def invite_delete(request, pk):
    invite = get_object_or_404(
        InviteCode.objects.annotate(use_count=Count("memberships")), pk=pk, tenant=request.tenant
    )
    if invite.use_count:
        messages.error(request, "Mit diesem Code haben sich schon Personen registriert. Deaktiviere ihn stattdessen.")
    else:
        invite.delete()
        messages.success(request, f"Einladungscode {invite.code} wurde gelöscht.")
    return redirect("backoffice:invites")
