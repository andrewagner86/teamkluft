from django.contrib import messages
from django.db.models import Count
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts import throttle
from accounts.emails import send_shop_mail, send_verification_mail
from accounts.forms import InviteCodeForm
from accounts.models import InviteCode, User
from shop.forms import ShopSettingsForm
from shop.models import ShopSettings

from .decorators import admin_required

Status = User.Status
Role = User.Role

# Aktionen, die ein Admin am eigenen Konto nicht ausführen darf (er würde sich aussperren).
SELF_FORBIDDEN = {"block", "reject", "make_customer"}

ACTION_MESSAGES = {
    "approve": "{user} wurde freigeschaltet.",
    "reject": "Die Registrierung von {user} wurde abgelehnt.",
    "block": "{user} wurde gesperrt.",
    "unblock": "{user} wurde entsperrt.",
    "make_admin": "{user} ist jetzt Admin.",
    "make_customer": "{user} ist jetzt Besteller.",
}
VERIFY_ACTIONS = {"resend_verification", "verify_email"}


@admin_required
def index(request):
    return redirect("backoffice:members")


@admin_required
def members(request):
    accounts = User.objects.select_related("invite_code", "decided_by")
    # order_by() leert die Standardsortierung, sonst würde nach ihr mitgruppiert.
    counts = dict(accounts.order_by().values_list("status").annotate(n=Count("id")))

    status = request.GET.get("status")
    if status not in {*Status.values, "all"}:
        status = Status.PENDING if counts.get(Status.PENDING) else Status.ACTIVE
    shown = accounts if status == "all" else accounts.filter(status=status)
    shown = shown.order_by("-date_joined") if status == Status.PENDING else shown.order_by("last_name", "first_name")

    tabs = [(value, label, counts.get(value, 0)) for value, label in Status.choices]
    return render(
        request,
        "backoffice/members.html",
        {"members": shown, "status": status, "tabs": tabs, "total": sum(counts.values())},
    )


def _verify_action(request, member, action):
    """Bestätigungslink erneut senden oder die Adresse von Hand bestätigen."""
    if not member.can_verify_by_admin:
        messages.error(request, "Diese Aktion ist nicht möglich: Die E-Mail-Adresse ist schon bestätigt oder der Zugang nicht mehr offen.")
    elif action == "verify_email":
        member.email_verified_at = timezone.now()
        member.save(update_fields=["email_verified_at"])
        hint = "Der Zugang wartet noch auf die Freischaltung." if member.status == Status.PENDING else "Die Anmeldung ist jetzt möglich."
        messages.success(request, f"Die E-Mail-Adresse von {member} ist bestätigt. {hint}")
    elif not throttle.check_and_hit([("mail_address", member.email)]):
        messages.error(request, f"An {member.email} gingen gerade schon mehrere E-Mails. Bitte versuche es in einer Stunde erneut.")
    else:
        try:
            send_verification_mail(request, member)
        except OSError:  # auch SMTPException: Mailserver nicht erreichbar oder lehnt ab
            messages.error(request, "Die E-Mail konnte nicht verschickt werden. Bitte die Einstellungen des Mailservers prüfen lassen.")
        else:
            messages.success(request, f"Der Bestätigungslink ging noch einmal an {member.email}.")


@require_POST
@admin_required
def member_action(request, pk, action):
    member = get_object_or_404(User, pk=pk)
    back = request.POST.get("next") or reverse("backoffice:members")

    if action in VERIFY_ACTIONS:
        _verify_action(request, member, action)
        return redirect(back)
    if action not in ACTION_MESSAGES:
        raise Http404
    if member.pk == request.user.pk and action in SELF_FORBIDDEN:
        messages.error(request, "Diese Aktion kannst du nicht für dein eigenes Konto ausführen.")
        return redirect(back)

    if action in User.TRANSITIONS:
        if not member.can(action):
            messages.error(request, "Diese Aktion ist im aktuellen Status nicht möglich.")
            return redirect(back)
        member.transition(action, by=request.user)
        if action == "approve":
            send_shop_mail(request, "access_approved", [member.email], {"user": member})
        elif action == "reject":
            send_shop_mail(request, "access_rejected", [member.email], {"user": member})
    else:
        member.role = Role.ADMIN if action == "make_admin" else Role.CUSTOMER
        member.save(update_fields=["role"])

    messages.success(request, ACTION_MESSAGES[action].format(user=member))
    return redirect(back)


# --- Einladungscodes -------------------------------------------------------------


@admin_required
def invites(request):
    # Mit Count (GROUP BY) gilt Meta.ordering nicht – die Reihenfolge also ausdrücklich angeben
    codes = InviteCode.objects.annotate(use_count=Count("users")).order_by(*InviteCode._meta.ordering)
    register_url = request.build_absolute_uri(reverse("register"))
    for code in codes:
        code.link = f"{register_url}?code={code.code}"
    return render(
        request,
        "backoffice/invites.html",
        {"codes": codes, "registration_open": ShopSettings.load().registration_open},
    )


@admin_required
def invite_edit(request, pk=None):
    invite = get_object_or_404(InviteCode.objects.annotate(use_count=Count("users")), pk=pk) if pk else None
    form = InviteCodeForm(request.POST or None, instance=invite)
    if request.method == "POST" and form.is_valid():
        if invite is None:
            form.instance.created_by = request.user
        saved = form.save()
        messages.success(request, f"Einladungscode {saved.code} wurde gespeichert.")
        return redirect("backoffice:invites")
    return render(request, "backoffice/invite_form.html", {"form": form, "invite": invite})


@require_POST
@admin_required
def invite_delete(request, pk):
    invite = get_object_or_404(InviteCode.objects.annotate(use_count=Count("users")), pk=pk)
    if invite.use_count:
        messages.error(request, "Mit diesem Code haben sich schon Personen registriert. Deaktiviere ihn stattdessen.")
        return redirect("backoffice:invite_edit", pk=pk)
    invite.delete()
    messages.success(request, f"Einladungscode {invite.code} wurde gelöscht.")
    return redirect("backoffice:invites")


# --- Einstellungen ---------------------------------------------------------------


@admin_required
def shop_settings(request):
    form = ShopSettingsForm(request.POST or None, request.FILES or None, instance=ShopSettings.load())
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Die Einstellungen wurden gespeichert.")
        return redirect("backoffice:settings")
    return render(request, "backoffice/settings.html", {"form": form})
