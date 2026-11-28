"""Tests that use names from locators/shop.toml, listed in examples/prodigyqa.toml."""

from prodigyqa.ui import UI


def test_sign_in_by_name(ui: UI, shop_url: str) -> None:
    ui.open(f"{shop_url}/index.html")
    ui["login.email"].fill("me@example.com")
    ui["login.submit"].click()
    ui.expect(ui["login.welcome"]).to_be_visible()


def test_cart_starts_empty(ui: UI, shop_url: str) -> None:
    ui.open(f"{shop_url}/index.html")
    ui.expect(ui["cart.badge"]).to_have_text("Cart (0)")
