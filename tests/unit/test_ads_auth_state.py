"""Where a store's Amazon Ads authorization stands, and what reads it.

The state is derived in one place (app/ads_auth_state.py) from what the
ads service reports per marketplace; every view only shows it. These
pin the derivation: the 30-day window, the lapsed reasons, the
earliest end speaking for the store, and the order a person is asked in.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app import ads_auth_state as auth
from app.ads_consent import outcome
from app.ads_consent_tab import CONSENT, LOGIN, RETURNED, where

pytestmark = pytest.mark.unit

NOW = datetime(2026, 12, 8, 6, 0, tzinfo=UTC)


def _store(**kw):
    base = {
        'id': 's1',
        'name': 'Shop A',
        'ads_authorized': True,
        'ads_authorized_at': None,
        'ads_expires_at': None,
        'ads_lapse_reason': None,
        'ads_lapsed_at': None,
    }
    return SimpleNamespace(**{**base, **kw})


def _ends_in(days: float) -> str:
    return (NOW + timedelta(days=days)).isoformat()


class TestTheWindow:
    @pytest.mark.parametrize('days', [31, 32, 45, 60, 200])
    def test_more_than_thirty_days_is_ok(self, days):
        info = auth.of(_store(ads_expires_at=_ends_in(days)), NOW)
        assert info['state'] == 'ok'
        assert info['days_left'] == days

    @pytest.mark.parametrize('days', [30, 29, 28, 7])
    def test_thirty_days_or_fewer_asks_for_renewal(self, days):
        info = auth.of(_store(ads_expires_at=_ends_in(days)), NOW)
        assert info['state'] == 'expiring'
        assert info['days_left'] == days

    def test_a_part_day_past_thirty_is_still_ok(self):
        # 30 days and some hours left reads as 31: not yet.
        info = auth.of(_store(ads_expires_at=_ends_in(30.2)), NOW)
        assert info['state'] == 'ok'
        assert info['days_left'] == 31

    def test_the_last_day_still_counts_one(self):
        info = auth.of(_store(ads_expires_at=_ends_in(0.2)), NOW)
        assert info['state'] == 'expiring'
        assert info['days_left'] == 1

    def test_an_end_passed_on_this_clock_is_expired(self):
        info = auth.of(_store(ads_expires_at=_ends_in(-0.1)), NOW)
        assert info['state'] == 'expired'

    def test_no_end_never_asks(self):
        assert auth.of(_store(), NOW)['state'] == 'ok'

    def test_never_authorized_has_no_state(self):
        assert auth.of(_store(ads_authorized=False), NOW)['state'] is None


class TestALapse:
    @pytest.mark.parametrize('reason', ['expired', 'revoked'])
    def test_the_service_reason_is_the_state(self, reason):
        store = _store(ads_authorized=False, ads_lapse_reason=reason)
        assert auth.of(store, NOW)['state'] == reason


class TestRecording:
    def _row(self, **kw):
        base = {
            'local_id': 's1',
            'authorized': True,
            'store_key': 'sk_1',
            'authorized_at': None,
            'expires_at': None,
            'lapsed': None,
        }
        return {**base, **kw}

    def test_the_earliest_end_speaks_for_the_store(self):
        store = _store()
        auth.record(
            store,
            [
                self._row(
                    expires_at=_ends_in(200), authorized_at=_ends_in(-165)
                ),
                self._row(
                    expires_at=_ends_in(30), authorized_at=_ends_in(-335)
                ),
            ],
        )
        assert store.ads_expires_at == _ends_in(30)
        assert store.ads_authorized_at == _ends_in(-335)
        assert store.ads_lapse_reason is None

    def test_a_lapsed_store_keeps_why_and_when(self):
        store = _store(ads_authorized=False)
        at = NOW.isoformat()
        auth.record(
            store,
            [
                self._row(
                    authorized=False,
                    expires_at=_ends_in(-1),
                    lapsed={'reason': 'expired', 'at': at},
                )
            ],
        )
        assert store.ads_lapse_reason == 'expired'
        assert store.ads_lapsed_at == at
        assert store.ads_expires_at == _ends_in(-1)

    def test_a_renewal_clears_the_lapse(self):
        store = _store(ads_lapse_reason='revoked', ads_lapsed_at='x')
        auth.record(store, [self._row(expires_at=_ends_in(365))])
        assert store.ads_lapse_reason is None
        assert store.ads_lapsed_at is None

    def test_rows_without_the_fields_record_nothing(self):
        store = _store()
        auth.record(
            store, [{'local_id': 's1', 'authorized': True, 'store_key': 'k'}]
        )
        assert store.ads_expires_at is None
        assert auth.of(store, NOW)['state'] == 'ok'


class TestWhoIsAskedFirst:
    def test_lapsed_before_ending_soonest_first(self):
        stores = [
            _store(id='a', name='A', ads_expires_at=_ends_in(20)),
            _store(id='b', name='B', ads_expires_at=_ends_in(5)),
            _store(
                id='c',
                name='C',
                ads_authorized=False,
                ads_lapse_reason='revoked',
            ),
            _store(id='d', name='D', ads_expires_at=_ends_in(300)),
        ]
        items = auth.attention(stores, NOW)
        assert [i['store_id'] for i in items] == ['c', 'b', 'a']


class TestAConsentsOutcome:
    MINTED = NOW

    def _rows(self, result, at):
        return [
            {'local_id': 's1', 'last_consent': {'result': result, 'at': at}}
        ]

    def test_a_stamp_after_the_link_is_its_outcome(self):
        later = (self.MINTED + timedelta(seconds=30)).isoformat()
        assert outcome(self._rows('bound', later), 's1', self.MINTED) == 'bound'

    def test_an_earlier_stamp_belongs_to_an_earlier_attempt(self):
        earlier = (self.MINTED - timedelta(seconds=30)).isoformat()
        assert outcome(self._rows('bound', earlier), 's1', self.MINTED) is None

    def test_another_store_says_nothing(self):
        later = (self.MINTED + timedelta(seconds=30)).isoformat()
        assert outcome(self._rows('bound', later), 's2', self.MINTED) is None


class TestWhereTheTabIs:
    @pytest.mark.parametrize(
        ('url', 'step'),
        [
            ('https://www.amazon.com/ap/signin?openid=x', LOGIN),
            ('https://eu.account.amazon.com/ap/mfa?x', LOGIN),
            ('https://www.amazon.com/ap/oa?client_id=x', CONSENT),
            (
                'https://listwizard.cloud/ads-api/ads-binding/callback?code=c',
                RETURNED,
            ),
            ('https://example.com/', None),
        ],
    )
    def test_it_is_read_from_the_path(self, url, step):
        assert where(url) == step
