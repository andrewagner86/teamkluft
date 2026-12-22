from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.forms import UserChangeForm, UserCreationForm
from django.utils import timezone

from .models import InviteCode, ThrottleEvent, User


class ShopUserCreationForm(UserCreationForm):
    class Meta:
        model = User
        fields = ["email", "role"]


class ShopUserChangeForm(UserChangeForm):
    class Meta:
        model = User
        fields = "__all__"


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    form = ShopUserChangeForm
    add_form = ShopUserCreationForm
    ordering = ["email"]
    list_display = ["email", "first_name", "last_name", "role", "status", "is_staff", "email_verified_at"]
    list_filter = ["role", "status", "is_staff", "is_active"]
    search_fields = ["email", "first_name", "last_name"]
    readonly_fields = ["date_joined", "last_login", "decided_at", "decided_by", "invite_code"]
    fieldsets = [
        (None, {"fields": ["email", "password"]}),
        ("Person", {"fields": ["first_name", "last_name"]}),
        ("Shop", {"fields": ["role", "status", "invite_code", "decided_at", "decided_by"]}),
        ("Status", {"fields": ["is_active", "email_verified_at", "date_joined", "last_login"]}),
        ("Systemrechte", {"fields": ["is_staff", "is_superuser", "groups", "user_permissions"]}),
    ]
    add_fieldsets = [(None, {"classes": ["wide"], "fields": ["email", "password1", "password2", "role"]})]

    def save_model(self, request, obj, form, change):
        # In der Systemverwaltung angelegte Konten gelten als bestätigt und freigeschaltet.
        if not change:
            if obj.email_verified_at is None:
                obj.email_verified_at = timezone.now()
            obj.status = User.Status.ACTIVE
            obj.decided_at, obj.decided_by = timezone.now(), request.user
        super().save_model(request, obj, form, change)


@admin.register(InviteCode)
class InviteCodeAdmin(admin.ModelAdmin):
    list_display = ["code", "label", "valid_until", "is_active", "created_at"]
    list_filter = ["is_active"]
    search_fields = ["code", "label"]
    readonly_fields = ["created_at", "created_by"]


@admin.register(ThrottleEvent)
class ThrottleEventAdmin(admin.ModelAdmin):
    """Gezählte Fehlversuche. Löschen hebt eine Sperre sofort auf (z. B. Suche nach der E-Mail)."""

    list_display = ["scope", "key", "created_at"]
    list_filter = ["scope"]
    search_fields = ["key"]
    readonly_fields = ["scope", "key", "created_at"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
