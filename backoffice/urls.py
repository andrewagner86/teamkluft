from django.urls import path

from . import views

app_name = "backoffice"

urlpatterns = [
    path("", views.index, name="index"),
    path("zugaenge/", views.members, name="members"),
    path("zugaenge/berechtigen/", views.grant_access, name="grant_access"),
    path("zugaenge/<int:pk>/<slug:action>/", views.member_action, name="member_action"),
]
