# -*- coding: utf-8 -*-

import re
from datetime import datetime

import pytz

from odoo import api, fields, models
from odoo.exceptions import ValidationError


_HEX_COLOR = re.compile(r'^#[0-9A-Fa-f]{6}$')


class ResCompany(models.Model):
    _inherit = 'res.company'

    driver_app_timezone = fields.Selection(
        selection=lambda self: [(tz, tz) for tz in pytz.common_timezones],
        string='المنطقة الزمنية المعتمدة للتطبيق',
        required=True,
        default='Asia/Riyadh',
        help='تُستخدم لحساب الشهر والتاريخ والوقت الموثوق من السيرفر، ولا يعتمد النظام على ساعة هاتف السائق.'
    )

    driver_app_gps_policy = fields.Selection([
        ('strict', 'داخل النطاق فقط'),
        ('review', 'السماح خارج النطاق وإرساله للمراجعة'),
    ], string='سياسة GPS للتوصيلة', required=True, default='strict')

    driver_app_period_policy = fields.Selection([
        ('current_month', 'الشهر الحالي فقط'),
        ('backend_periods', 'فترات التوصيل من الباك إند'),
    ], string='مصدر فترات التطبيق', required=True, default='current_month')

    driver_app_one_delivery_per_day = fields.Boolean(
        string='توصيلة واحدة فقط لكل سائق يوميًا',
        default=True,
        help='عند التفعيل يُمنع تسجيل أكثر من توصيلة للسائق في التاريخ نفسه، بما في ذلك الإدخال اليدوي. عند التعطيل يبقى السماح بعدة توصيلات كما كان.',
    )

    driver_app_allow_offline = fields.Boolean(
        string='السماح بالتسجيل بدون إنترنت',
        default=False,
        help='عند التعطيل يجب إرسال التوصيلة مباشرة إلى السيرفر، ولا يحفظ التطبيق طلبًا جديدًا في قائمة الانتظار المحلية.'
    )

    driver_app_datetime_policy = fields.Selection([
        ('server_now', 'تاريخ ووقت السيرفر الحالي'),
        ('driver_select', 'السماح للسائق باختيار التاريخ والوقت'),
    ], string='تاريخ ووقت التوصيلة', required=True, default='server_now')

    driver_app_auto_close_previous_months = fields.Boolean(
        string='إغلاق الأشهر السابقة تلقائيًا',
        default=True,
        help='يغلق ملفات السائقين وفترات التوصيل المفتوحة عند انتقال الشهر. ما تعيد الإدارة فتحه يدويًا يبقى مفتوحًا.'
    )

    driver_app_trip_sheet_required = fields.Boolean(
        string='إلزام إرفاق صورة شيت الرحلة',
        default=False,
        help='عند التفعيل لا يسمح التطبيق ولا API بتسجيل التوصيلة النهائية بدون صورة شيت الرحلة. عند التعطيل يكون الإرفاق اختياريًا.'
    )


    driver_app_enable_route_trip = fields.Boolean(
        string='إظهار خيار بدء رحلة جديدة',
        default=False,
        help='عند التفعيل يظهر خيار بدء رحلة جديدة في تطبيق السائق ويُسمح بإكمال هذا المسار. عند التعطيل يبقى خيار التوصيلة المباشرة متاحًا، ولا يتأثر أي منطق GPS أو سياسات التوصيل الأخرى.'
    )

    driver_app_device_proof_required = fields.Boolean(
        string='إلزام التوقيع الرقمي لجهاز السائق', default=False,
        help='لا تفعّل قبل تحديث تطبيقات السائقين واختبار توقيع كل طلب API.',
    )

    driver_app_device_pairing_v2 = fields.Boolean(
        string='تفعيل الجهاز برمز مطابقة (الآلية الجديدة)', default=False,
        help='السائق يطلب التفعيل بكلمة المرور، والمدير يوافق بعد مطابقة الرمز المكوّن من 6 أرقام الظاهر في الجوال وفي Odoo. لا يحتاج رمز تفعيل طويل.',
    )

    driver_app_min_build = fields.Integer(
        string='أقل رقم بناء مسموح للتطبيق', default=0,
        help='رقم البناء هو الرقم بعد علامة + في إصدار التطبيق (مثال 0.5.127+158 رقم بنائه 158). أي تطبيق أقدم يُطلب منه التحديث ولا يستطيع المتابعة. 0 يعني بدون فحص.',
    )
    driver_app_update_url = fields.Char(
        string='رابط تحديث التطبيق',
        help='الرابط الذي يفتحه زر «تحديث التطبيق» (صفحة المتجر أو رابط تحميل APK).',
    )

    driver_app_session_days = fields.Integer(
        string='مدة جلسة التطبيق (أيام)', default=30,
        help='عدد الأيام التي يبقى فيها السائق مسجلًا في التطبيق بدون استخدام. تتجدد المدة تلقائيًا كلما استخدم السائق التطبيق، فلا يطلب منه تسجيل الدخول إلا إذا لم يفتح التطبيق طوال هذه المدة. من 1 إلى 90 يومًا.',
    )

    driver_app_primary_color = fields.Char(
        string='اللون الأساسي للتطبيق',
        help='لون الهيدر والأزرار في تطبيق السائق بصيغة #RRGGBB. يحسب التطبيق باقي الدرجات تلقائيًا. اتركه فارغًا لاستخدام ألوان التطبيق الافتراضية.',
    )
    driver_app_accent_color = fields.Char(
        string='لون التمييز للتطبيق',
        help='اختياري: لون العناصر المميزة بصيغة #RRGGBB. إذا ترك فارغًا يحسبه التطبيق من اللون الأساسي.',
    )

    driver_app_single_device = fields.Boolean(
        string='تقييد السائق بجهاز واحد',
        default=False,
        help='عند التفعيل يرتبط حساب السائق بأول جهاز يسجل الدخول بنجاح، ويُرفض تسجيل الدخول من أي جهاز آخر حتى يفك المسؤول ارتباط الجهاز. الإعداد معطل افتراضيًا للحفاظ على توافق النسخ الحالية أثناء الترقية، ويمكن تفعيله بعد تحديث التطبيق.'
    )

    driver_app_mock_gps_protection = fields.Boolean(
        string='التحقق من الموقع الوهمي (Mock GPS)',
        default=False,
        help='عند التفعيل يستخدم تطبيق السائق مسار التحقق الجديد ويمنع الموقع الذي يعلّمه Android كموقع وهمي. عند التعطيل يبقى منطق GPS الحالي كما هو بدون تغيير.'
    )

    driver_app_max_gps_accuracy = fields.Float(
        string='أقصى دقة GPS مسموحة (متر)',
        default=20.0,
        help='أقصى قيمة Accuracy يقبلها التطبيق وAPI في نقاط التحقق الحرجة. كلما قل الرقم كانت الدقة المطلوبة أعلى. يبقى فحص نطاق الوجهة مستقلاً ويستخدم المسافة + دقة GPS.'
    )

    driver_app_inactivity_lock_enabled = fields.Boolean(
        string='قفل التطبيق عند عدم النشاط',
        default=True,
        help='يقفل واجهة تطبيق السائق بعد مدة عدم النشاط المحددة، بدون تسجيل خروج أو إلغاء جلسة السائق.'
    )

    driver_app_inactivity_timeout_minutes = fields.Integer(
        string='مدة عدم النشاط قبل القفل (دقائق)',
        default=5,
        help='عدد دقائق عدم التفاعل داخل التطبيق قبل إظهار قفل التطبيق. لا تشمل مدة بقاء التطبيق في الخلفية.'
    )

    @api.constrains('driver_app_max_gps_accuracy')
    def _check_driver_app_max_gps_accuracy(self):
        for company in self:
            if company.driver_app_max_gps_accuracy <= 0:
                raise ValidationError('أقصى دقة GPS يجب أن تكون أكبر من صفر متر.')

    @api.constrains('driver_app_inactivity_lock_enabled', 'driver_app_inactivity_timeout_minutes')
    def _check_driver_app_inactivity_timeout(self):
        for company in self:
            if (company.driver_app_inactivity_lock_enabled and
                    company.driver_app_inactivity_timeout_minutes <= 0):
                raise ValidationError('مدة عدم النشاط قبل قفل التطبيق يجب أن تكون أكبر من صفر دقيقة.')

    @api.constrains('driver_app_session_days')
    def _check_driver_app_session_days(self):
        for company in self:
            if not 1 <= company.driver_app_session_days <= 90:
                raise ValidationError('مدة جلسة التطبيق يجب أن تكون من 1 إلى 90 يومًا.')

    @api.constrains('driver_app_primary_color', 'driver_app_accent_color')
    def _check_driver_app_colors(self):
        for company in self:
            for value in (company.driver_app_primary_color, company.driver_app_accent_color):
                if value and not _HEX_COLOR.match(value.strip()):
                    raise ValidationError('لون التطبيق يجب أن يكون بصيغة #RRGGBB مثل #A67300.')

    def _driver_app_color(self, field_name):
        self.ensure_one()
        value = (self[field_name] or '').strip()
        return value.upper() if _HEX_COLOR.match(value) else False

    def _driver_app_timezone(self):
        self.ensure_one()
        return self.driver_app_timezone or 'Asia/Riyadh'

    def _driver_app_local_now(self):
        """Trusted current datetime derived from server UTC, localized by company timezone."""
        self.ensure_one()
        raw = fields.Datetime.from_string(fields.Datetime.now())
        if raw.tzinfo is None:
            raw = pytz.UTC.localize(raw)
        try:
            zone = pytz.timezone(self._driver_app_timezone())
        except Exception:
            zone = pytz.UTC
        return raw.astimezone(zone)

    def _driver_app_policy_payload(self):
        self.ensure_one()
        now = self._driver_app_local_now()
        return {
            'gps_mode': self.driver_app_gps_policy or 'strict',
            'period_mode': self.driver_app_period_policy or 'current_month',
            'allow_offline': bool(self.driver_app_allow_offline),
            'one_delivery_per_day': bool(self.driver_app_one_delivery_per_day),
            'datetime_mode': self.driver_app_datetime_policy or 'server_now',
            'auto_close_previous_periods': bool(self.driver_app_auto_close_previous_months),
            'trip_sheet_required': bool(self.driver_app_trip_sheet_required),
            'single_device_enabled': bool(self.driver_app_single_device),
            'route_trip_enabled': bool(self.driver_app_enable_route_trip),
            'inactivity_lock_enabled': bool(self.driver_app_inactivity_lock_enabled),
            'inactivity_timeout_minutes': max(1, int(self.driver_app_inactivity_timeout_minutes or 5)),
            'max_gps_accuracy_meters': max(1.0, float(self.driver_app_max_gps_accuracy or 20.0)),
            'mock_gps_protection_enabled': bool(self.driver_app_mock_gps_protection),
            'server_datetime': now.strftime('%Y-%m-%d %H:%M:%S'),
            'server_date': now.strftime('%Y-%m-%d'),
            'server_time': now.strftime('%H:%M:%S'),
            'server_year': now.year,
            'server_month': now.month,
            'timezone': self._driver_app_timezone(),
        }

    def _driver_app_auto_close_previous(self):
        """Close stale open periods/batches without touching manager-reopened records."""
        Period = self.env['trnsp.driver.delivery.period'].sudo()
        Batch = self.env['trnsp.store.driver.request.batch'].sudo()
        for company in self.sudo():
            if not company.driver_app_auto_close_previous_months:
                continue
            now = company._driver_app_local_now()
            current_key = (now.year, now.month)

            periods = Period.search([
                ('company_id', '=', company.id),
                ('state', '=', 'open'),
                ('manual_reopened', '=', False),
            ])
            stale_periods = periods.filtered(
                lambda p: (p.year, int(p.month_name)) < current_key
            )
            if stale_periods:
                stale_periods.with_context(period_control_write=True).write({
                    'state': 'closed',
                    'closed_by': self.env.user.id,
                    'closed_at': fields.Datetime.now(),
                })

            batches = Batch.search([
                ('company_id', '=', company.id),
                ('state', '=', 'draft'),
                ('app_manual_reopened', '=', False),
            ])
            stale_batches = batches.filtered(
                lambda b: (b.year, int(b.month_name)) < current_key
            )
            if stale_batches:
                stale_batches.with_context(driver_delivery_workflow_write=True).write({'state': 'done'})
        return True

    @api.model
    def _cron_driver_app_auto_close_previous(self):
        companies = self.sudo().search([
            ('driver_app_auto_close_previous_months', '=', True),
        ])
        companies._driver_app_auto_close_previous()
        return True
