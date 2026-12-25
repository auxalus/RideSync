from django.urls import path
from . import views

app_name = "wallet"

urlpatterns = [
    path("wallet/", views.wallet_view, name="wallet"),
    path("wallet/topup/", views.topup_wallet_view, name="topup"),
    path("wallet/campus-pass/", views.buy_campus_pass_view, name="buy_pass"),
]
