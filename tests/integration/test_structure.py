"""Initial integration structure checks."""

from pathlib import Path


def test_integration_manifest_exists() -> None:
    assert (
        Path("custom_components/anylist_shopping/manifest.json").is_file()
    )
