from django.urls import path

from . import views

app_name = "backoffice"

urlpatterns = [
    path("", views.index, name="index"),
    path("members/", views.members, name="members"),
    path("members/grant/", views.grant_access, name="grant_access"),
    path("members/<int:pk>/<slug:action>/", views.member_action, name="member_action"),
]
