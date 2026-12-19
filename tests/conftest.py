import pytest

from app.contracts import TriageInput
from app.store import connect

CHECKOUT = dict(report="Major checkout errors since about 09:30, customers cannot pay.", service="checkout",
                occurred_at="2026-03-14T09:32:00Z")


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def db(tmp_path):
    d = connect(str(tmp_path / "t.db"))
    yield d
    d.close()


@pytest.fixture
def clock():
    return Clock()


def checkout(**kw):
    return TriageInput(**{**CHECKOUT, **kw})
