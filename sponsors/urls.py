from django.urls import path

from . import views

app_name = "sponsors"
urlpatterns = [
    path("create-checkout-session/", views.create_checkout_session, name="create_checkout_session"),
    path("webhook/", views.webhook_received, name="webhook_received"),
    path("portal/", views.redirect_to_portal, name="redirect_to_portal"),
    path("success/", views.checkout_success, name="checkout_success"),
]
