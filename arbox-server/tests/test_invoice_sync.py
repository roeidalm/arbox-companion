import base64
from unittest.mock import AsyncMock
import pytest
from test_native_features import client, booking
from app import invoice_sync as invoices
from app.arbox_client import ArboxError
from app.standby_policy import scope

PDF=b'%PDF-1.7\nPRIVATE-ARCHIVE-MARKER\n%%EOF\n'


@pytest.fixture
def feed(client,booking,monkeypatch):
    s=booking.state
    rows=[{'document_number':1,'document_date':'12/12/2026','amount':45,
           'document_link':'https://arboxinvoice.co.il/api/first'}]
    monkeypatch.setattr(s.client,'studio_locations',AsyncMock(return_value=[{
        'id':10,'external_url_id':'studio','locations_box':[{'id':20}]}]))
    monkeypatch.setattr(s.client,'invoices',AsyncMock(side_effect=lambda *_:list(rows)))
    download=AsyncMock(return_value=PDF);monkeypatch.setattr(invoices,'download_pdf',download)
    return s,rows,download


def refresh(client,booking):
    result=client.post('/api/community/receipts/refresh',headers=booking.headers,json={})
    assert result.status_code==200,result.text
    return result.json()


def enable(client,booking,enabled=True):
    return client.put('/api/community/receipts/policy',headers=booking.headers,json={'auto_save':enabled})


def act(client,booking,source_id,action):
    return client.post('/api/community/receipts/source',headers=booking.headers,json={'source_id':source_id,'action':action})


def test_default_off_and_download_only_never_persist_pdf_even_after_scheduler_and_opt_in(client,booking,feed):
    s,rows,download=feed
    data=refresh(client,booking);source=data['source_documents'][0]['id']
    assert data['invoice_policy']['auto_save'] is False and not data['receipts']
    download.assert_not_awaited()
    result=act(client,booking,source,'download_only')
    assert result.status_code==200 and base64.b64decode(result.json()['content_base64'])==PDF
    assert result.json()['receipts']==[] and result.json()['source_documents'][0]['disposition']=='skip'
    assert enable(client,booking).status_code==200
    client.portal.call(s.rules_engine.invoice_tick)
    assert refresh(client,booking)['receipts']==[]
    assert download.await_count==1


def test_auto_save_is_future_facing_idempotent_and_continues_after_restart_metadata(client,booking,feed):
    s,rows,download=feed
    refresh(client,booking)
    assert enable(client,booking).status_code==200
    client.portal.call(s.rules_engine.invoice_tick);download.assert_not_awaited()
    rows.append({**rows[0],'document_number':2,'document_link':'https://arboxinvoice.co.il/api/new'})
    client.portal.call(s.rules_engine.invoice_tick)
    data=refresh(client,booking)
    assert len(data['receipts'])==1
    assert [r['disposition'] for r in data['source_documents']].count('saved')==1
    saved=data['receipts'][0]
    assert client.portal.call(s.store.purchase_receipt,scope(s.rules_engine),saved['id'])['pdf']==PDF
    client.portal.call(s.rules_engine.invoice_tick)
    assert download.await_count==1
    booking.write.assert_not_awaited()


def test_delete_scrubs_active_blob_and_tombstones_stop_reimport_but_explicit_save_can_restore(client,booking,feed):
    s,rows,download=feed
    source=refresh(client,booking)['source_documents'][0]['id']
    data=act(client,booking,source,'save').json();receipt=data['receipts'][0]['id']
    path='/api/community/receipts/'+str(receipt)
    assert client.delete(path,headers=booking.headers).status_code==200
    assert client.get(path,headers=booking.headers).status_code==404
    assert enable(client,booking).status_code==200
    client.portal.call(s.rules_engine.invoice_tick)
    assert refresh(client,booking)['receipts']==[] and download.await_count==1
    from pathlib import Path
    assert b'PRIVATE-ARCHIVE-MARKER' not in Path(s.store._path).read_bytes()
    assert len(act(client,booking,source,'save').json()['receipts'])==1


def test_clear_all_is_scoped_and_prevents_pending_old_documents_from_reappearing(client,booking,feed):
    s,rows,download=feed;source=refresh(client,booking)['source_documents'][0]['id']
    act(client,booking,source,'save')
    client.portal.call(s.store.save_purchase_receipt,'another-account',{'id':42,'plan':'private'},'other','otherhash',1,PDF)
    result=client.delete('/api/community/receipts',headers=booking.headers)
    assert result.status_code==200 and result.json()['receipts']==[]
    assert len(client.portal.call(s.store.purchase_receipts,'another-account'))==1
    assert result.json()['source_documents'][0]['disposition']=='skip'


def test_provider_challenge_is_visible_not_archived_and_download_opt_out_survives_it(client,booking,feed):
    s,rows,download=feed
    download.side_effect=invoices.DocumentUnavailable('provider_blocked')
    source=refresh(client,booking)['source_documents'][0]['id']
    result=act(client,booking,source,'save').json()
    assert result['receipts']==[] and result['source_documents'][0]['error']=='provider_blocked'
    result=act(client,booking,source,'download_only').json()
    assert result['provider_url']==rows[0]['document_link'] and 'content_base64' not in result
    assert result['source_documents'][0]['disposition']=='skip'


def test_foreign_accounts_studios_and_unauthenticated_requests_cannot_read_or_modify_documents(client,booking,feed,monkeypatch):
    s,rows,download=feed;source=refresh(client,booking)['source_documents'][0]['id']
    for path,method,body in [('/api/community/receipts/refresh','post',{}),('/api/community/receipts/policy','put',{'auto_save':True}),
        ('/api/community/receipts/source','post',{'source_id':source,'action':'save'}),('/api/community/receipts','delete',None)]:
        kw={'json':body} if body is not None else {}
        assert getattr(client,method)(path,**kw).status_code==401
        assert getattr(client,method)(path,headers={**booking.headers,'X-Arbox-Studio-Id':'11'},**kw).status_code==409
    monkeypatch.setattr(s.client.legacy,'user_id',98765)
    assert act(client,booking,source,'save').status_code==404
    download.assert_not_awaited()


def test_failed_source_discovery_does_not_enable_automatic_saving(client,booking,feed):
    s,*_=feed;s.client.invoices.side_effect=ArboxError('not available')
    assert enable(client,booking).status_code==502
    assert client.portal.call(invoices.policy,s.rules_engine)=={'auto_save':False}


@pytest.mark.parametrize('url',['http://arboxinvoice.co.il/api/x','https://arboxinvoice.co.il.evil.test/api/x',
    'https://user:pass@arboxinvoice.co.il/api/x','https://arboxinvoice.co.il:8080/api/x','https://127.0.0.1/api/x',
    'https://arboxinvoice.co.il/api/x\\evil','https://arboxinvoice.co.il/api/x\r\nX: value'])
def test_only_official_https_document_urls_can_enter_the_fetcher(url):
    assert invoices.safe_document_url(url) is None


def test_source_ids_are_stable_when_provider_link_rotates_and_bad_metadata_is_not_accepted():
    row={'document_number':5,'document_date':'12/12/2026','amount':45,'document_link':'https://arboxinvoice.co.il/api/a'}
    assert invoices.project(row)['id']==invoices.project({**row,'document_link':'https://arboxinvoice.co.il/api/b'})['id']
    assert invoices.project({**row,'document_number':True}) is None
    assert invoices.project({**row,'amount':'NaN'}) is None
    assert invoices.project({**row,'document_date':'invalid'}) is None

@pytest.mark.asyncio
async def test_pdf_transport_keeps_credentials_out_checks_redirects_and_rejects_html_and_oversize(monkeypatch):
    from types import SimpleNamespace
    from contextlib import asynccontextmanager
    responses=[];calls=[];sessions=[]
    async def chunks(data):
        yield data
    class Session:
        def __init__(self,**kw): sessions.append(kw)
        async def __aenter__(self): return self
        async def __aexit__(self,*_): pass
        @asynccontextmanager
        async def get(self,url,**kw):
            calls.append((url,kw));status,headers,body=responses.pop(0)
            yield SimpleNamespace(status=status,headers=headers,content=SimpleNamespace(iter_chunked=lambda _:chunks(body)))
    monkeypatch.setattr(invoices.aiohttp,'ClientSession',Session)
    url='https://arboxinvoice.co.il/api/document'
    responses[:]=[(302,{'Location':'/api/final'},b''),(200,{},PDF)]
    assert await invoices.download_pdf(url)==PDF
    assert all(kw=={'allow_redirects':False,'headers':{'Accept':'application/pdf'}} for _,kw in calls)
    assert all(set(kw)=={'timeout'} and kw['timeout'].total==6 for kw in sessions)
    for reply,code in [((302,{'Location':'https://untrusted.example/private'},b''),'unsupported_provider'),
                       ((403,{},b'<html>Cloudflare</html>'),'provider_blocked'),
                       ((200,{},b'<html>Login</html>'),'not_pdf'),
                       ((200,{},b'%PDF-'+b'x'*invoices.MAX_BYTES),'too_large')]:
        responses[:]=[reply]
        with pytest.raises(invoices.DocumentUnavailable) as error:
            await invoices.download_pdf(url)
        assert error.value.code==code
