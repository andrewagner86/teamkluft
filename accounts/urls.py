from django.contrib.auth import views as auth_views
from django.urls import path

from .forms import TenantAuthenticationForm

urlpatterns = [
    path(
        "anmelden/",
        auth_views.LoginView.as_view(authentication_form=TenantAuthenticationForm, redirect_authenticated_user=True),
        name="login",
    ),
    path("abmelden/", auth_views.LogoutView.as_view(), name="logout"),
]
