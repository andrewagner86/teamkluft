from django.contrib.auth import views as auth_views
from django.urls import path

from . import views
from .forms import TenantAuthenticationForm

urlpatterns = [
    path(
        "login/",
        auth_views.LoginView.as_view(authentication_form=TenantAuthenticationForm, redirect_authenticated_user=True),
        name="login",
    ),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("register/", views.register, name="register"),
    path("register/sent/", views.register_done, name="register_done"),
    path("verify/<str:token>/", views.verify_email, name="verify_email"),
    path("verify/", views.resend_verification, name="resend_verification"),
    path("profile/", views.profile, name="profile"),
    path("email/<str:token>/", views.confirm_email_change, name="confirm_email_change"),
    # Passwort vergessen (Django-Standard, Links zeigen auf die Subdomain des Mandanten)
    path("password/reset/", views.TenantPasswordResetView.as_view(), name="password_reset"),
    path("password/reset/sent/", auth_views.PasswordResetDoneView.as_view(), name="password_reset_done"),
    path(
        "password/reset/<uidb64>/<token>/",
        auth_views.PasswordResetConfirmView.as_view(),
        name="password_reset_confirm",
    ),
    path("password/reset/done/", auth_views.PasswordResetCompleteView.as_view(), name="password_reset_complete"),
]
