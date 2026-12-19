import pytest

from app.usda.client import get_arcgis_client


@pytest.fixture(autouse=True)
def _isolate_arcgis(monkeypatch: pytest.MonkeyPatch):
    """No test may reach the real USDA service or share its client cache."""
    monkeypatch.setenv("USDA_ARCGIS_LAYER_URL", "https://arcgis.invalid/FeatureServer/0")
    monkeypatch.setenv("USDA_ARCGIS_MAX_RETRIES", "0")
    get_arcgis_client.cache_clear()
    yield
    get_arcgis_client.cache_clear()
