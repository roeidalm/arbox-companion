from fastapi.testclient import TestClient
from test_api import client, api_key
from app.browser_session import COOKIE


def test_session_survives_missing_local_storage_and_does_not_expose_owner_key(client):
    with TestClient(client.app,base_url='https://testserver') as browser:
        key=api_key(browser)
        assert browser.get('/api/browser-session').json()=={'authenticated':False}
        response=browser.post('/api/browser-session',headers={'X-Api-Key':key})
        assert response.status_code==200 and key not in response.text
        cookie=response.headers['set-cookie']
        assert 'HttpOnly' in cookie and 'Secure' in cookie and 'SameSite=lax' in cookie and 'Path=/' in cookie
        assert response.headers['cache-control']=='no-store' and COOKIE in browser.cookies
        # The next page has no key or browser-storage dependency at all.
        assert browser.get('/api/browser-session').json()['authenticated'] is True
        assert browser.get('/api/summary').status_code==200
        assert browser.get('/api/view').status_code==200
        assert browser.post('/api/browser-session',headers={'Origin':'https://testserver'}).status_code==200


def test_cross_origin_writes_missing_origin_and_forged_headers_cannot_use_cookie(client):
    with TestClient(client.app,base_url='https://testserver') as browser:
        browser.post('/api/browser-session',headers={'X-Api-Key':api_key(browser)})
        for origin in (None,'null','https://attacker.example','http://testserver'):
            headers={'Origin':origin} if origin else {}
            assert browser.delete('/api/browser-session',headers=headers).status_code==401
        assert browser.get('/api/summary',headers={'X-Api-Key':'incorrect'}).status_code==401
        browser.cookies.clear()
        assert browser.post('/api/browser-session',headers={'Cf-Access-Authenticated-User-Email':'owner@example.test'}).status_code==401


def test_expired_tampered_and_read_only_credentials_do_not_grant_a_session(client,monkeypatch):
    with TestClient(client.app,base_url='https://testserver') as browser:
        response=browser.post('/api/browser-session',headers={'X-Api-Key':api_key(browser)})
        token=browser.cookies.get(COOKIE)
        browser.cookies.clear();browser.cookies.set(COOKIE,token[:-1]+('0' if token[-1]!='0' else '1'))
        assert browser.get('/api/summary').status_code==401
        browser.cookies.clear();browser.cookies.set(COOKIE,token)
        expiry=int(token.split('.')[0]);monkeypatch.setattr('app.browser_session.time.time',lambda:expiry+1)
        assert browser.get('/api/browser-session').json()['authenticated'] is False
        browser.cookies.clear()
        view_key=browser.app.state.settings.rotate_view_key()
        assert browser.post('/api/browser-session',headers={'X-Api-Key':view_key}).status_code==401


def test_logout_removes_only_browser_session_and_invalid_key_does_not_refresh_it(client):
    with TestClient(client.app,base_url='https://testserver') as browser:
        owner=api_key(browser)
        assert browser.post('/api/browser-session',headers={'X-Api-Key':'bad'}).status_code==401
        browser.post('/api/browser-session',headers={'X-Api-Key':owner})
        assert browser.delete('/api/browser-session',headers={'Origin':'https://testserver'}).status_code==200
        assert browser.get('/api/summary').status_code==401
        assert browser.get('/api/summary',headers={'X-Api-Key':owner}).status_code==200
