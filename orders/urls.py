from django.urls import path

from . import views

urlpatterns = [
    path("cart/", views.cart, name="cart"),
    path("cart/add/<int:product_pk>/", views.cart_add, name="cart_add"),
    path("cart/items/<int:pk>/", views.item_update, name="cart_item_update"),
    path("cart/items/<int:pk>/delete/", views.item_delete, name="cart_item_delete"),
    path("orders/", views.my_orders, name="my_orders"),
    path("orders/<int:pk>/", views.order_detail, name="order_detail"),
    path("orders/<int:pk>/submit/", views.order_submit, name="order_submit"),
    path("orders/<int:pk>/cancel/", views.order_cancel, name="order_cancel"),
    path(
        "orders/personalizations/<int:pk>/preview.png",
        views.personalization_preview,
        name="order_personalization_preview",
    ),
]
