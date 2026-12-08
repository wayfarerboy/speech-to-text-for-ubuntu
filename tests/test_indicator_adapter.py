"""Tests for indicator adapters (issue #9 adds the null adapter)."""

from indicator_adapter import IndicatorAdapter, NullIndicator


class TestNullIndicator:
    def test_is_an_indicator_adapter(self):
        assert isinstance(NullIndicator(), IndicatorAdapter)

    def test_show_and_hide_are_noops(self):
        indicator = NullIndicator()
        assert indicator.show("recording") is None
        assert indicator.show("processing") is None
        assert indicator.hide() is None
