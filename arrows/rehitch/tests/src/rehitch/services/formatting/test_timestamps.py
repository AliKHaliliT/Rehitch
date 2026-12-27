from datetime import UTC, datetime

import pytest

from rehitch.services.formatting import read_timestamp


@pytest.mark.parametrize(
    ("raw", "moment"),
    [
        ("2026-12-27T10:00:05Z", datetime(2026, 12, 27, 10, 0, 5, tzinfo=UTC)),
        ("2026-12-27T10:00:05+02:00", datetime(2026, 12, 27, 8, 0, 5, tzinfo=UTC)),
        ("2026-12-27T10:00:05", datetime(2026, 12, 27, 10, 0, 5, tzinfo=UTC)),
        (None, None),
        ("", None),
        ("yesterday", None),
        # A moment before the first year Python knows once it is turned into UTC.
        ("0001-01-01T00:00:00+14:00", None),
    ],
)
def test_timestamp_is_read_as_utc_and_one_that_makes_no_sense_is_none(raw: str | None, moment: datetime | None) -> None:
    assert read_timestamp(raw) == moment
