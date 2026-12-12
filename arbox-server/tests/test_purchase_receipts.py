"""Private PDF archive never submits a payment or relies on pending checkout TTL."""
import base64
import os
from unittest.mock import AsyncMock

import pytest
from test_native_features import client, booking
from app.store import Store
from app.native_features import MAX_RECEIPT_BYTES, receipt_scope

PDF = b'%PDF-1.7\nprivate invoice fixture\n%%EOF\n'


@pytest.fixture
def archive(client, booking):
    client.portal.call(booking.state.store.set_meta, 'memberships', [
        {'id':101,'plan':'Jam Pass (x1)','membership_type_id':8,'sessions_left':1}])
    return {'membership_id':101,'title':'Invoice 13586','content_base64':base64.b64encode(PDF).decode()}


def save(client, booking, archive):
    return client.post('/api/community/receipts', headers=booking.headers, json=archive)


def test_original_pdf_deduplicates_and_survives_missing_inventory_and_store_reopen(client, booking, archive):
    first = save(client, booking, archive)
    assert first.status_code == 200, first.text
    assert first.headers['cache-control'] == 'no-store'
    assert os.stat(booking.state.store._path).st_mode & 0o077 == 0
    receipt_id = first.json()['receipt_id']
    assert save(client, booking, archive).json()['receipt_id'] == receipt_id
    assert len(first.json()['receipts']) == 1 and 'content_base64' not in first.text
    client.portal.call(booking.state.store.set_meta, 'memberships', [])
    # Stored records remain readable after the card is used/expired or checkout disappears.
    result = client.get(f'/api/community/receipts/{receipt_id}', headers=booking.headers)
    assert result.status_code == 200 and result.headers['cache-control'] == 'no-store'
    assert base64.b64decode(result.json()['content_base64']) == PDF
    async def reopen():
        reopened = Store(booking.state.store._path)
        await reopened.open()
        try:
            rows = await reopened.purchase_receipts(receipt_scope(booking.state))
            assert len(rows) == 1 and rows[0]['membership_id'] == 101
            assert (await reopened.purchase_receipt(receipt_scope(booking.state), receipt_id))['pdf'] == PDF
        finally:
            await reopened.close()
    client.portal.call(reopen)
    booking.write.assert_not_awaited()


def test_receipts_require_auth_and_correct_studio_account_and_owned_card(client, booking, archive, monkeypatch):
    receipt_id = save(client, booking, archive).json()['receipt_id']
    for path in ['/api/community/receipts',f'/api/community/receipts/{receipt_id}']:
        assert client.get(path).status_code == 401
        assert client.get(path,headers={**booking.headers,'X-Arbox-Studio-Id':'11'}).status_code == 409
    assert client.post('/api/community/receipts',json=archive).status_code == 401
    assert save(client,booking,{**archive,'membership_id':999}).status_code == 409
    monkeypatch.setattr(booking.state.client.legacy,'user_id',9876)
    assert client.get('/api/community/receipts',headers=booking.headers).json()['receipts'] == []
    assert client.get(f'/api/community/receipts/{receipt_id}',headers=booking.headers).status_code == 404


@pytest.mark.parametrize('patch',[
    {'membership_id':True}, {'title':'   '}, {'title':'x'*101},
    {'content_base64':'not a base64 pdf'},
    {'content_base64':base64.b64encode(b'<html>not a PDF</html>').decode()},
    {'content_base64':base64.b64encode(b'%PDF-1.7\ntruncated').decode()},
    {'content_base64':base64.b64encode(b'%PDF-1.7'+b'x'*MAX_RECEIPT_BYTES+b'%%EOF').decode()},
])
def test_invalid_files_and_oversized_documents_are_not_saved(client,booking,archive,patch):
    assert save(client,booking,{**archive,**patch}).status_code == 422
    assert client.get('/api/community/receipts',headers=booking.headers).json()['receipts'] == []


def test_one_pdf_cannot_be_silently_reassigned_and_archive_does_not_need_upstream(client, booking, archive, monkeypatch):
    save(client,booking,archive)
    client.portal.call(booking.state.store.set_meta,'memberships',[{'id':102,'plan':'Another card'}])
    assert save(client,booking,{**archive,'membership_id':102}).status_code == 409
    monkeypatch.setattr(booking.state.client,'shop',AsyncMock(side_effect=AssertionError('No upstream call')))
    result=client.get('/api/community/receipts',headers=booking.headers)
    assert result.status_code == 200 and len(result.json()['receipts']) == 1
    assert result.json()['receipts'][0]['membership_id'] == 101
