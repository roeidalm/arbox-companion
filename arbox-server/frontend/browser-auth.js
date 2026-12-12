(function(root, factory) {
  const value = factory(); if (typeof module === 'object' && module.exports) module.exports = value;
  else root.ArboxBrowserAuth = value;
})(typeof globalThis === 'object' ? globalThis : this, function() {
  'use strict';
  function authError() { const error = Error('צריך לחדש את ההתחברות לאתר'); error.authRequired = true; return error; }
  async function json(response) {
    if (response.type === 'opaqueredirect' || response.status === 0) throw authError();
    if ([401,403].includes(response.status) && response.headers.get('x-arbox-response') !== '1') throw authError();
    const type = response.headers.get('content-type') || '';
    if (!type.includes('application/json')) {
      if (type.includes('text/html') || response.redirected || response.status === 401 || response.status === 403) throw authError();
      throw Error('השרת החזיר תשובה לא תקינה. אפשר לנסות שוב');
    }
    const body = await response.json();
    if (!response.ok) { const error = Error(typeof body?.detail === 'string' ? body.detail : 'הבקשה לא הושלמה'); error.status = response.status; throw error; }
    return body;
  }
  async function restore(request, key, storage) {
    let candidate = key;
    if (!candidate) { try { candidate = (typeof storage === 'function' ? storage() : storage)?.getItem('arbox_view_key'); } catch (_) {} }
    try {
      const result = await request('/api/browser-session', {method:'POST', body:'{}',
        ...(candidate ? {headers:{'X-Api-Key':candidate}} : {})});
      return result?.authenticated === true;
    } catch (error) { if (error.status === 401) return false; throw error; }
  }
  function returnPath(location) {
    return /^\/(schedule|mine|automations|journal|system|settings)(\/)?$/.test(location.pathname)
      ? location.pathname + (location.search || '') : '/schedule';
  }
  return {json, restore, returnPath};
});
