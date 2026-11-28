from prodigyqa.ui import UI


def test_sign_in_with_readable_locators(ui: UI, site_url: str) -> None:
    ui.open(f"{site_url}/index.html")
    ui.find(label="Email").fill("me@example.com")
    ui.find(role="button", name="Sign in").click()
    ui.expect(ui.find(text="Welcome back")).to_be_visible()


def test_every_locator_strategy_finds_its_element(ui: UI, site_url: str) -> None:
    ui.open(f"{site_url}/index.html")
    ui.expect(ui.find(placeholder="you@example.com")).to_be_visible()
    ui.expect(ui.find(test_id="cart")).to_have_text("Cart (0)")
    ui.expect(ui.find(css="main > h1")).to_have_text("Demo shop")
    ui.expect(ui.find(xpath="//h1")).to_have_text("Demo shop")
    ui.expect(ui.find("Demo shop", exact=True)).to_be_visible()


def test_legacy_dict_locators_still_work(ui: UI, site_url: str) -> None:
    ui.open(f"{site_url}/index.html")
    ui.find({"locatorvalue": "email", "by": "By.ID"}).fill("old@example.com")
    ui.expect(ui.find({"locatorvalue": "email", "by": "By.NAME"})).to_have_value("old@example.com")
    ui.find({"locatorvalue": "About us", "by": "By.LINK_TEXT"}).click()
    ui.expect(ui.find(role="heading", name="About us")).to_be_visible()
