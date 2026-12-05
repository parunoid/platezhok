import html
import secrets

from platezhok.domain.support import frame_policy

_PAGE = """<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>Поддержка</title>
<style nonce="{nonce}">
body {{ margin: 0; background: #f4f5f3; color: #1c2420; font: 16px/1.5 system-ui, sans-serif; }}
main {{ box-sizing: border-box; width: min(40rem, 100%); margin: 0 auto; padding: 16px;
  display: grid; gap: 24px; }}
h1 {{ margin: 0; font-size: 24px; font-weight: 600; line-height: 1.3; }}
p {{ margin: 0; }}
form, section:not([hidden]) {{ background: #fff; border: 1px solid #d5dbd6; padding: 16px;
  display: grid; gap: 12px; }}
label {{ font-weight: 600; }}
textarea, input, button {{ width: 100%; box-sizing: border-box; font: inherit; }}
textarea, input {{ border: 1px solid #d5dbd6; border-radius: 6px; padding: 8px 12px; }}
button {{ min-height: 44px; border: 1px solid #1b5e45; border-radius: 6px; background: #1b5e45;
  color: #fff; }}
button:focus-visible, input:focus-visible, textarea:focus-visible {{
  outline: 2px solid #1b5e45; outline-offset: 2px; }}
.id {{ font-family: ui-monospace, monospace; overflow-wrap: anywhere; }}
#ticket-error {{ color: #8a1f11; }}
</style>
</head>
<body data-slug="{slug}" data-origins="{origins}">
<main>
<h1>Поддержка</h1>
<p>Без проверки личности здесь можно только оставить обращение.
Номер не подтверждает заказ, платёж или сумму.</p>
<form id="ticket-form">
<label for="message">Текст</label>
<textarea id="message" required maxlength="2000" rows="5"></textarea>
<label for="order-ref">Номер заказа, если он у вас есть</label>
<input id="order-ref" maxlength="64" autocomplete="off">
<button type="submit">Отправить</button>
<p id="ticket-error" role="alert"></p>
</form>
<section id="receipt-box" hidden>
<p>Номер обращения</p>
<p class="id" id="receipt"></p>
<p>По этому номеру не сообщаются заказы, платежи и суммы.</p>
<label for="lookup">Проверить номер</label>
<input id="lookup" maxlength="200" autocomplete="off">
<button type="button" id="lookup-button">Проверить</button>
<p id="lookup-state"></p>
</section>
<section id="verified" hidden>
<h2>Проверенное обращение</h2>
<p id="verified-order"></p>
<p id="verified-state"></p>
<p id="verified-answer"></p>
</section>
</main>
<script src="/support/portal.js" defer></script>
</body>
</html>
"""

_SCRIPT = "\n".join(
    [
        "(function () {",
        "  var slug = document.body.dataset.slug || '';",
        "  var allowed = (document.body.dataset.origins || '').split(',');",
        "  var parentOrigin = new URLSearchParams(location.search).get('parent');",
        "  if (allowed.indexOf(parentOrigin) === -1) parentOrigin = '';",
        "  var accessToken = '';",
        "  var form = document.getElementById('ticket-form');",
        "  var errorNode = document.getElementById('ticket-error');",
        "  var receiptBox = document.getElementById('receipt-box');",
        "  var receiptNode = document.getElementById('receipt');",
        "  function show(node, value) { node.textContent = value; }",
        "  function reportHeight() {",
        "    if (!parentOrigin || window.parent === window) return;",
        "    var height = document.documentElement.scrollHeight;",
        "    if (height < 200) height = 200;",
        "    if (height > 2000) height = 2000;",
        "    var payload = { type: 'platezhok-support-height', height: height };",
        "    window.parent.postMessage(payload, parentOrigin);",
        "  }",
        "  async function readJson(response) {",
        "    try { return await response.json(); } catch (error) { return null; }",
        "  }",
        "  form.addEventListener('submit', async function (event) {",
        "    event.preventDefault();",
        "    errorNode.textContent = '';",
        "    var message = document.getElementById('message').value;",
        "    var orderRef = document.getElementById('order-ref').value;",
        "    var target = '/api/v1/support/' + encodeURIComponent(slug) + '/tickets';",
        "    var response = await fetch(target, {",
        "      method: 'POST',",
        "      credentials: 'omit',",
        "      referrerPolicy: 'no-referrer',",
        "      headers: { 'content-type': 'application/json', accept: 'application/json' },",
        "      body: JSON.stringify({ message: message, order_ref: orderRef })",
        "    });",
        "    var body = await readJson(response);",
        "    if (!response.ok || !body || typeof body.receipt !== 'string') {",
        "      errorNode.textContent = 'Обращение не принято.';",
        "      return;",
        "    }",
        "    show(receiptNode, body.receipt);",
        "    receiptBox.hidden = false;",
        "    form.reset();",
        "    reportHeight();",
        "  });",
        "  document.getElementById('lookup-button').addEventListener('click', async function () {",
        "    var node = document.getElementById('lookup-state');",
        "    node.textContent = '';",
        "    var receipt = document.getElementById('lookup').value.trim();",
        "    var target = '/api/v1/support/' + encodeURIComponent(slug) + '/receipts';",
        "    var response = await fetch(target, {",
        "      method: 'POST',",
        "      credentials: 'omit',",
        "      referrerPolicy: 'no-referrer',",
        "      headers: { 'content-type': 'application/json', accept: 'application/json' },",
        "      body: JSON.stringify({ receipt: receipt })",
        "    });",
        "    var body = await readJson(response);",
        "    var known = body && (body.state === 'received' || body.state === 'accepted');",
        "    if (!response.ok || !known) {",
        "      node.textContent = 'Номер не найден.';",
        "      return;",
        "    }",
        "    var label = body.state === 'accepted'",
        "      ? 'Оператор принял обращение.'",
        "      : 'Обращение ждёт оператора.';",
        "    show(node, label);",
        "    reportHeight();",
        "  });",
        "  async function exchange() {",
        "    var raw = location.hash.indexOf('#c=') === 0 ? location.hash.slice(3) : '';",
        "    if (!/^[A-Za-z0-9_-]{20,200}$/.test(raw)) return;",
        "    history.replaceState(null, '', location.pathname + location.search);",
        "    var response = await fetch('/api/v1/support/capabilities/exchange', {",
        "      method: 'POST',",
        "      credentials: 'omit',",
        "      referrerPolicy: 'no-referrer',",
        "      headers: { 'content-type': 'application/json', accept: 'application/json' },",
        "      body: JSON.stringify({ token: raw })",
        "    });",
        "    var body = await readJson(response);",
        "    var box = document.getElementById('verified');",
        "    var answer = document.getElementById('verified-answer');",
        "    if (!response.ok || !body || typeof body.access_token !== 'string') {",
        "      box.hidden = false;",
        "      show(answer, 'Ссылка недействительна или уже использована.');",
        "      reportHeight();",
        "      return;",
        "    }",
        "    accessToken = body.access_token;",
        "    var result = await fetch('/api/v1/support/result', {",
        "      credentials: 'omit',",
        "      referrerPolicy: 'no-referrer',",
        "      headers: {",
        "        accept: 'application/json',",
        "        authorization: 'Bearer ' + accessToken",
        "      }",
        "    });",
        "    var view = await readJson(result);",
        "    box.hidden = false;",
        "    if (!result.ok || !view || typeof view.order_id !== 'string') {",
        "      show(answer, 'Результат сейчас недоступен.');",
        "      reportHeight();",
        "      return;",
        "    }",
        "    show(document.getElementById('verified-order'), view.order_id);",
        "    show(document.getElementById('verified-state'), view.state);",
        "    show(answer, view.public_answer || 'Ответа пока нет.');",
        "    reportHeight();",
        "  }",
        "  exchange();",
        "  reportHeight();",
        "})();",
    ]
)


def portal_script() -> str:
    return _SCRIPT


def render_support_page(slug: str, origins: tuple[str, ...]) -> tuple[str, str]:
    nonce = secrets.token_urlsafe(16)
    policy = (
        "default-src 'none'; "
        "script-src 'self'; "
        f"style-src 'nonce-{nonce}'; "
        "connect-src 'self'; "
        "base-uri 'none'; "
        "form-action 'self'; " + frame_policy(origins)
    )
    page = _PAGE.format(
        nonce=html.escape(nonce, quote=True),
        slug=html.escape(slug, quote=True),
        origins=html.escape(",".join(origins), quote=True),
    )
    return page, policy


def missing_page() -> str:
    return (
        '<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta name="referrer" content="no-referrer"><title>Поддержка</title>'
        "<style>body{margin:0;background:#f4f5f3;color:#1c2420;"
        "font:16px/1.5 system-ui,sans-serif}"
        "main{box-sizing:border-box;width:min(40rem,100%);margin:0 auto;padding:16px}"
        "h1{margin:0;font-size:24px;font-weight:600}</style></head>"
        "<body><main><h1>Страница не найдена</h1></main></body></html>"
    )
