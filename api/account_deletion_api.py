# -*- coding: utf-8 -*-
"""Account deletion requests (Google Play / App Store requirement).

- App:  POST/GET /api/driver/v1/account-deletion-request (authenticated driver).
- Web:  /driver-app/delete-account (public form, link for the store listing).

Approval happens in Odoo by a driver-app manager.
"""
from datetime import timedelta

from odoo import http, fields
from odoo.http import request
from odoo.tools import html_escape

from .common import (
    authenticate_driver,
    error,
    ok,
    read_json_body,
    request_payload_too_large,
)

MAX_REASON = 1000
WEB_LIMIT_PER_IP_HOUR = 5


def _request_payload(rec):
    return {
        'id': rec.id,
        'name': rec.name,
        'state': rec.state,
        'requested_at': rec.create_date,
    }


def _client_ip():
    return (request.httprequest.remote_addr or '')[:64]


class DriverAccountDeletionAPI(http.Controller):

    @http.route(
        '/api/driver/v1/account-deletion-request',
        type='http', auth='public', methods=['GET'], csrf=False
    )
    def deletion_status(self, **kwargs):
        auth, response = authenticate_driver()
        if response:
            return response
        driver, _session = auth
        rec = request.env['trnsp.driver.account.deletion.request'].sudo().search([
            ('driver_id', '=', driver.id),
            ('state', '=', 'new'),
        ], limit=1)
        return ok({'request': _request_payload(rec) if rec else False})

    @http.route(
        '/api/driver/v1/account-deletion-request',
        type='json', auth='public', methods=['POST'], csrf=False
    )
    def deletion_request(self, **kwargs):
        if request_payload_too_large(16 * 1024):
            return error('PAYLOAD_TOO_LARGE', 'حجم الطلب أكبر من المسموح.', status=413)
        auth, response = authenticate_driver()
        if response:
            return response
        driver, _session = auth
        data = read_json_body()
        reason = str(data.get('reason') or '').strip()[:MAX_REASON]

        Request = request.env['trnsp.driver.account.deletion.request'].sudo()
        existing = Request.search([
            ('driver_id', '=', driver.id),
            ('state', '=', 'new'),
        ], limit=1)
        if existing:
            return ok({'request': _request_payload(existing), 'created': False},
                      message='طلبك السابق قيد المراجعة.')

        rec = Request.create({
            'driver_id': driver.id,
            'company_id': driver.company_id.id if driver.company_id else False,
            'identification_id': driver.identification_id,
            'reason': reason or False,
            'source': 'app',
            'client_ip': _client_ip(),
        })
        return ok({'request': _request_payload(rec), 'created': True},
                  message='تم استلام طلب حذف الحساب.')

    # ------------------------------------------------------------------
    # Public web page
    # ------------------------------------------------------------------
    @http.route(
        '/driver-app/delete-account',
        type='http', auth='public', methods=['GET', 'POST'], csrf=False,
        sitemap=False,
    )
    def deletion_page(self, **post):
        company = request.env.ref('base.main_company').sudo()
        if request.httprequest.method != 'POST':
            return self._page(company)

        # Honeypot: real users never fill the hidden field.
        if post.get('website'):
            return self._page(company, done=True)

        identification = str(post.get('identification_id') or '').strip()[:64]
        contact = str(post.get('contact') or '').strip()[:128]
        reason = str(post.get('reason') or '').strip()[:MAX_REASON]
        if not identification:
            return self._page(company, error_msg='رقم الهوية مطلوب. / ID number is required.')

        Request = request.env['trnsp.driver.account.deletion.request'].sudo()
        ip = _client_ip()
        since = fields.Datetime.now() - timedelta(hours=1)
        if ip and Request.search_count([
            ('source', '=', 'web'), ('client_ip', '=', ip), ('create_date', '>=', since),
        ]) >= WEB_LIMIT_PER_IP_HOUR:
            # Same answer as success: never reveal limits or identities.
            return self._page(company, done=True)

        drivers = request.env['hr.employee'].sudo().search([
            ('identification_id', '=', identification),
            ('driver_emp', '=', True),
        ], limit=2)
        driver = drivers if len(drivers) == 1 else drivers.browse()

        open_domain = [('state', '=', 'new')]
        open_domain += ([('driver_id', '=', driver.id)] if driver
                        else [('identification_id', '=', identification)])
        if not Request.search_count(open_domain):
            Request.create({
                'driver_id': driver.id if driver else False,
                'company_id': (driver.company_id.id if driver and driver.company_id
                               else company.id),
                'identification_id': identification,
                'contact': contact or False,
                'reason': reason or False,
                'source': 'web',
                'client_ip': ip,
            })
        return self._page(company, done=True)

    def _page(self, company, done=False, error_msg=None):
        name = html_escape(company.name or '')
        email = html_escape(company.email or '')
        contact_line = (
            '<p class="muted">للتواصل / Contact: <a href="mailto:%s">%s</a></p>' % (email, email)
            if email else ''
        )
        if done:
            body = (
                '<div class="ok">تم استلام طلبك. سنراجعه ونتواصل معك خلال 30 يومًا.'
                '<br><span dir="ltr">Your request has been received. We will review it within 30 days.</span></div>'
            )
        else:
            err = '<div class="err">%s</div>' % html_escape(error_msg) if error_msg else ''
            body = err + """
<form method="post" action="/driver-app/delete-account">
  <label>رقم الهوية / الإقامة <span dir="ltr">(National ID / Iqama)</span>
    <input name="identification_id" required maxlength="64" inputmode="numeric" autocomplete="off"></label>
  <label>رقم الجوال أو البريد للتواصل <span dir="ltr">(Phone or email, optional)</span>
    <input name="contact" maxlength="128"></label>
  <label>السبب <span dir="ltr">(Reason, optional)</span>
    <textarea name="reason" maxlength="1000" rows="4"></textarea></label>
  <input name="website" class="hp" tabindex="-1" autocomplete="off">
  <button type="submit">إرسال طلب حذف الحساب / Submit deletion request</button>
</form>"""
        html = """<!DOCTYPE html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>طلب حذف حساب تطبيق السائق</title>
<style>
body{font-family:Tahoma,Arial,sans-serif;background:#f5f5f2;margin:0;padding:16px;color:#222}
.card{max-width:560px;margin:24px auto;background:#fff;border-radius:14px;padding:24px;box-shadow:0 2px 12px rgba(0,0,0,.08)}
h1{font-size:20px;margin:0 0 4px}h2{font-size:15px;font-weight:normal;color:#555;margin:0 0 16px}
label{display:block;margin:12px 0 4px;font-size:14px}
input,textarea{width:100%%;box-sizing:border-box;padding:10px;border:1px solid #ccc;border-radius:8px;font-size:15px;margin-top:4px}
button{margin-top:18px;width:100%%;padding:12px;border:0;border-radius:8px;background:#b8860b;color:#fff;font-size:15px;cursor:pointer}
.muted{color:#666;font-size:13px}.ok{background:#eaf6ea;padding:14px;border-radius:8px}
.err{background:#fdecea;padding:10px;border-radius:8px;margin-bottom:8px}.hp{display:none}
ul{padding-inline-start:18px;font-size:13px;color:#444}
</style></head><body><div class="card">
<h1>طلب حذف حساب تطبيق السائق</h1>
<h2 dir="ltr" style="text-align:left">Driver app account deletion request &mdash; %(name)s</h2>
<ul>
<li>عند الموافقة يُوقف دخول التطبيق وتُحذف بيانات الدخول. / Approval stops app access and deletes sign-in data.</li>
<li>سجلات التوصيلات والمستحقات المالية تبقى للمدة التي يتطلبها النظام. / Delivery and payment records are kept as required by law.</li>
<li>يمكنك أيضًا الطلب من داخل التطبيق: الملف الشخصي ← طلب حذف الحساب. / Also available in the app: Profile &rarr; Request account deletion.</li>
</ul>
%(body)s
%(contact)s
</div></body></html>""" % {'name': name, 'body': body, 'contact': contact_line}
        return request.make_response(html, headers=[
            ('Content-Type', 'text/html; charset=utf-8'),
            ('X-Robots-Tag', 'noindex'),
        ])
