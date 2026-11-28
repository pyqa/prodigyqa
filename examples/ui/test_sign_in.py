"""Browser tests with readable locators. Needs: pip install 'prodigyqa[ui]'."""

from prodigyqa.ui import UI


def test_sign_in(ui: UI, shop_url: str) -> None:
    ui.open(f"{shop_url}/index.html")
    ui.find(label="Email").fill("me@example.com")
    ui.find(role="button", name="Sign in").click()
    ui.expect(ui.find(text="Welcome back")).to_be_visible()


def test_follow_a_link(ui: UI, shop_url: str) -> None:
    ui.open(f"{shop_url}/index.html")
    ui.find(role="link", name="About us").click()
    ui.expect(ui.find(role="heading", name="About us")).to_be_visible()
