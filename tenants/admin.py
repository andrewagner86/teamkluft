from django.contrib import admin

from accounts.admin import MembershipInline

from .models import Tenant


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "is_active", "registration_open", "created_at"]
    list_filter = ["is_active", "registration_open"]
    search_fields = ["name", "slug"]
    inlines = [MembershipInline]
