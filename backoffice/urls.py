from django.urls import path

from . import catalog_views, handout_views, order_views, views

app_name = "backoffice"

urlpatterns = [
    path("", views.index, name="index"),
    # Zugänge
    path("members/", views.members, name="members"),
    path("members/grant/", views.grant_access, name="grant_access"),
    path("members/invites/", views.invites, name="invites"),
    path("members/invites/<int:pk>/", views.invites, name="invite_edit"),
    path("members/invites/<int:pk>/delete/", views.invite_delete, name="invite_delete"),
    path("members/<int:pk>/<slug:action>/", views.member_action, name="member_action"),
    # Sammelbestellungen
    path("rounds/", order_views.rounds, name="rounds"),
    path("rounds/new/", order_views.round_edit, name="round_create"),
    path("rounds/<int:pk>/", order_views.round_detail, name="round_detail"),
    path("rounds/<int:pk>/edit/", order_views.round_edit, name="round_edit"),
    path("rounds/<int:pk>/delete/", order_views.round_delete, name="round_delete"),
    path("rounds/<int:pk>/handout/", handout_views.handout, name="round_handout"),
    path(
        "rounds/<int:pk>/handout/people/<int:user_pk>/",
        handout_views.customer_handout_action,
        name="customer_handout_action",
    ),
    path("rounds/<int:pk>/announce-pickup/", handout_views.announce_pickup, name="round_announce_pickup"),
    path("rounds/<int:pk>/reports/<slug:report>.<slug:fmt>", handout_views.report, name="round_report"),
    path("rounds/<int:pk>/<slug:action>/", order_views.round_action, name="round_action"),
    path("orders/<int:pk>/", handout_views.order_detail, name="order_detail"),
    path("orders/<int:pk>/note/", handout_views.order_note, name="order_note"),
    path("orders/<int:pk>/status/<slug:action>/", handout_views.order_status, name="order_status"),
    path("orders/<int:pk>/handout/", handout_views.handout_action, name="order_handout_action"),
    path("orders/<int:pk>/items/<int:item_pk>/", handout_views.item_edit, name="order_item_edit"),
    path("orders/<int:pk>/items/<int:item_pk>/delete/", handout_views.item_delete, name="order_item_delete"),
    # Katalog
    path("catalog/products/", catalog_views.products, name="products"),
    path("catalog/products/new/", catalog_views.product_create, name="product_create"),
    path("catalog/products/<int:pk>/", catalog_views.product_edit, name="product_edit"),
    path("catalog/products/<int:pk>/options/", catalog_views.product_options, name="product_options"),
    path("catalog/products/<int:pk>/variants/", catalog_views.product_variants, name="product_variants"),
    path("catalog/products/<int:pk>/delete/", catalog_views.product_delete, name="product_delete"),
    path("catalog/products/<int:pk>/images/", catalog_views.product_image_add, name="product_image_add"),
    path(
        "catalog/products/<int:pk>/images/<int:image_pk>/",
        catalog_views.product_image_edit,
        name="product_image_edit",
    ),
    path(
        "catalog/products/<int:pk>/images/<int:image_pk>/delete/",
        catalog_views.product_image_delete,
        name="product_image_delete",
    ),
    path(
        "catalog/products/<int:pk>/personalization/new/",
        catalog_views.personalization_edit,
        name="personalization_create",
    ),
    path(
        "catalog/products/<int:pk>/personalization/<int:field_pk>/",
        catalog_views.personalization_edit,
        name="personalization_edit",
    ),
    path(
        "catalog/products/<int:pk>/personalization/<int:field_pk>/delete/",
        catalog_views.personalization_delete,
        name="personalization_delete",
    ),
    path(
        "catalog/products/<int:pk>/personalization/<int:field_pk>/preview.png",
        catalog_views.personalization_preview,
        name="personalization_preview",
    ),
    path("catalog/fonts/", catalog_views.fonts, name="fonts"),
    path("catalog/fonts/<int:pk>/delete/", catalog_views.font_delete, name="font_delete"),
    path("catalog/attributes/", catalog_views.attributes, name="attributes"),
    path("catalog/attributes/new/", catalog_views.attribute_edit, name="attribute_create"),
    path("catalog/attributes/<int:pk>/", catalog_views.attribute_edit, name="attribute_edit"),
    path("catalog/attributes/<int:pk>/delete/", catalog_views.attribute_delete, name="attribute_delete"),
    path("catalog/categories/", catalog_views.categories, name="categories"),
    path("catalog/categories/<int:pk>/", catalog_views.categories, name="category_edit"),
    path("catalog/categories/<int:pk>/delete/", catalog_views.category_delete, name="category_delete"),
    path("catalog/suppliers/", catalog_views.suppliers, name="suppliers"),
    path("catalog/suppliers/<int:pk>/", catalog_views.suppliers, name="supplier_edit"),
    path("catalog/suppliers/<int:pk>/delete/", catalog_views.supplier_delete, name="supplier_delete"),
]
