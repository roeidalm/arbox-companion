"""Account/studio invoice discovery and opt-in PDF archiving.

Document metadata comes from the authenticated official site endpoint. A PDF
must pass bounded, credential-free fetching before it can become an archive.
Provider challenges remain visible failures, never documents or successes.
"""
from __future__ import annotations

import base64
import asyncio
import hashlib
import re
import time
from datetime import datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

import aiohttp
from fastapi import APIRouter, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .arbox_client import ArboxError
from .standby_policy import scope
from .studio_context import StudioContextRoute

router = APIRouter(prefix='/api/community/receipts', route_class=StudioContextRoute)
MAX_BYTES = 512 * 1024


def safe_document_url(value):
    if not isinstance(value, str) or len(value) > 4096 or any(c in value for c in ('\r','\n','\\')):
        return None
    try:
        u = urlsplit(value)
        if (u.scheme == 'https' and u.hostname == 'arboxinvoice.co.il' and u.port in (None,443)
                and not u.username and not u.password and not u.fragment and u.path.startswith('/api/')):
            return value
    except ValueError:
        pass
    return None


def project(row):
    if not isinstance(row, dict) or type(row.get('document_number')) not in (int,str):
        return None
    number = str(row['document_number'])
    url = safe_document_url(row.get('document_link'))
    if not url or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', number):
        return None
    try:
        issued = datetime.strptime(row.get('document_date',''), '%d/%m/%Y').date().isoformat()
        amount = Decimal(str(row.get('amount')))
        if not amount.is_finite() or abs(amount) > 100000000:
            return None
    except (ValueError,TypeError,InvalidOperation):
        return None
    return {'id':hashlib.sha256(number.encode()).hexdigest()[:32],
            'title':'מסמך מהסטודיו · '+row['document_date'], 'issued':issued, 'amount':str(amount), 'url':url}


class DocumentUnavailable(Exception):
    def __init__(self, code):
        self.code = code


async def download_pdf(url):
    """No native access tokens, cookies or arbitrary origins cross this boundary."""
    if not safe_document_url(url):
        raise DocumentUnavailable('unsupported_provider')
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6)) as session:
            for _ in range(4):
                async with session.get(url, allow_redirects=False, headers={'Accept':'application/pdf'}) as response:
                    if response.status in (301,302,303,307,308):
                        from urllib.parse import urljoin
                        url = urljoin(url,response.headers.get('Location',''))
                        if not safe_document_url(url):
                            raise DocumentUnavailable('unsupported_provider')
                        continue
                    if response.status in (401,403):
                        raise DocumentUnavailable('provider_blocked')
                    if response.status != 200:
                        raise DocumentUnavailable('provider_unavailable')
                    chunks=[];size=0
                    async for chunk in response.content.iter_chunked(16384):
                        size += len(chunk)
                        if size > MAX_BYTES:
                            raise DocumentUnavailable('too_large')
                        chunks.append(chunk)
                    pdf = b''.join(chunks)
                    if not pdf.startswith(b'%PDF-') or b'%%EOF' not in pdf[-1024:]:
                        raise DocumentUnavailable('not_pdf')
                    return pdf
    except (aiohttp.ClientError,TimeoutError):
        raise DocumentUnavailable('provider_unavailable') from None
    raise DocumentUnavailable('provider_unavailable')


async def policy(engine):
    saved = await engine.store.get_meta('invoice_policy:'+scope(engine))
    return saved if isinstance(saved,dict) else {'auto_save':False}


async def view(engine):
    rows = await engine.store.invoice_sources(scope(engine))
    return {'invoice_policy':await policy(engine),
            'source_documents':[{k:r.get(k) for k in ('id','title','issued','amount','disposition','receipt_id','error')} for r in rows],
            'invoice_sync':await engine.store.get_meta('invoice_sync:'+scope(engine))}


async def archive(engine, row, *, explicit=False):
    if not explicit and row['disposition']=='skip':
        return
    key = scope(engine)
    try:
        pdf = await download_pdf(row['url'])
    except DocumentUnavailable as error:
        await engine.store.invoice_decision(key,row['id'],'blocked',error=error.code,retry_after=time.time()+3600)
        return
    digest = hashlib.sha256(pdf).hexdigest()
    if not explicit and await engine.store.get_meta('invoice_deleted:'+key+':'+digest):
        await engine.store.invoice_decision(key,row['id'],'skip')
        return
    saved = await engine.store.save_purchase_receipt(key,{'id':0,'plan':'מסמך מהסטודיו'},row['title'],digest,time.time(),pdf)
    await engine.store.invoice_decision(key,row['id'],'saved',receipt_id=saved['id'])


async def sync(engine, *, seed=False):
    from .native_features import official_portal
    key=scope(engine)
    try:
        portal=official_portal(await engine.client.studio_locations(),engine.syncer.box_id,
                               engine.syncer.location_id,engine.client.whitelabel)
        if not portal:
            raise ArboxError('No verified studio portal')
        identifier=urlsplit(portal).hostname.split('.')[0]
        async with asyncio.timeout(8):
            rows=await engine.client.invoices(engine.syncer.box_id,identifier)
        previous={r['id']:r for r in await engine.store.invoice_sources(key)}
        for raw in rows:
            row=project(raw)
            if row:
                await engine.store.upsert_invoice_source(key,row)
                # Enabling is future-facing; existing documents remain available
                # for an explicit Save or Download only choice.
                prior = previous.get(row['id'])
                if seed and (not prior or prior['disposition'] not in ('saved','skip')):
                    await engine.store.invoice_decision(key,row['id'],'available')
        enabled=(await policy(engine))['auto_save']
        if enabled and not seed:
            for row in await engine.store.invoice_sources(key):
                if row['disposition'] in ('pending','blocked') and row['retry_after'] <= time.time():
                    await archive(engine,row)
                    break  # A financial document must not occupy the booking lock in a long batch.
        blocked=any(r['disposition']=='blocked' for r in await engine.store.invoice_sources(key))
        await engine.store.set_meta('invoice_sync:'+key,{'at':time.time(),'state':'blocked' if blocked else 'ok'})
        return True
    except (ArboxError,TimeoutError):
        await engine.store.set_meta('invoice_sync:'+key,{'at':time.time(),'state':'unavailable'})
        return False


def state(request, key):
    from .api import require_key
    require_key(request,key)
    return request.app.state


class PolicyBody(BaseModel):
    auto_save: bool = Field(strict=True)


@router.put('/policy')
async def save_policy(body: PolicyBody, request: Request, response: Response, x_api_key: str | None = Header(None)):
    s=state(request,x_api_key);engine=s.rules_engine
    if body.auto_save and not (await policy(engine))['auto_save']:
        if not await sync(engine,seed=True):
            raise HTTPException(502,'לא ניתן לקרוא את רשימת החשבוניות. השמירה האוטומטית לא הופעלה; נסו שוב')
    await s.store.set_meta('invoice_policy:'+scope(engine),{'auto_save':body.auto_save})
    response.headers['Cache-Control']='no-store'
    return {'studio_id':s.syncer.box_id,**await view(engine)}


@router.post('/refresh')
async def refresh(request: Request, response: Response, x_api_key: str | None = Header(None)):
    s=state(request,x_api_key)
    await sync(s.rules_engine)
    response.headers['Cache-Control']='no-store'
    return {'studio_id':s.syncer.box_id,**await view(s.rules_engine),
            'receipts':await s.store.purchase_receipts(scope(s.rules_engine))}


class SourceBody(BaseModel):
    source_id: str = Field(pattern=r'^[a-f0-9]{32}$')
    action: str = Field(pattern=r'^(save|download_only)$')


@router.post('/source')
async def source_action(body: SourceBody, request: Request, response: Response, x_api_key: str | None = Header(None)):
    s=state(request,x_api_key);engine=s.rules_engine;key=scope(engine)
    row=next((r for r in await s.store.invoice_sources(key) if r['id']==body.source_id),None)
    if not row:
        raise HTTPException(404,'המסמך לא נמצא בחשבון ובסטודיו הזה')
    if body.action=='download_only':
        # Reserve the opt-out before the network fetch. A timeout or later
        # scheduler pass must never turn a one-time download into an archive.
        await s.store.invoice_decision(key,row['id'],'skip',receipt_id=row['receipt_id'])
        try:
            pdf=await download_pdf(row['url'])
            result={'content_base64':base64.b64encode(pdf).decode('ascii'),'filename':'arbox-document.pdf'}
        except DocumentUnavailable as error:
            result={'provider_url':row['url'],'error':error.code}
    else:
        await archive(engine,row,explicit=True)
        result={}
    response.headers['Cache-Control']='no-store'
    return {'studio_id':s.syncer.box_id,**result,**await view(engine),'receipts':await s.store.purchase_receipts(key)}


@router.delete('')
async def clear_all(request: Request, response: Response, x_api_key: str | None = Header(None)):
    s=state(request,x_api_key)
    count=await s.store.delete_purchase_receipts(scope(s.rules_engine))
    response.headers['Cache-Control']='no-store'
    return {'studio_id':s.syncer.box_id,'deleted':count,'receipts':[],**await view(s.rules_engine)}


@router.delete('/{receipt_id}')
async def delete_one(receipt_id: int, request: Request, response: Response, x_api_key: str | None = Header(None)):
    s=state(request,x_api_key)
    count=await s.store.delete_purchase_receipts(scope(s.rules_engine),receipt_id)
    if not count:
        raise HTTPException(404,'החשבונית לא נמצאה בחשבון ובסטודיו הזה')
    response.headers['Cache-Control']='no-store'
    return {'studio_id':s.syncer.box_id,'deleted':count,
            'receipts':await s.store.purchase_receipts(scope(s.rules_engine)),**await view(s.rules_engine)}
