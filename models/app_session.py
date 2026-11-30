# -*- coding: utf-8 -*-

import hashlib
import secrets
from datetime import timedelta

from odoo import api, fields, models


class DriverAppSession(models.Model):
    _name = 'trnsp.driver.app.session'
    _description = 'جلسات تطبيق السائق'
    _order = 'id desc'

    employee_id = fields.Many2one(
        'hr.employee',
        string='السائق',
        required=True,
        ondelete='cascade',
        index=True,
    )
    token_hash = fields.Char(
        string='Token Hash',
        required=True,
        copy=False,
        index=True,
        readonly=True,
    )
    device_name = fields.Char(string='الجهاز', readonly=True)
    device_id = fields.Char(
        string='معرف الجهاز',
        readonly=True,
        copy=False,
        index=True,
        help='المعرف المحلي الآمن للجهاز الذي أنشأ هذه الجلسة.'
    )
    created_at = fields.Datetime(
        string='تاريخ الإنشاء',
        default=fields.Datetime.now,
        required=True,
        readonly=True,
    )
    last_used_at = fields.Datetime(string='آخر استخدام', readonly=True)
    expires_at = fields.Datetime(string='انتهاء الجلسة', required=True, readonly=True)
    revoked = fields.Boolean(string='ملغاة', default=False, readonly=True, index=True)

    _sql_constraints = [
        ('driver_app_token_hash_uniq', 'unique(token_hash)', 'Token session duplicated.'),
    ]

    MAX_SESSION_DAYS = 90

    @api.model
    def _session_days(self, employee):
        """Session lifetime: company field, else the legacy system parameter."""
        company = employee.company_id.sudo() if employee and employee.company_id else False
        days = company.driver_app_session_days if company else 0
        if not days or days <= 0:
            raw_days = self.env['ir.config_parameter'].sudo().get_param(
                'qimamhd_transportation_driver_delivery.session_days',
                default='30',
            )
            try:
                days = int(raw_days)
            except (TypeError, ValueError):
                days = 30
        return max(1, min(int(days), self.MAX_SESSION_DAYS))

    @api.model
    def create_session(self, employee, device_name=False, device_id=False, days=None):
        if days is None:
            days = self._session_days(employee)
        days = max(1, min(int(days), self.MAX_SESSION_DAYS))

        token = secrets.token_urlsafe(32)
        digest = hashlib.sha256(token.encode('utf-8')).hexdigest()
        now = fields.Datetime.now()
        session = self.create({
            'employee_id': employee.id,
            'token_hash': digest,
            'device_name': device_name or False,
            'device_id': device_id or False,
            'created_at': now,
            'last_used_at': now,
            'expires_at': now + timedelta(days=days),
        })
        return token, session

    def touch(self):
        """Record use and slide the expiry: the session only ends after the
        driver has not used the app for the whole configured period. The expiry
        is written at most about once a day, and is pulled in at once when the
        company shortens the period."""
        self.ensure_one()
        now = fields.Datetime.now()
        vals = {'last_used_at': now}
        target = now + timedelta(days=self._session_days(self.employee_id))
        current = fields.Datetime.to_datetime(self.expires_at)
        if not current or current > target or current < target - timedelta(days=1):
            vals['expires_at'] = target
        self.sudo().write(vals)

    def is_expired(self):
        self.ensure_one()
        return bool(self.expires_at and self.expires_at <= fields.Datetime.now())
