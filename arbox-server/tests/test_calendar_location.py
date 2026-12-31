"""Personal addresses affect calendar output, never upstream booking identity."""
import re
from pathlib import Path
from unittest.mock import Mock, AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest

from app.settings import Settings
from test_native_features import client, booking


def test_personal_location_is_scoped_persistent_and_private(client, booking, monkeypatch):
    state = booking.state
    identity = {'studio_name': 'Studio', 'address': 'Original street'}
    client.portal.call(state.store.set_meta, 'identity', identity)
    url = '/api/calendar/location'
    assert client.get(url).status_code == 401
    assert client.put(url, json={'address': 'Private street'}).status_code == 401
    assert client.put(url, headers={**booking.headers, 'X-Arbox-Studio-Id':'11'},
                      json={'address':'Wrong studio'}).status_code == 409
    queued = Mock()
    monkeypatch.setattr(state.rules_engine, 'spawn_in_studio', queued)
    monkeypatch.setattr(state.google_calendar, 'profile', lambda: {'enabled':True})
    result = client.put(url, headers=booking.headers, json={'address':'  New street, 7;\nTel Aviv  '})
    assert result.status_code == 200, result.text
    assert result.json()['location'] == 'Studio, New street, 7; Tel Aviv'
    assert result.json()['sync_queued'] is True
    queued.assert_called_once_with(state.google_calendar.sync, box_id=10)
    assert state.settings.calendar_address(11) == ''
    assert client.portal.call(state.store.get_meta, 'identity') == identity
    assert Settings(str(Path(state.settings._path).parent)).calendar_address(10) == 'New street, 7; Tel Aviv'
    exported = client.get('/api/calendar/export?schedule_id=701', headers=booking.headers).json()
    assert 'LOCATION:Studio\\, New street\\, 7\\; Tel Aviv' in exported['ics']
    assert parse_qs(urlsplit(exported['google']).query)['location'] == ['Studio, New street, 7; Tel Aviv']
    assert 'New street' in client.get('/api/calendar/event/701.ics', headers=booking.headers).text
    assert 'New street' not in client.get('/api/calendar/event/701.ics').text
    public_google = client.get('/api/calendar/event/701/google', follow_redirects=False)
    assert parse_qs(urlsplit(public_google.headers['location']).query)['location'] == ['Studio, Original street']
    uid = re.search(r'UID:[^\r\n]+', exported['ics'])[0]
    assert client.put(url, headers=booking.headers, json={'address':''}).json()['location'] == 'Studio, Original street'
    reset = client.get('/api/calendar/export?schedule_id=701', headers=booking.headers).json()['ics']
    assert uid in reset and 'LOCATION:Studio\\, Original street' in reset
    booking.write.assert_not_awaited()
    booking.read.assert_not_awaited()


@pytest.mark.parametrize('body', [{'address':123}, {'address':'a'*501}, {'address':'a\x00b'},
                                 {'address':'Street', 'studio_id':11}])
def test_invalid_location_cannot_change_settings(client, booking, body):
    assert client.put('/api/calendar/location', headers=booking.headers, json=body).status_code == 422
    assert booking.state.settings.calendar_address(10) == ''


def test_notification_attachment_and_google_button_use_personal_address(client, booking, monkeypatch):
    state = booking.state
    client.portal.call(state.store.set_meta, 'identity', {'studio_name':'Studio', 'address':'Original'})
    state.settings.set_calendar_address(10, 'Personal street')
    send = AsyncMock()
    monkeypatch.setattr(state.notifier, 'send_document', send)
    client.portal.call(state.rules_engine.send_calendar_file, 701)
    message = send.call_args.kwargs
    assert b'LOCATION:Studio\\, Personal street' in message['content']
    google = message['buttons'][0][0]['url']
    assert parse_qs(urlsplit(google).query)['location'] == ['Studio, Personal street']
