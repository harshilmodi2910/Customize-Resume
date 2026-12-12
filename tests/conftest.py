"""Shared test setup."""

import pytest

from tailor.config import find_soffice


def pytest_collection_modifyitems(config, items):
    if find_soffice():
        return
    skip = pytest.mark.skip(reason="LibreOffice is not installed")
    for item in items:
        if "libreoffice" in item.keywords:
            item.add_marker(skip)
