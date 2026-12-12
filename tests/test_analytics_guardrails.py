from src.analytics import thumbnail_test_eligible


def test_thumbnail_swap_requires_minimum_impressions():
    config = {"ctr_threshold": 0.04, "min_impressions_for_thumbnail_swap": 1000}
    assert not thumbnail_test_eligible(
        {"videoThumbnailImpressions": 999, "videoThumbnailImpressionsClickRate": 0.01}, config)
    assert thumbnail_test_eligible(
        {"videoThumbnailImpressions": 1000, "videoThumbnailImpressionsClickRate": 0.01}, config)


def test_missing_or_invalid_ctr_never_triggers_swap():
    config = {"ctr_threshold": 0.04, "min_impressions_for_thumbnail_swap": 1000}
    assert not thumbnail_test_eligible({"videoThumbnailImpressions": 5000}, config)
    assert not thumbnail_test_eligible(
        {"videoThumbnailImpressions": 5000, "videoThumbnailImpressionsClickRate": "n/a"}, config)


def test_percent_ctr_is_normalized():
    config = {"ctr_threshold": 0.04, "min_impressions_for_thumbnail_swap": 1000}
    assert thumbnail_test_eligible(
        {"videoThumbnailImpressions": 1200, "videoThumbnailImpressionsClickRate": 2.5}, config)
