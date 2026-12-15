"""Manifest ``image``: installed-plugin cover art, GitHub https only (same rule as the catalog)."""
import pytest

from hermes_cli.plugins_manifest import _KNOWN_MANIFEST_FIELDS, manifest_image_url


def test_image_is_a_known_manifest_field():
    assert "image" in _KNOWN_MANIFEST_FIELDS


@pytest.mark.parametrize("url", [
    "https://raw.githubusercontent.com/o/r/main/assets/catalog-banner.png",
    "https://github.com/o/r/raw/main/banner.png",
    "https://user-images.githubusercontent.com/1/banner.png",
])
def test_github_https_images_pass(url):
    assert manifest_image_url({"image": url}) == url


@pytest.mark.parametrize("value", [
    "http://raw.githubusercontent.com/o/r/main/banner.png",
    "https://cdn.example.com/banner.png",
    "https://evilgithub.com/banner.png",
    "assets/catalog-banner.png",
    "",
    42,
    None,
])
def test_anything_else_is_dropped(value):
    assert manifest_image_url({"image": value}) is None


def test_missing_or_non_mapping_manifest():
    assert manifest_image_url({}) is None
    assert manifest_image_url(None) is None


def test_plugin_rows_carry_the_image(tmp_path):
    from tui_gateway import methods_tools

    plugin = tmp_path / "demo"
    plugin.mkdir()
    (plugin / "plugin.yaml").write_text(
        "name: demo\nversion: 1.0.0\nimage: https://raw.githubusercontent.com/o/r/main/a.png\n", encoding="utf-8")
    assert methods_tools._plugin_image(plugin) == "https://raw.githubusercontent.com/o/r/main/a.png"
    (plugin / "plugin.yaml").write_text("name: demo\nversion: 1.0.0\n", encoding="utf-8")
    assert methods_tools._plugin_image(plugin) is None
    assert methods_tools._plugin_image(None) is None
