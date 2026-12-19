from django.contrib.auth import views as auth_views
from django.urls import path

from . import views
from .forms import TenantAuthenticationForm

urlpatterns = [
    path(
        "anmelden/",
        auth_views.LoginView.as_view(authentication_form=TenantAuthenticationForm, redirect_authenticated_user=True),
        name="login",
    ),
    path("abmelden/", auth_views.LogoutView.as_view(), name="logout"),
    path("registrieren/", views.register, name="register"),
    path("registrieren/gesendet/", views.register_done, name="register_done"),
    path("bestaetigen/<str:token>/", views.verify_email, name="verify_email"),
    path("bestaetigen/", views.resend_verification, name="resend_verification"),
    # Passwort vergessen (Django-Standard, Links zeigen auf die Subdomain des Mandanten)
    path("passwort/vergessen/", views.TenantPasswordResetView.as_view(), name="password_reset"),
    path("passwort/vergessen/gesendet/", auth_views.PasswordResetDoneView.as_view(), name="password_reset_done"),
    path(
        "passwort/neu/<uidb64>/<token>/",
        auth_views.PasswordResetConfirmView.as_view(),
        name="password_reset_confirm",
    ),
    path("passwort/neu/fertig/", auth_views.PasswordResetCompleteView.as_view(), name="password_reset_complete"),
]
