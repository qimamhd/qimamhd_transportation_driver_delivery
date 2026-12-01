# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class DriverAccountDeletionRequest(models.Model):
    """Driver-app account deletion request (required by Google Play / App Store).

    Created from the app profile screen or the public web page. A manager
    reviews it; approving stops app access and clears the app credentials.
    Delivery and settlement records are kept (financial records).
    """
    _name = 'trnsp.driver.account.deletion.request'
    _description = 'طلب حذف حساب تطبيق السائق'
    _inherit = ['mail.thread']
    _order = 'id desc'

    name = fields.Char(string='الرقم', readonly=True, default='/', copy=False)
    driver_id = fields.Many2one(
        'hr.employee', string='السائق', readonly=True, index=True,
        ondelete='set null',
    )
    company_id = fields.Many2one(
        'res.company', string='الشركة', readonly=True,
        default=lambda self: self.env.company,
    )
    identification_id = fields.Char(string='رقم الهوية المدخل', readonly=True)
    contact = fields.Char(string='وسيلة التواصل', readonly=True)
    reason = fields.Text(string='السبب', readonly=True)
    source = fields.Selection([
        ('app', 'من التطبيق'),
        ('web', 'من صفحة الويب'),
    ], string='المصدر', required=True, readonly=True, default='app')
    client_ip = fields.Char(string='عنوان IP', readonly=True)
    state = fields.Selection([
        ('new', 'جديد'),
        ('done', 'تم الحذف'),
        ('rejected', 'مرفوض'),
    ], string='الحالة', default='new', required=True, readonly=True,
        track_visibility='onchange')
    processed_by = fields.Many2one('res.users', string='بواسطة', readonly=True)
    processed_at = fields.Datetime(string='تاريخ المعالجة', readonly=True)
    manager_note = fields.Text(string='ملاحظة المدير')

    @api.model
    def create(self, vals):
        if vals.get('name', '/') == '/':
            vals['name'] = 'DEL/%s' % fields.Datetime.now().strftime('%Y%m%d%H%M%S')
        return super(DriverAccountDeletionRequest, self).create(vals)

    def _check_manager(self):
        self.env['hr.employee']._check_driver_app_manager()

    def action_approve(self):
        """Stop app access and clear credentials; keep delivery records."""
        self._check_manager()
        for rec in self:
            if rec.state != 'new':
                raise ValidationError(_('تمت معالجة هذا الطلب مسبقًا.'))
            if not rec.driver_id:
                raise ValidationError(_(
                    'الطلب غير مرتبط بسائق. تحقق من رقم الهوية يدويًا ثم ارفض الطلب أو اربطه.'
                ))
            rec.driver_id.action_clear_app_credentials()
            rec.driver_id.message_post(body=_(
                'تم إيقاف حساب تطبيق السائق بناءً على طلب حذف الحساب %s.'
            ) % rec.name)
            rec.write({
                'state': 'done',
                'processed_by': self.env.user.id,
                'processed_at': fields.Datetime.now(),
            })
        return True

    def action_reject(self):
        self._check_manager()
        for rec in self:
            if rec.state != 'new':
                raise ValidationError(_('تمت معالجة هذا الطلب مسبقًا.'))
            rec.write({
                'state': 'rejected',
                'processed_by': self.env.user.id,
                'processed_at': fields.Datetime.now(),
            })
        return True

    def unlink(self):
        self._check_manager()
        return super(DriverAccountDeletionRequest, self).unlink()
