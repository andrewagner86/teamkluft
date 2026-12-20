from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.forms import UserChangeForm, UserCreationForm
from django.utils import timezone

from .models import InviteCode, Membership, ThrottleEvent, User


class MembershipInline(admin.TabularInline):
    """Zugänge auf der Seite eines Mandanten."""

    model = Membership
    fk_name = "tenant"
    extra = 0
    fields = ["user", "role", "status", "created_at"]
    readonly_fields = ["created_at"]
    autocomplete_fields = ["user"]


class UserInline(admin.TabularInline):
    """Zugänge auf der Seite eines Kontos: hier wird ein Konto für weitere Mandanten berechtigt."""

    model = Membership
    fk_name = "user"
    extra = 0
    fields = ["tenant", "role", "status", "created_at"]
    readonly_fields = ["created_at"]


class ShopUserCreationForm(UserCreationForm):
    class Meta:
        model = User
        fields = ["email"]


class ShopUserChangeForm(UserChangeForm):
    class Meta:
        model = User
        fields = "__all__"


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    form = ShopUserChangeForm
    add_form = ShopUserCreationForm
    ordering = ["email"]
    list_display = ["email", "first_name", "last_name", "is_staff", "is_active", "email_verified_at"]
    list_filter = ["is_staff", "is_active"]
    search_fields = ["email", "first_name", "last_name"]
    readonly_fields = ["date_joined", "last_login"]
    fieldsets = [
        (None, {"fields": ["email", "password"]}),
        ("Person", {"fields": ["first_name", "last_name"]}),
        ("Status", {"fields": ["is_active", "email_verified_at", "date_joined", "last_login"]}),
        ("Systemrechte", {"fields": ["is_staff", "is_superuser", "groups", "user_permissions"]}),
    ]
    add_fieldsets = [(None, {"classes": ["wide"], "fields": ["email", "password1", "password2"]})]
    inlines = [UserInline]

    def save_model(self, request, obj, form, change):
        # Vom Systemadmin angelegte Konten gelten als bestätigt.
        if not change and obj.email_verified_at is None:
            obj.email_verified_at = timezone.now()
        super().save_model(request, obj, form, change)


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ["user", "tenant", "role", "status", "created_at"]
    list_filter = ["tenant", "role", "status"]
    search_fields = ["user__email", "user__first_name", "user__last_name", "tenant__name"]
    autocomplete_fields = ["user"]


@admin.register(InviteCode)
class InviteCodeAdmin(admin.ModelAdmin):
    list_display = ["code", "tenant", "label", "valid_until", "is_active", "created_at"]
    list_filter = ["tenant", "is_active"]
    search_fields = ["code", "label", "tenant__name"]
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
