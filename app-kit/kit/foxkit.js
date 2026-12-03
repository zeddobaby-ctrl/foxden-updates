/* FoxDen App Kit overlay helper.
 *
 *   FoxKit.on("catch", data => { ... });      // events your app emits
 *   FoxKit.on("state", data => { ... });      // overlay_state() on (re)connect
 *   FoxKit.action("reset", {});               // call the app's on_action
 *   FoxKit.start();
 */
(function () {
  const handlers = {};
  const m = location.pathname.match(/\/apps\/([\w-]+)\//);
  const appId = m ? m[1] : null;
  const params = new URLSearchParams(location.search);

  function dispatch(event, data) {
    (handlers[event] || []).forEach(fn => { try { fn(data); } catch (e) { console.error(e); } });
    (handlers["*"] || []).forEach(fn => { try { fn(event, data); } catch (e) { console.error(e); } });
  }

  function start(url) {
    const src = new EventSource(url || `/apps/${appId}/events`);
    src.onmessage = e => {
      try { const msg = JSON.parse(e.data); dispatch(msg.event, msg.data); } catch (err) { console.error(err); }
    };
    src.onerror = () => document.documentElement.classList.add("foxkit-offline");
    src.onopen = () => document.documentElement.classList.remove("foxkit-offline");
    return src;
  }

  window.FoxKit = {
    appId,
    params,
    on(event, fn) { (handlers[event] = handlers[event] || []).push(fn); return this; },
    start,
    async action(name, data) {
      const r = await fetch(`/api/apps/${appId}/action`, {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({name, data: data || {}}),
      });
      return r.json();
    },
    // A queue so popups play one after another instead of stacking.
    queue(playFn) {
      const items = []; let busy = false;
      const next = async () => {
        if (busy || !items.length) return;
        busy = true;
        try { await playFn(items.shift()); } finally { busy = false; next(); }
      };
      return item => { items.push(item); next(); };
    },
    sleep: ms => new Promise(r => setTimeout(r, ms)),
    escape: s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c])),
  };
})();
