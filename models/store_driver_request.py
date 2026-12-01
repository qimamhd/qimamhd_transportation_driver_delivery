# -*- coding: utf-8 -*-

import math
import re
import uuid
import calendar
from datetime import date

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError


class TrnspStorePricingLines(models.Model):
    _inherit = 'trnsp.store.pricing.lines'

    # GPS coordinates must keep enough decimal precision. Two decimal places can
    # shift a point by roughly a kilometre, which is unsafe for a 200 m radius.
    # Keep destination coordinates aligned with the driver GPS fields below.
    gbs_from = fields.Float(digits=(16, 7))
    gbs_to = fields.Float(digits=(16, 7))

    gps_radius = fields.Float(
        string='مجال GPS المسموح (متر)',
        default=200.0,
        help='أقصى مسافة مسموحة بين موقع السائق وموقع الوجهة عند تسجيل التوصيلة.'
    )

    def action_open_destination_google_maps(self):
        self.ensure_one()
        latitude = float(self.gbs_from or 0.0)
        longitude = float(self.gbs_to or 0.0)
        if not latitude or not longitude:
            raise ValidationError(_('لا توجد إحداثيات محفوظة لهذه الوجهة.'))
        return {
            'type': 'ir.actions.act_url',
            'url': 'https://www.google.com/maps/search/?api=1&query=%.7f,%.7f' % (
                latitude, longitude,
            ),
            'target': 'new',
        }

    @api.constrains('gps_radius')
    def _check_gps_radius(self):
        for rec in self:
            if rec.gps_radius < 0:
                raise ValidationError(
                    _('مجال GPS لا يمكن أن يكون قيمة سالبة.')
                )

    def name_get(self):
        """Show the destination name only in the manual-entry picker."""
        if self.env.context.get('driver_app_destination_picker'):
            return [
                (rec.id, rec.destination_path_id.display_name or '')
                for rec in self
            ]
        return super(TrnspStorePricingLines, self).name_get()


class TrnspStorePricingDriverAppGps(models.Model):
    _inherit = 'trnsp.store.pricing'

    driver_app_default_gps_radius = fields.Float(
        string='النطاق المسموح الافتراضي للوجهات (متر)',
        default=200.0,
        help='قيمة مساعدة لتحديث مجال GPS لكل وجهات هذا المصدر دفعة واحدة. وقت التشغيل يعتمد التطبيق وAPI على gps_radius المحفوظ في كل سجل وجهة.'
    )

    @api.constrains('driver_app_default_gps_radius')
    def _check_driver_app_default_gps_radius(self):
        for rec in self:
            if rec.driver_app_default_gps_radius <= 0:
                raise ValidationError(_('النطاق المسموح الافتراضي يجب أن يكون أكبر من صفر متر.'))

    def action_apply_driver_app_gps_radius(self):
        self.ensure_one()
        radius = float(self.driver_app_default_gps_radius or 0.0)
        if radius <= 0:
            raise ValidationError(_('النطاق المسموح الافتراضي يجب أن يكون أكبر من صفر متر.'))
        lines = self.pricing_lines.filtered(lambda line: bool(line.destination_path_id))
        if not lines:
            raise ValidationError(_('لا توجد وجهات في هذا السجل لتحديث نطاق GPS لها.'))
        lines.write({'gps_radius': radius})
        return True


class TrnspStoreAreasDriverAppFilter(models.Model):
    _inherit = 'trnsp.store.areas'

    driver_app_source_ids = fields.Many2many(
        'trnsp.cars.areas',
        compute='_compute_driver_app_source_ids',
        search='_search_driver_app_source_ids',
        string='مصادر تطبيق السائق',
    )

    @api.model
    def _driver_app_context_id(self, value):
        """Normalize a many2one value coming from the Odoo 13 web client.

        In editable one2many rows a many2one context value may arrive either as
        an integer id or as ``[id, display_name]`` / ``(id, display_name)``.
        Treating the latter as an int used to fail silently and disabled the
        destination filter.
        """
        if isinstance(value, (list, tuple)):
            value = value[0] if value else False
        elif isinstance(value, dict):
            value = value.get('id')
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0

    @api.model
    def _driver_app_destination_filter_source_company(self):
        """Resolve the authoritative source/company for manual destination lookup.

        Prefer the current row source.  If the editable row has not propagated
        it yet, derive the source from the driver's assigned car.  This keeps
        the dropdown fail-closed instead of falling back to every destination.
        """
        ctx = self.env.context
        source_id = self._driver_app_context_id(ctx.get('driver_app_source_path_id'))
        company_id = self._driver_app_context_id(
            ctx.get('driver_app_line_company_id')
            or ctx.get('driver_app_parent_company_id')
        )
        driver_id = self._driver_app_context_id(ctx.get('driver_app_parent_driver_id'))

        if not company_id and driver_id:
            driver = self.env['hr.employee'].browse(driver_id).exists()
            if driver and driver.company_id:
                company_id = driver.company_id.id

        if not source_id and driver_id:
            Product = self.env['product.product'].sudo()
            assigned_domain = [
                ('car_flag', '=', True),
                ('car_driver_name', '=', driver_id),
            ]
            if 'trailer_flag' in Product._fields:
                assigned_domain.append(('trailer_flag', '=', False))
            if 'company_id' in Product._fields and company_id:
                assigned_domain += [
                    '|',
                    ('company_id', '=', False),
                    ('company_id', '=', company_id),
                ]
            assigned_car = Product.search(assigned_domain, limit=1)
            if assigned_car and 'car_area_id' in assigned_car._fields and assigned_car.car_area_id:
                source_id = assigned_car.car_area_id.id

        return source_id, company_id

    @api.model
    def _driver_app_allowed_destination_ids(self, source_id, company_id=0):
        if not source_id:
            return []
        Pricing = self.env['trnsp.store.pricing'].sudo()
        pricing_domain = [('source_path_id', '=', source_id)]
        if company_id and 'company_id' in Pricing._fields:
            pricing_domain += [
                '|',
                ('company_id', '=', False),
                ('company_id', '=', company_id),
            ]
        return Pricing.search(pricing_domain).mapped('pricing_lines.destination_path_id').ids

    def _compute_driver_app_source_ids(self):
        """Technical helper used only by the manual driver-app destination domain."""
        PricingLine = self.env['trnsp.store.pricing.lines'].sudo()
        for rec in self:
            lines = PricingLine.search([('destination_path_id', '=', rec.id)])
            rec.driver_app_source_ids = [(6, 0, lines.mapped('header_id.source_path_id').ids)]

    @api.model
    def _search_driver_app_source_ids(self, operator, value):
        if operator not in ('in', '='):
            return [('id', '=', 0)]

        raw_values = value if isinstance(value, (list, tuple, set)) else [value]
        source_ids = []
        for raw in raw_values:
            normalized = self._driver_app_context_id(raw)
            if normalized:
                source_ids.append(normalized)
        if not source_ids:
            return [('id', '=', 0)]

        PricingLine = self.env['trnsp.store.pricing.lines'].sudo()
        domain = [('header_id.source_path_id', 'in', source_ids)]
        company_id = self._driver_app_context_id(
            self.env.context.get('driver_app_line_company_id')
            or self.env.context.get('driver_app_parent_company_id')
        )
        if company_id and 'company_id' in self.env['trnsp.store.pricing']._fields:
            domain += [
                '|',
                ('header_id.company_id', '=', False),
                ('header_id.company_id', '=', company_id),
            ]

        destination_ids = PricingLine.search(domain).mapped('destination_path_id').ids
        return [('id', 'in', destination_ids or [0])]

    @api.model
    def name_search(self, name='', args=None, operator='ilike', limit=100):
        """Hard-filter the manual-entry destination dropdown by the row source.

        The explicit marker prevents changing destination selectors elsewhere.
        For manual driver-app rows the filter is fail-closed: if no source can
        be resolved, no destinations are returned rather than all destinations.
        """
        args = list(args or [])
        if self.env.context.get('driver_app_manual_destination_filter'):
            source_id, company_id = self._driver_app_destination_filter_source_company()
            destination_ids = self._driver_app_allowed_destination_ids(source_id, company_id)
            args.append(('id', 'in', destination_ids or [0]))

        return super(TrnspStoreAreasDriverAppFilter, self).name_search(
            name=name, args=args, operator=operator, limit=limit
        )


class StoreDriversRequests(models.Model):
    _inherit = 'trnsp.store.drivers.requests'

    driver_app_batch_id = fields.Many2one(
        'trnsp.store.driver.request.batch',
        string='ملف تطبيق السائق',
        readonly=True,
        copy=False,
        index=True,
        help='يحدد أن هذه التسوية أُنشئت آلياً من ملف تطبيق السائق.'
    )


class StoreDriverRequestBatch(models.Model):
    _name = 'trnsp.store.driver.request.batch'
    _description = 'طلبات تطبيق السائقين الشهرية'
    _inherit = ['mail.thread']
    _order = 'year desc, month_name desc, id desc'
    _rec_name = 'name'

    name = fields.Char(
        string='رقم الملف',
        copy=False,
        readonly=True,
        default='/',
        track_visibility='onchange'
    )

    driver_id = fields.Many2one(
        'hr.employee',
        string='السائق',
        domain=[('driver_emp', '=', True)],
        required=True,
        track_visibility='onchange'
    )

    manual_source_path_id = fields.Many2one(
        'trnsp.cars.areas',
        string='المصدر',
        compute='_compute_manual_source_path_id',
        readonly=True,
        help='حقل عرض للإدخال اليدوي فقط؛ يعرض مصدر السائق الثابت دون تغيير حقل المصدر المحفوظ في سطور التوصيلات.'
    )

    month_name = fields.Selection([
        ('01', 'يناير'),
        ('02', 'فبراير'),
        ('03', 'مارس'),
        ('04', 'ابريل'),
        ('05', 'مايو'),
        ('06', 'يونيو'),
        ('07', 'يوليو'),
        ('08', 'اغسطس'),
        ('09', 'سبتمبر'),
        ('10', 'اكتوبر'),
        ('11', 'نوفمبر'),
        ('12', 'ديسمبر'),
    ], string='الشهر', required=True, track_visibility='onchange')

    year = fields.Integer(
        string='السنة',
        required=True,
        default=lambda self: fields.Date.today().year,
        track_visibility='onchange'
    )

    company_id = fields.Many2one(
        'res.company',
        string='الشركة',
        required=True,
        readonly=True,
        default=lambda self: self.env.user.company_id
    )

    branch_id = fields.Many2one(
        'custom.branches',
        string='الفرع',
        required=True,
        readonly=True,
        default=lambda self: self.env.user.branch_id.id
    )

    request_lines = fields.One2many(
        'trnsp.store.driver.request.line',
        'batch_id',
        string='التوصيلات'
    )

    state = fields.Selection([
        ('draft', 'مفتوح لاستقبال الطلبات'),
        ('done', 'مكتمل من السائق'),
        ('review', 'قيد المراجعة'),
        ('approved', 'معتمد'),
        ('rejected', 'مرفوض بالكامل'),
        ('transferred', 'تم التحويل للحسبة'),
        ('cancel', 'ملغي'),
    ], string='الحالة',
        default='draft',
        required=True,
        readonly=True,
        track_visibility='onchange'
    )
    app_manual_reopened = fields.Boolean(
        string='أعيد فتحه يدويًا', readonly=True, copy=False, default=False,
        help='إذا أعادت الإدارة فتح ملف شهر سابق يدويًا فلن يقفله الإغلاق الآلي مرة أخرى.'
    )

    line_count = fields.Integer(
        string='عدد التوصيلات',
        compute='_compute_counts'
    )
    gps_valid_count = fields.Integer(
        string='GPS صحيح',
        compute='_compute_counts'
    )
    gps_invalid_count = fields.Integer(
        string='GPS غير صحيح',
        compute='_compute_counts'
    )
    accepted_count = fields.Integer(
        string='المقبولة',
        compute='_compute_counts'
    )
    rejected_count = fields.Integer(
        string='المرفوضة',
        compute='_compute_counts'
    )
    pending_count = fields.Integer(
        string='بانتظار المراجعة',
        compute='_compute_counts'
    )

    review_user_id = fields.Many2one(
        'res.users',
        string='تمت المراجعة بواسطة',
        readonly=True,
        track_visibility='onchange'
    )
    review_date = fields.Datetime(
        string='تاريخ بدء المراجعة',
        readonly=True
    )
    approve_user_id = fields.Many2one(
        'res.users',
        string='تم الاعتماد بواسطة',
        readonly=True,
        track_visibility='onchange'
    )
    approve_date = fields.Datetime(
        string='تاريخ الاعتماد',
        readonly=True
    )
    transfer_date = fields.Datetime(
        string='تاريخ التحويل للحسبة',
        readonly=True
    )
    settlement_id = fields.Many2one(
        'trnsp.store.drivers.requests',
        string='تسوية السائق الناتجة',
        readonly=True,
        copy=False,
        help='التسوية المسودة التي أنشأها هذا الملف. تستخدم أيضاً لحماية التراجع من حذف تسوية لا تخص الملف.'
    )
    notes = fields.Text(
        string='ملاحظات الإدارة'
    )

    _sql_constraints = [
        (
            'driver_month_year_company_uniq',
            'unique(driver_id, month_name, year, company_id)',
            'تنبيه: يوجد ملف طلبات لنفس السائق ونفس الشهر والسنة مسبقاً.'
        ),
    ]

    @api.constrains('year')
    def _check_year(self):
        for rec in self:
            if rec.year < 2000 or rec.year > 2100:
                raise ValidationError(
                    _('السنة غير صحيحة.')
                )

    def _check_reviewer(self):
        """Server-side guard for review buttons (managers inherit reviewer).
        Internal calls under sudo (e.g. the app's period close) are allowed."""
        if self.env.su:
            return
        if not self.env.user.has_group(
            'qimamhd_transportation_driver_delivery.group_driver_request_reviewer'
        ):
            raise AccessError(
                _('ليس لديك صلاحية مراجعة طلبات تطبيق السائقين لتنفيذ هذه العملية.')
            )

    def _check_manager(self):
        if not self.env.user.has_group(
            'qimamhd_transportation_driver_delivery.group_driver_request_manager'
        ):
            raise AccessError(
                _('ليس لديك صلاحية مدير طلبات تطبيق السائقين لتنفيذ هذه العملية.')
            )

    # Workflow fields: only the module's buttons/cron/API (or a manager) may
    # write them. A reviewer editing the form or calling write() directly
    # cannot skip the review steps.
    _WORKFLOW_FIELDS = {'state', 'settlement_id', 'app_manual_reopened'}

    def _workflow_write_allowed(self):
        return bool(
            self.env.su
            or self.env.context.get('driver_delivery_workflow_write')
            or self.env.user.has_group(
                'qimamhd_transportation_driver_delivery.group_driver_request_manager'
            )
        )

    def write(self, vals):
        if not self._workflow_write_allowed():
            if self._WORKFLOW_FIELDS.intersection(vals.keys()):
                raise AccessError(
                    _('حالة الملف وربط التسوية تتغير فقط من أزرار سير العمل.')
                )
            if 'driver_id' in vals:
                for rec in self:
                    if rec.driver_id.id == vals['driver_id']:
                        continue
                    if rec.state != 'draft' or rec.request_lines:
                        raise AccessError(
                            _('لا يمكن تغيير السائق بعد إضافة توصيلات أو بدء سير العمل.')
                        )
        return super(StoreDriverRequestBatch, self).write(vals)

    @api.model
    def create(self, vals):
        if not self._workflow_write_allowed() and (
            vals.get('state', 'draft') != 'draft'
            or vals.get('settlement_id')
            or vals.get('app_manual_reopened')
        ):
            raise AccessError(
                _('حالة الملف وربط التسوية تتغير فقط من أزرار سير العمل.')
            )
        if vals.get('name', '/') == '/':
            vals['name'] = self.env['ir.sequence'].next_by_code(
                'trnsp.store.driver.request.batch'
            ) or '/'
        return super(StoreDriverRequestBatch, self).create(vals)

    @api.depends(
        'driver_id',
        'company_id',
        'request_lines.source_path_id',
    )
    def _compute_manual_source_path_id(self):
        Product = self.env['product.product'].sudo()
        Pricing = self.env['trnsp.store.pricing'].sudo()
        for rec in self:
            rec.manual_source_path_id = False

            # App/API deliveries already keep the authoritative source on each
            # line.  Reflect that same source in the batch header without
            # changing the API payload or the stored line contract.  A batch is
            # expected to have one source; if legacy data contains mixed
            # sources, do not display a misleading header value.
            line_sources = rec.request_lines.mapped('source_path_id')
            if len(line_sources) == 1:
                rec.manual_source_path_id = line_sources[0]
                continue
            if len(line_sources) > 1:
                continue

            # New/manual batches have no lines yet.  Keep the existing safe
            # fallback: derive the driver's fixed source from the assigned car.
            if not rec.driver_id:
                continue

            car_domain = [
                ('car_flag', '=', True),
                ('car_driver_name', '=', rec.driver_id.id),
            ]
            if 'trailer_flag' in Product._fields:
                car_domain.append(('trailer_flag', '=', False))
            if 'company_id' in Product._fields and rec.company_id:
                car_domain += [
                    '|',
                    ('company_id', '=', False),
                    ('company_id', '=', rec.company_id.id),
                ]
            car = Product.search(car_domain, limit=1)
            if not car or 'car_area_id' not in car._fields or not car.car_area_id:
                continue

            pricing_domain = [('source_path_id', '=', car.car_area_id.id)]
            if 'company_id' in Pricing._fields and rec.company_id:
                pricing_domain += [
                    '|',
                    ('company_id', '=', False),
                    ('company_id', '=', rec.company_id.id),
                ]
            if Pricing.search(pricing_domain, limit=1):
                rec.manual_source_path_id = car.car_area_id

    @api.depends(
        'request_lines',
        'request_lines.gps_valid',
        'request_lines.review_state'
    )
    def _compute_counts(self):
        for rec in self:
            lines = rec.request_lines
            rec.line_count = len(lines)
            rec.gps_valid_count = len(lines.filtered(lambda x: x.gps_valid))
            rec.gps_invalid_count = len(lines.filtered(lambda x: not x.gps_valid))
            rec.accepted_count = len(lines.filtered(
                lambda x: x.review_state == 'accepted'
            ))
            rec.rejected_count = len(lines.filtered(
                lambda x: x.review_state == 'rejected'
            ))
            rec.pending_count = len(lines.filtered(
                lambda x: x.review_state == 'pending'
            ))

    def action_mark_done(self):
        self._check_reviewer()
        self = self.with_context(driver_delivery_workflow_write=True)
        for rec in self:
            if rec.state != 'draft':
                raise ValidationError(
                    _('يمكن إكمال الطلب فقط عندما يكون مفتوحاً.')
                )
            if not rec.request_lines:
                raise ValidationError(
                    _('لا يمكن إكمال ملف لا يحتوي على توصيلات.')
                )
            rec.write({'state': 'done'})

    def action_start_review(self):
        self._check_reviewer()
        self = self.with_context(driver_delivery_workflow_write=True)
        for rec in self:
            if rec.state not in ('draft', 'done'):
                raise ValidationError(
                    _('لا يمكن بدء المراجعة في الحالة الحالية.')
                )
            if not rec.request_lines:
                raise ValidationError(
                    _('لا توجد توصيلات للمراجعة.')
                )
            rec.write({
                'state': 'review',
                'review_user_id': self.env.user.id,
                'review_date': fields.Datetime.now(),
            })

    def action_accept_all(self):
        """Accept every reviewable line without blocking on GPS exceptions.

        Normal GPS-valid lines are accepted in bulk. Lines that are outside the
        configured GPS range (or have no valid GPS setup) are deliberately left
        pending so the reviewer can either reject them or accept them through
        the existing manager exception workflow. A line that was already
        accepted exceptionally is left untouched and never blocks this action.
        """
        self._check_reviewer()
        for rec in self:
            if rec.state != 'review':
                raise ValidationError(
                    _('قبول السطور متاح فقط أثناء المراجعة.')
                )

            rec.request_lines.filtered(
                lambda x: x.review_state == 'pending' and x.gps_valid
            ).with_context(driver_delivery_workflow_write=True).write({
                'review_state': 'accepted',
                'reject_reason': False,
            })
        return True

    def action_approve(self):
        self._check_reviewer()
        self = self.with_context(driver_delivery_workflow_write=True)
        for rec in self:
            if rec.state != 'review':
                raise ValidationError(
                    _('يجب أن يكون الطلب قيد المراجعة أولاً.')
                )

            if not rec.request_lines:
                raise ValidationError(
                    _('لا توجد توصيلات لاعتمادها.')
                )

            pending = rec.request_lines.filtered(
                lambda x: x.review_state == 'pending'
            )
            if pending:
                pending_gps_problem = pending.filtered(
                    lambda x: not x.gps_valid and not x.gps_exception_approved
                )
                if pending_gps_problem:
                    raise ValidationError(
                        _(
                            'يوجد %s توصيلة خارج نطاق GPS أو بدون إعداد GPS ولم يتم حسمها بعد. '
                            'استخدم القبول الاستثنائي للتوصيلة التي تريد اعتمادها، أو ارفضها، ثم أعد الاعتماد.'
                        ) % len(pending_gps_problem)
                    )
                raise ValidationError(
                    _('يوجد %s توصيلة لم تتم مراجعتها بعد.') % len(pending)
                )

            # A rejected delivery must always have a reason before the review
            # can be closed, whether the batch also contains accepted lines or
            # every delivery was rejected.
            rejected_without_reason = rec.request_lines.filtered(
                lambda x: x.review_state == 'rejected'
                and not (x.reject_reason or '').strip()
            )
            if rejected_without_reason:
                raise ValidationError(
                    _('يجب إدخال سبب الرفض لجميع التوصيلات المرفوضة.')
                )

            accepted = rec.request_lines.filtered(
                lambda x: x.review_state == 'accepted'
            )
            if not accepted:
                # All lines have already been reviewed (pending was checked
                # above), so a batch with no accepted lines is a legitimate
                # fully-rejected review result. Close it explicitly instead of
                # leaving it stuck in review or pretending it was approved.
                rec.write({
                    'state': 'rejected',
                    'approve_user_id': self.env.user.id,
                    'approve_date': fields.Datetime.now(),
                })
                continue

            invalid_accepted = accepted.filtered(
                lambda x: not x.gps_valid and not x.gps_exception_approved
            )
            if invalid_accepted:
                raise ValidationError(
                    _(
                        'لا يمكن اعتماد الملف لأن %s توصيلة مقبولة '
                        'خارج نطاق GPS أو بدون إعداد GPS.'
                    ) % len(invalid_accepted)
                )

            rec.write({
                'state': 'approved',
                'approve_user_id': self.env.user.id,
                'approve_date': fields.Datetime.now(),
            })

    def action_transfer_to_settlement(self):
        """Create one dedicated legacy settlement in DRAFT for this app batch."""
        self._check_manager()
        self = self.with_context(driver_delivery_workflow_write=True)
        Settlement = self.env['trnsp.store.drivers.requests']
        SettlementLine = self.env['trnsp.store.drivers.requests.lines']

        for rec in self:
            if rec.state != 'approved':
                raise ValidationError(
                    _('يمكن التحويل إلى تسوية السائق فقط بعد اعتماد الملف.')
                )

            accepted = rec.request_lines.filtered(
                lambda line: line.review_state == 'accepted'
            )
            if not accepted:
                raise ValidationError(_('لا توجد توصيلات مقبولة للتحويل.'))

            invalid = accepted.filtered(lambda line: not line.gps_valid and not line.gps_exception_approved)
            if invalid:
                raise ValidationError(
                    _('لا يمكن التحويل لأن هناك توصيلة مقبولة خارج نطاق GPS.')
                )

            # A successful previous transfer must never be duplicated even if the
            # header state was changed externally.
            linked = accepted.filtered(
                lambda line: line.transferred or line.settlement_id or line.settlement_line_id
            )
            if linked or rec.settlement_id:
                complete = accepted.filtered(
                    lambda line: line.transferred and line.settlement_id and line.settlement_line_id
                )
                if len(complete) == len(accepted):
                    settlements = complete.mapped('settlement_id')
                    if len(settlements) == 1:
                        rec.write({
                            'state': 'transferred',
                            'settlement_id': settlements.id,
                            'transfer_date': rec.transfer_date or fields.Datetime.now(),
                        })
                        continue
                raise ValidationError(
                    _('توجد بيانات تحويل سابقة أو غير مكتملة. استخدم التراجع عن التحويل أو راجع البيانات قبل المتابعة.')
                )

            # The settlement header still has one source, but a driver may use
            # different cars across the month's deliveries. Keep the header car
            # as the driver's assigned/default car and preserve the actually used
            # car on each settlement line.
            source_ids = set(line.source_path_id.id for line in accepted)
            if len(source_ids) != 1:
                raise ValidationError(
                    _(
                        'التوصيلات المقبولة تحتوي على أكثر من مسار شحن. '
                        'لا يمكن تمثيل أكثر من مصدر في رأس تسوية واحدة بأمان.'
                    )
                )
            source_id = next(iter(source_ids))

            Product = self.env['product.product'].sudo()
            car_domain = [
                ('car_flag', '=', True),
                ('car_driver_name', '=', rec.driver_id.id),
            ]
            if 'company_id' in Product._fields:
                car_domain += ['|', ('company_id', '=', False), ('company_id', '=', rec.company_id.id)]
            default_car = Product.search(car_domain, limit=1)
            if not default_car:
                raise ValidationError(
                    _('لا توجد سيارة افتراضية مرتبطة بالسائق لاستخدامها في رأس التسوية.')
                )
            car_id = default_car.id
            month_no = int(rec.month_name)
            last_day = calendar.monthrange(rec.year, month_no)[1]
            from_date = date(rec.year, month_no, 1)
            to_date = date(rec.year, month_no, last_day)

            # Never merge app deliveries into an accountant-created settlement.
            # Rollback must be able to delete the generated draft safely.
            existing = Settlement.search([
                ('driver_id', '=', rec.driver_id.id),
                ('to_date', '=', fields.Date.to_string(to_date)),
                ('state', '!=', 'cancel'),
            ])
            if existing:
                raise ValidationError(
                    _(
                        'توجد تسوية سابقة فعالة لنفس السائق والشهر. '
                        'لأمان التراجع لن يتم دمج طلبات التطبيق معها. '
                        'ألغِ/عالج التسوية السابقة أولاً ثم أعد التحويل.'
                    )
                )

            # The legacy create() reads vals['seq'] before super(), therefore
            # provide it explicitly to avoid a KeyError in programmatic creation.
            settlement = Settlement.create({
                'seq': Settlement._get_sequence(),
                'driver_id': rec.driver_id.id,
                'product_car_id': car_id,
                'source_path_id': source_id,
                'from_date': fields.Date.to_string(from_date),
                'to_date': fields.Date.to_string(to_date),
                'month_name': rec.month_name,
                'company_id': rec.company_id.id,
                'branch_id': rec.branch_id.id,
                'state': 'draft',
                'driver_app_batch_id': rec.id,
            })

            # Group by the actually used car + destination + pricing line.
            # This prevents deliveries made with different cars from being merged
            # into a settlement line carrying the wrong vehicle.
            destinations = {}
            for line in accepted:
                group_key = (
                    line.product_car_id.id,
                    line.destination_path_id.id,
                    line.pricing_line_id.id,
                )
                destinations.setdefault(
                    group_key,
                    self.env['trnsp.store.driver.request.line']
                )
                destinations[group_key] |= line

            for group_key, source_lines in destinations.items():
                line_car_id, destination_id, pricing_line_id = group_key
                pricing_lines = source_lines.mapped('pricing_line_id')
                if not pricing_line_id or not pricing_lines or len(pricing_lines) != 1:
                    raise ValidationError(
                        _('تعذر تحديد تسعيرة واحدة للوجهة أثناء التحويل. لم يتم التحويل.')
                    )
                pricing = pricing_lines[0]
                if (
                    pricing.destination_path_id.id != destination_id
                    or pricing.header_id.source_path_id.id != source_id
                ):
                    raise ValidationError(
                        _('إعداد التسعير لا يطابق مسار الشحن والوجهة. لم يتم التحويل.')
                    )

                qty = len(source_lines)
                distance_km = pricing.distination_km or 0.0
                km_driven = qty * distance_km
                km_diesel = rec.branch_id.km_diesel or 0.0
                diesel = (km_driven / km_diesel) if km_diesel else 0.0

                settlement_line = SettlementLine.create({
                    'header_id': settlement.id,
                    'product_car_id': line_car_id,
                    'destination_path_id': destination_id,
                    'quantity': qty,
                    'distination_km': distance_km,
                    'km_price': pricing.price or 0.0,
                    'delivered_price': pricing.delivered_price or 0.0,
                    'km_driven': km_driven,
                    'diesel_fuel_consum': diesel,
                })

                source_lines.write({
                    'settlement_id': settlement.id,
                    'settlement_line_id': settlement_line.id,
                    'transferred': True,
                })

            # Never call confirm_btn or any accounting action.
            rec.write({
                'state': 'transferred',
                'settlement_id': settlement.id,
                'transfer_date': fields.Datetime.now(),
            })

        return True

    def _get_rollback_settlement(self):
        """Resolve and validate the settlement that belongs exclusively to this batch.

        The fallback validation supports settlements created by v13.0.4.0.8 before
        the ownership field existed, but refuses deletion if any foreign/manual
        settlement content is detected.
        """
        self.ensure_one()
        settlements = self.request_lines.mapped('settlement_id')
        settlement = self.settlement_id

        if settlement:
            if settlements and (len(settlements) != 1 or settlements != settlement):
                raise ValidationError(
                    _('روابط التسوية في التوصيلات لا تطابق تسوية الملف. تم إيقاف التراجع للحماية.')
                )
        else:
            if len(settlements) != 1:
                raise ValidationError(
                    _('تعذر تحديد تسوية واحدة تخص هذا الملف. تم إيقاف التراجع للحماية.')
                )
            settlement = settlements[0]

        if settlement.state != 'draft':
            raise ValidationError(
                _('لا يمكن التراجع لأن تسوية السائق لم تعد في حالة مسودة.')
            )

        # New transfers have an explicit ownership marker.
        if settlement.driver_app_batch_id:
            if settlement.driver_app_batch_id != self:
                raise ValidationError(
                    _('هذه التسوية مرتبطة بملف تطبيق سائق آخر. لا يمكن حذفها.')
                )
            return settlement

        # Safe migration path for v13.0.4.0.8: only adopt/delete a settlement if
        # every one of its lines is linked exclusively from this batch and each
        # quantity exactly equals this batch's transferred delivery count.
        linked_source_lines = self.request_lines.filtered(
            lambda line: line.settlement_id == settlement and line.transferred
        )
        if not linked_source_lines:
            raise ValidationError(
                _('التسوية القديمة لا تحتوي روابط تحويل كافية لإثبات ملكية هذا الملف.')
            )

        foreign_app_lines = self.env['trnsp.store.driver.request.line'].search([
            ('settlement_id', '=', settlement.id),
            ('batch_id', '!=', self.id),
        ], limit=1)
        if foreign_app_lines:
            raise ValidationError(
                _('التسوية مرتبطة بتوصيلات من ملف آخر. لا يمكن حذفها.')
            )

        settlement_lines = self.env['trnsp.store.drivers.requests.lines'].search([
            ('header_id', '=', settlement.id),
        ])
        linked_settlement_lines = linked_source_lines.mapped('settlement_line_id')
        if set(settlement_lines.ids) != set(linked_settlement_lines.ids):
            raise ValidationError(
                _('التسوية تحتوي أسطرًا غير منشأة من هذا الملف. لن يتم حذفها للحماية.')
            )

        for settlement_line in settlement_lines:
            expected_qty = len(linked_source_lines.filtered(
                lambda line: line.settlement_line_id == settlement_line
            ))
            if settlement_line.quantity != expected_qty:
                raise ValidationError(
                    _(
                        'تم تعديل كمية في التسوية بعد التحويل أو تحتوي بيانات سابقة. '
                        'لن يتم حذفها تلقائيًا.'
                    )
                )

        # Mark ownership only after all safety checks pass.
        settlement.write({'driver_app_batch_id': self.id})
        return settlement

    def action_rollback_transfer(self):
        """Delete the generated DRAFT settlement and return the batch to approved."""
        self._check_manager()
        self = self.with_context(driver_delivery_workflow_write=True)
        for rec in self:
            if rec.state != 'transferred':
                raise ValidationError(
                    _('يمكن التراجع عن التحويل فقط بعد تحويل الملف إلى التسوية.')
                )

            settlement = rec._get_rollback_settlement()

            # Clear app links before deletion. Odoo transactions guarantee that if
            # settlement.unlink() fails, all these writes are rolled back as well.
            rec.request_lines.filtered(
                lambda line: line.settlement_id == settlement
                or line.settlement_line_id.header_id == settlement
            ).write({
                'settlement_id': False,
                'settlement_line_id': False,
                'transferred': False,
            })

            # Only a draft settlement exclusively owned by this batch reaches here.
            settlement.unlink()

            rec.write({
                'state': 'approved',
                'settlement_id': False,
                'transfer_date': False,
            })

        return True

    def action_reopen(self):
        self._check_manager()
        self = self.with_context(driver_delivery_workflow_write=True)
        for rec in self:
            if rec.state not in ('done', 'review', 'approved', 'rejected', 'cancel'):
                raise ValidationError(
                    _('لا يمكن إعادة فتح الطلب في الحالة الحالية.')
                )

            # Any previous review becomes invalid once the file is reopened.
            rec.request_lines.with_context(
                driver_delivery_workflow_write=True
            ).write({
                'review_state': 'pending',
                'reject_reason': False,
                'gps_exception_approved': False,
                'gps_exception_reason': False,
                'gps_exception_user_id': False,
                'gps_exception_date': False,
            })

            now = rec.company_id._driver_app_local_now()
            is_past = (rec.year, int(rec.month_name)) < (now.year, now.month)
            rec.write({
                'state': 'draft',
                'review_user_id': False,
                'review_date': False,
                'approve_user_id': False,
                'approve_date': False,
                'app_manual_reopened': bool(is_past),
            })

    def action_cancel(self):
        self._check_manager()
        self = self.with_context(driver_delivery_workflow_write=True)
        for rec in self:
            if rec.state == 'transferred':
                raise ValidationError(
                    _('لا يمكن إلغاء طلب تم تحويله للحسبة.')
                )
            rec.write({'state': 'cancel'})

    def unlink(self):
        for rec in self:
            if rec.state != 'draft':
                raise ValidationError(
                    _('يمكن حذف الطلب فقط عندما يكون مفتوحاً.')
                )
        return super(StoreDriverRequestBatch, self).unlink()


class StoreDriverRequestLine(models.Model):
    _name = 'trnsp.store.driver.request.line'
    _description = 'تفاصيل توصيلات تطبيق السائق'
    _order = 'request_date desc, request_time desc, id desc'

    batch_id = fields.Many2one(
        'trnsp.store.driver.request.batch',
        string='ملف السائق',
        required=True,
        ondelete='cascade',
        index=True
    )
    driver_id = fields.Many2one(
        'hr.employee',
        string='السائق',
        related='batch_id.driver_id',
        store=True,
        readonly=True
    )
    company_id = fields.Many2one(
        'res.company',
        related='batch_id.company_id',
        store=True,
        readonly=True
    )
    month_name = fields.Selection(
        related='batch_id.month_name',
        store=True,
        readonly=True
    )
    year = fields.Integer(
        related='batch_id.year',
        store=True,
        readonly=True
    )

    mobile_uuid = fields.Char(
        string='UUID التطبيق',
        required=True,
        copy=False,
        readonly=True,
        default=lambda self: str(uuid.uuid4()),
        index=True
    )
    # No field default on purpose: existing rows stay empty (unknown origin).
    # create() sets 'manual' unless the API passes 'app'.
    entry_source = fields.Selection(
        [('app', 'تطبيق'), ('manual', 'يدوي')],
        string='المصدر',
        copy=False,
        readonly=True,
        index=True,
    )
    request_date = fields.Date(
        string='التاريخ',
        required=True,
        default=fields.Date.context_today
    )
    request_time = fields.Char(
        string='الوقت',
        required=True,
        help='الوقت بصيغة HH:MM:SS'
    )
    trip_sheet_image = fields.Binary(
        string='صورة شيت الرحلة',
        attachment=True,
        copy=False,
        readonly=True
    )
    trip_sheet_image_name = fields.Char(
        string='اسم صورة شيت الرحلة',
        copy=False,
        readonly=True
    )
    batch_state = fields.Selection(
        related='batch_id.state',
        string='حالة الملف',
        readonly=True,
    )
    trip_sheet_view_html = fields.Html(
        string='شيت الرحلة',
        compute='_compute_trip_sheet_view_html',
        sanitize=False,
        readonly=True
    )
    trip_sheet_preview_html = fields.Html(
        string='معاينة شيت الرحلة',
        compute='_compute_trip_sheet_preview_html',
        sanitize=False,
        readonly=True
    )
    server_received_at = fields.Datetime(
        string='وقت وصول الطلب للسيرفر',
        default=fields.Datetime.now,
        readonly=True
    )

    allowed_product_car_ids = fields.Many2many(
        'product.product',
        compute='_compute_allowed_product_car_ids',
        string='السيارات المسموحة'
    )
    product_car_id = fields.Many2one(
        'product.product',
        string='السيارة',
        domain="[('id','in',allowed_product_car_ids)]",
        required=True
    )
    source_path_ids = fields.Many2many(
        'trnsp.cars.areas',
        compute='_compute_source_path_ids',
        string='مصادر الشحن المسموحة'
    )
    source_path_id = fields.Many2one(
        'trnsp.cars.areas',
        string='مسار الشحن (المصدر)',
        required=True,
        domain="[('id','in',source_path_ids)]"
    )
    destination_path_ids = fields.Many2many(
        'trnsp.store.areas',
        compute='_compute_destination_path_ids',
        string='الوجهات المسموحة'
    )
    destination_path_id = fields.Many2one(
        'trnsp.store.areas',
        string='الوجهة',
        required=True
    )
    manual_destination_pricing_line_id = fields.Many2one(
        'trnsp.store.pricing.lines',
        string='الوجهة',
        compute='_compute_manual_destination_pricing_line_id',
        inverse='_inverse_manual_destination_pricing_line_id',
        store=False,
        copy=False,
        help='حقل واجهة للإدخال اليدوي فقط. يفلتر سجلات التسعير مباشرة حسب المصدر ثم يحفظ الوجهة في الحقل الأصلي.'
    )
    pricing_line_id = fields.Many2one(
        'trnsp.store.pricing.lines',
        string='إعداد المسار',
        readonly=True
    )

    driver_latitude = fields.Float(
        string='Latitude السائق',
        digits=(16, 7),
        required=True
    )
    driver_longitude = fields.Float(
        string='Longitude السائق',
        digits=(16, 7),
        required=True
    )
    destination_latitude = fields.Float(
        string='Latitude الوجهة',
        digits=(16, 7),
        readonly=True
    )
    destination_longitude = fields.Float(
        string='Longitude الوجهة',
        digits=(16, 7),
        readonly=True
    )
    allowed_radius = fields.Float(
        string='النطاق المسموح (متر)',
        readonly=True
    )
    gps_distance = fields.Float(
        string='البعد عن الوجهة (متر)',
        readonly=True
    )
    gps_valid = fields.Boolean(
        string='داخل نطاق GPS',
        readonly=True
    )
    gps_exception_approved = fields.Boolean(
        string='قبول استثنائي خارج النطاق',
        readonly=True,
        copy=False,
        default=False,
        help='يبقى GPS غير صالح كما هو، ويشير هذا الحقل فقط إلى أن مدير الطلبات وافق استثنائياً على التوصيلة.'
    )
    gps_exception_reason = fields.Text(
        string='سبب القبول الاستثنائي',
        readonly=True,
        copy=False
    )
    gps_exception_user_id = fields.Many2one(
        'res.users',
        string='اعتمد الاستثناء بواسطة',
        readonly=True,
        copy=False
    )
    gps_exception_date = fields.Datetime(
        string='تاريخ القبول الاستثنائي',
        readonly=True,
        copy=False
    )

    review_state = fields.Selection([
        ('pending', 'بانتظار المراجعة'),
        ('accepted', 'مقبول'),
        ('rejected', 'مرفوض'),
    ], string='نتيجة المراجعة',
        default='pending',
        required=True
    )

    @api.onchange('review_state')
    def _onchange_review_state_gps_guard(self):
        for rec in self:
            if rec.review_state == 'accepted' and not rec.gps_valid and not rec.gps_exception_approved:
                rec.review_state = 'pending'
                return {
                    'warning': {
                        'title': _('لا يمكن قبول التوصيلة'),
                        'message': _(
                            'هذه التوصيلة خارج نطاق GPS أو لا تحتوي على إعداد GPS صالح. '
                            'يجب رفضها أو تصحيح بيانات الموقع قبل قبولها.'
                        ),
                    }
                }

    @api.constrains('review_state', 'gps_valid', 'gps_exception_approved')
    def _check_accepted_requires_valid_gps(self):
        for rec in self:
            if rec.review_state == 'accepted' and not rec.gps_valid and not rec.gps_exception_approved:
                raise ValidationError(
                    _(
                        'لا يمكن حفظ التوصيلة كمقبولة لأنها خارج نطاق GPS '
                        'أو بدون إعداد GPS صالح.'
                    )
                )

    def _check_reviewer_access(self):
        if not self.env.user.has_group(
            'qimamhd_transportation_driver_delivery.group_driver_request_reviewer'
        ):
            raise AccessError(
                _('ليس لديك صلاحية مراجعة طلبات تطبيق السائقين.')
            )

    def _check_manager_access(self):
        if not self.env.user.has_group(
            'qimamhd_transportation_driver_delivery.group_driver_request_manager'
        ):
            raise AccessError(
                _('ليس لديك صلاحية مدير طلبات تطبيق السائقين لتنفيذ القبول الاستثنائي.')
            )

    def action_open_exception_accept(self):
        self.ensure_one()
        self._check_manager_access()
        if self.batch_id.state not in ('draft', 'done', 'review'):
            raise ValidationError(_('القبول الاستثنائي متاح فقط قبل اعتماد الملف.'))
        if self.gps_valid:
            raise ValidationError(_('هذه التوصيلة داخل نطاق GPS؛ استخدم زر القبول العادي.'))
        if self.review_state == 'accepted' and self.gps_exception_approved:
            raise ValidationError(_('هذه التوصيلة مقبولة استثنائياً بالفعل.'))
        return {
            'name': _('قبول استثنائي خارج النطاق'),
            'type': 'ir.actions.act_window',
            'res_model': 'trnsp.driver.delivery.exception.accept.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_line_id': self.id,
            },
        }

    @api.depends('trip_sheet_image')
    def _compute_trip_sheet_view_html(self):
        # Kept for backward compatibility with existing views/customizations.
        # Do not expose a direct /web/content download link anymore.
        for rec in self:
            if rec.trip_sheet_image and rec.id:
                rec.trip_sheet_view_html = '<span class="text-info">متاح للعرض</span>'
            else:
                rec.trip_sheet_view_html = '<span class="text-muted">—</span>'

    @api.depends('trip_sheet_image')
    def _compute_trip_sheet_preview_html(self):
        for rec in self:
            if rec.trip_sheet_image and rec.id:
                image_url = '/web/image?model=%s&amp;id=%s&amp;field=trip_sheet_image' % (
                    rec._name, rec.id
                )
                rec.trip_sheet_preview_html = (
                    '<div class="qimam-trip-viewer" dir="ltr">'
                    '<div class="qimam-trip-tools" role="toolbar" aria-label="أدوات معاينة شيت الرحلة">'
                    '<button type="button" data-trip-action="left" title="تدوير يسار">↶ 90°</button>'
                    '<button type="button" data-trip-action="right" title="تدوير يمين">↷ 90°</button>'
                    '<button type="button" data-trip-action="out" title="تصغير">−</button>'
                    '<span class="qimam-trip-percent">100%%</span>'
                    '<button type="button" data-trip-action="in" title="تكبير">+</button>'
                    '<button type="button" data-trip-action="fit" title="ملاءمة الشاشة">ملاءمة</button>'
                    '<button type="button" data-trip-action="reset" title="إعادة ضبط">إعادة ضبط</button>'
                    '<button type="button" data-trip-action="fullscreen" title="ملء الشاشة">⛶</button>'
                    '</div>'
                    '<div class="qimam-trip-stage" aria-label="اسحب الصورة للتحريك عند التكبير">'
                    '<img class="qimam-trip-image" src="%s" alt="شيت الرحلة" draggable="false"/>'
                    '</div></div>' % image_url
                )
            else:
                rec.trip_sheet_preview_html = (
                    '<div class="text-muted" style="text-align:center; padding:24px;">'
                    'لا توجد صورة مرفقة لهذه التوصيلة.'
                    '</div>'
                )

    def action_view_trip_sheet_image(self):
        """Open the trip-sheet image inline in an Odoo modal; never download it."""
        self.ensure_one()
        if not self.trip_sheet_image:
            raise ValidationError(_('لا توجد صورة شيت رحلة مرفقة لهذه التوصيلة.'))
        return {
            'name': _('معاينة شيت الرحلة'),
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(self.env.ref(
                'qimamhd_transportation_driver_delivery.trnsp_store_driver_request_line_trip_sheet_preview_form'
            ).id, 'form')],
            'target': 'new',
            'context': dict(self.env.context, create=False, edit=False),
        }

    def action_manage_trip_sheet_attachment(self):
        """Use one list-view action column: preview when present, upload when absent."""
        self.ensure_one()
        if self.trip_sheet_image:
            return self.action_view_trip_sheet_image()
        return self.action_add_trip_sheet_attachment()

    def action_add_trip_sheet_attachment(self):
        """Open a small upload dialog only when this delivery has no attachment."""
        self.ensure_one()
        if self.trip_sheet_image:
            raise ValidationError(_('يوجد مرفق لهذه التوصيلة بالفعل. احذف المرفق الحالي أولاً.'))
        return {
            'name': _('إضافة مرفق'),
            'type': 'ir.actions.act_window',
            'res_model': 'trnsp.driver.delivery.trip.sheet.attachment.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_line_id': self.id},
        }

    def action_delete_trip_sheet_attachment(self):
        """Remove only the trip-sheet attachment; keep all delivery/review data untouched."""
        self.ensure_one()
        self._check_reviewer_access()
        if self.trip_sheet_image:
            self.write({
                'trip_sheet_image': False,
                'trip_sheet_image_name': False,
            })
        return True

    def action_manage_accept_line(self):
        """Keep one list-view accept column while preserving the existing accept paths."""
        self.ensure_one()
        if self.gps_valid:
            return self.action_accept_line()
        return self.action_open_exception_accept()

    def action_accept_line(self):
        self._check_reviewer_access()
        for rec in self:
            if rec.batch_id.state not in ('draft', 'done', 'review'):
                raise ValidationError(
                    _('يمكن قبول التوصيلة فقط قبل اعتماد الملف.')
                )
            if not rec.gps_valid:
                raise ValidationError(
                    _(
                        'لا يمكن قبول هذه التوصيلة لأن موقع السائق خارج نطاق GPS '
                        'المسموح أو لأن إعداد GPS للوجهة غير صالح.'
                    )
                )
            rec.with_context(driver_delivery_workflow_write=True).write({
                'review_state': 'accepted',
                'reject_reason': False,
                'gps_exception_approved': False,
                'gps_exception_reason': False,
                'gps_exception_user_id': False,
                'gps_exception_date': False,
            })
        return True

    def action_reject_line(self):
        self._check_reviewer_access()
        for rec in self:
            if rec.batch_id.state not in ('draft', 'done', 'review'):
                raise ValidationError(
                    _('يمكن رفض التوصيلة فقط قبل اعتماد الملف.')
                )
            rec.with_context(driver_delivery_workflow_write=True).write({
                'review_state': 'rejected',
                'gps_exception_approved': False,
                'gps_exception_reason': False,
                'gps_exception_user_id': False,
                'gps_exception_date': False,
            })
        return True

    def action_reset_review_line(self):
        self._check_reviewer_access()
        for rec in self:
            if rec.batch_id.state not in ('draft', 'done', 'review'):
                raise ValidationError(
                    _('يمكن إعادة التوصيلة للمراجعة فقط قبل اعتماد الملف.')
                )
            rec.with_context(driver_delivery_workflow_write=True).write({
                'review_state': 'pending',
                'reject_reason': False,
                'gps_exception_approved': False,
                'gps_exception_reason': False,
                'gps_exception_user_id': False,
                'gps_exception_date': False,
            })
        return True
    reject_reason = fields.Char(
        string='سبب الرفض'
    )
    notes = fields.Char(
        string='ملاحظات السائق'
    )
    admin_notes = fields.Char(
        string='ملاحظات الإدارة'
    )

    settlement_id = fields.Many2one(
        'trnsp.store.drivers.requests',
        string='كشف الحسبة',
        readonly=True,
        copy=False
    )
    settlement_line_id = fields.Many2one(
        'trnsp.store.drivers.requests.lines',
        string='سطر الحسبة',
        readonly=True,
        copy=False
    )
    transferred = fields.Boolean(
        string='تم التحويل للحسبة',
        readonly=True,
        copy=False,
        default=False
    )

    _sql_constraints = [
        (
            'mobile_uuid_uniq',
            'unique(mobile_uuid)',
            'تنبيه: هذه التوصيلة تم إرسالها مسبقاً من التطبيق.'
        ),
    ]

    @api.model
    def default_get(self, fields_list):
        res = super(StoreDriverRequestLine, self).default_get(fields_list)
        if 'request_time' in fields_list and not res.get('request_time'):
            res['request_time'] = self._manual_current_time_value()
        batch_id = res.get('batch_id') or self.env.context.get('default_batch_id')
        if batch_id:
            batch = self.env['trnsp.store.driver.request.batch'].browse(batch_id).exists()
            if batch:
                defaults = self._manual_driver_defaults(batch)
                if 'product_car_id' in fields_list and not res.get('product_car_id'):
                    res['product_car_id'] = defaults.get('product_car_id')
                if 'source_path_id' in fields_list and not res.get('source_path_id'):
                    res['source_path_id'] = defaults.get('source_path_id')
                return res

        # Inline one2many rows can request defaults before the inverse batch_id
        # has been assigned. The parent view supplies only these IDs in context.
        driver_id = self.env.context.get('driver_app_parent_driver_id')
        company_id = self.env.context.get('driver_app_parent_company_id')
        if driver_id:
            Driver = self.env['hr.employee'].browse(driver_id).exists()
            Company = self.env['res.company'].browse(company_id).exists() if company_id else Driver.company_id
            Product = self.env['product.product'].sudo()
            domain = [('car_flag', '=', True), ('car_driver_name', '=', Driver.id)]
            if 'company_id' in Product._fields and Company:
                domain += ['|', ('company_id', '=', False), ('company_id', '=', Company.id)]
            car = Product.search(domain, limit=1)
            if car:
                if 'product_car_id' in fields_list and not res.get('product_car_id'):
                    res['product_car_id'] = car.id
                if (
                    'source_path_id' in fields_list
                    and not res.get('source_path_id')
                    and 'car_area_id' in car._fields
                    and car.car_area_id
                ):
                    Pricing = self.env['trnsp.store.pricing'].sudo()
                    pricing_domain = [('source_path_id', '=', car.car_area_id.id)]
                    if 'company_id' in Pricing._fields and Company:
                        pricing_domain += ['|', ('company_id', '=', False), ('company_id', '=', Company.id)]
                    if Pricing.search(pricing_domain, limit=1):
                        res['source_path_id'] = car.car_area_id.id
        return res

    @api.model
    def _manual_current_time_value(self, batch=None):
        """Return current HH:MM using the driver-app company timezone."""
        company = batch.company_id if batch and batch.company_id else self.env['res.company']
        if not company:
            company_id = self.env.context.get('driver_app_parent_company_id')
            if company_id:
                try:
                    company = self.env['res.company'].browse(int(company_id)).exists()
                except (TypeError, ValueError):
                    company = self.env['res.company']
        if not company:
            company = self.env.user.company_id
        if company and hasattr(company, '_driver_app_local_now'):
            return company._driver_app_local_now().strftime('%H:%M')
        return fields.Datetime.context_timestamp(
            self, fields.Datetime.from_string(fields.Datetime.now())
        ).strftime('%H:%M')

    @api.model
    def _manual_driver_defaults(self, batch):
        """Return safe car/source defaults for manually added app lines."""
        if not batch or not batch.driver_id:
            return {}
        Product = self.env['product.product'].sudo()
        domain = [('car_flag', '=', True), ('car_driver_name', '=', batch.driver_id.id)]
        if 'company_id' in Product._fields:
            domain += ['|', ('company_id', '=', False), ('company_id', '=', batch.company_id.id)]
        car = Product.search(domain, limit=1)
        if not car:
            return {}
        vals = {'product_car_id': car.id}
        if 'car_area_id' in car._fields and car.car_area_id:
            pricing_domain = [('source_path_id', '=', car.car_area_id.id)]
            Pricing = self.env['trnsp.store.pricing'].sudo()
            if 'company_id' in Pricing._fields:
                pricing_domain += ['|', ('company_id', '=', False), ('company_id', '=', batch.company_id.id)]
            if Pricing.search(pricing_domain, limit=1):
                vals['source_path_id'] = car.car_area_id.id
        return vals

    @api.onchange('batch_id')
    def _onchange_batch_manual_defaults(self):
        for rec in self:
            if not rec.batch_id:
                continue
            defaults = rec._manual_driver_defaults(rec.batch_id)
            if not rec.product_car_id and defaults.get('product_car_id'):
                rec.product_car_id = defaults['product_car_id']
            if not rec.source_path_id and defaults.get('source_path_id'):
                rec.source_path_id = defaults['source_path_id']

    def _manual_filter_driver_company(self):
        """Resolve driver/company for saved and unsaved inline manual rows.

        Inline one2many rows can exist before batch_id is assigned on the
        virtual record.  The parent form therefore passes the driver/company
        in context; saved records continue to use their batch as the authority.
        """
        self.ensure_one()
        driver = self.batch_id.driver_id
        company = self.batch_id.company_id
        if not driver:
            driver_id = self.env.context.get('driver_app_parent_driver_id')
            if driver_id:
                try:
                    driver = self.env['hr.employee'].browse(int(driver_id)).exists()
                except (TypeError, ValueError):
                    driver = self.env['hr.employee']
        if not company:
            company_id = self.env.context.get('driver_app_parent_company_id')
            if company_id:
                try:
                    company = self.env['res.company'].browse(int(company_id)).exists()
                except (TypeError, ValueError):
                    company = self.env['res.company']
        if not company and driver:
            company = driver.company_id
        return driver, company

    def _manual_assigned_car(self):
        """Return the driver's assigned/default car using the legacy assignment."""
        self.ensure_one()
        driver, company = self._manual_filter_driver_company()
        if not driver:
            return self.env['product.product']
        Product = self.env['product.product'].sudo()
        domain = [('car_flag', '=', True), ('car_driver_name', '=', driver.id)]
        if 'trailer_flag' in Product._fields:
            domain.append(('trailer_flag', '=', False))
        if 'company_id' in Product._fields and company:
            domain += ['|', ('company_id', '=', False), ('company_id', '=', company.id)]
        return Product.search(domain, limit=1)

    def _manual_allowed_cars(self):
        """Return cars allowed for this driver's manual-entry line.

        The driver's assigned car is authoritative for the operational area.
        Keep the legacy shared-company behavior (company_id=False) intact.
        """
        self.ensure_one()
        Product = self.env['product.product'].sudo()
        driver, company = self._manual_filter_driver_company()
        assigned_car = self._manual_assigned_car() if driver else Product
        if not assigned_car:
            return Product
        if 'car_area_id' not in Product._fields or not assigned_car.car_area_id:
            return assigned_car

        domain = [
            ('car_flag', '=', True),
            ('car_area_id', '=', assigned_car.car_area_id.id),
        ]
        if 'trailer_flag' in Product._fields:
            domain.append(('trailer_flag', '=', False))
        if 'company_id' in Product._fields and company:
            domain += ['|', ('company_id', '=', False), ('company_id', '=', company.id)]
        return Product.search(domain)

    def _manual_allowed_sources(self):
        """Return the single priced source/area allowed for manual entry."""
        self.ensure_one()
        Area = self.env['trnsp.cars.areas'].sudo()
        _driver, company = self._manual_filter_driver_company()
        assigned_car = self._manual_assigned_car()
        if (
            not assigned_car
            or 'car_area_id' not in assigned_car._fields
            or not assigned_car.car_area_id
        ):
            return Area

        Pricing = self.env['trnsp.store.pricing'].sudo()
        domain = [('source_path_id', '=', assigned_car.car_area_id.id)]
        if 'company_id' in Pricing._fields and company:
            domain += ['|', ('company_id', '=', False), ('company_id', '=', company.id)]
        return assigned_car.car_area_id if Pricing.search(domain, limit=1) else Area

    def _manual_allowed_destinations(self, source=None):
        """Return destinations configured for the current source.

        Manual-entry destination filtering deliberately uses pricing *lines* as
        the single source of truth.  This avoids depending on a computed field
        on ``trnsp.store.areas`` or on web-client context/name_search timing in
        editable one2many rows.
        """
        self.ensure_one()
        Destination = self.env['trnsp.store.areas'].sudo()
        source = source or self.source_path_id
        if not source:
            return Destination.browse([])

        # The manual source is already restricted by the driver's car area.
        # Re-check it here so RPC/onchange paths use the same rule.
        allowed_sources = self._manual_allowed_sources()
        if source not in allowed_sources:
            return Destination.browse([])

        _driver, company = self._manual_filter_driver_company()
        PricingLine = self.env['trnsp.store.pricing.lines'].sudo()
        domain = [('header_id.source_path_id', '=', source.id)]
        if company and 'company_id' in self.env['trnsp.store.pricing']._fields:
            domain += [
                '|',
                ('header_id.company_id', '=', False),
                ('header_id.company_id', '=', company.id),
            ]

        return PricingLine.search(domain).mapped('destination_path_id')

    @api.depends('batch_id.driver_id', 'batch_id.company_id')
    def _compute_allowed_product_car_ids(self):
        for rec in self:
            rec.allowed_product_car_ids = [(6, 0, rec._manual_allowed_cars().ids)]

    @api.depends('batch_id.driver_id', 'batch_id.company_id')
    def _compute_source_path_ids(self):
        for rec in self:
            rec.source_path_ids = [(6, 0, rec._manual_allowed_sources().ids)]

    @api.depends(
        'source_path_id',
        'destination_path_id',
        'pricing_line_id',
        'batch_id.company_id'
    )
    def _compute_manual_destination_pricing_line_id(self):
        PricingLine = self.env['trnsp.store.pricing.lines'].sudo()
        for rec in self:
            candidate = rec.pricing_line_id
            if (
                candidate
                and candidate.header_id.source_path_id == rec.source_path_id
                and candidate.destination_path_id == rec.destination_path_id
            ):
                rec.manual_destination_pricing_line_id = candidate
                continue

            candidate = PricingLine.browse([])
            if rec.source_path_id and rec.destination_path_id:
                domain = [
                    ('header_id.source_path_id', '=', rec.source_path_id.id),
                    ('destination_path_id', '=', rec.destination_path_id.id),
                ]
                _driver, company = rec._manual_filter_driver_company()
                if company and 'company_id' in self.env['trnsp.store.pricing']._fields:
                    domain += [
                        '|',
                        ('header_id.company_id', '=', False),
                        ('header_id.company_id', '=', company.id),
                    ]
                candidate = PricingLine.search(domain, limit=1)
            rec.manual_destination_pricing_line_id = candidate

    def _inverse_manual_destination_pricing_line_id(self):
        for rec in self.with_context(driver_delivery_workflow_write=True):
            line = rec.manual_destination_pricing_line_id
            if line:
                rec.destination_path_id = line.destination_path_id
                rec.pricing_line_id = line

    @api.onchange('manual_destination_pricing_line_id')
    def _onchange_manual_destination_pricing_line_id(self):
        for rec in self:
            line = rec.manual_destination_pricing_line_id
            rec.destination_path_id = line.destination_path_id if line else False
            rec.pricing_line_id = line or False
            rec._load_destination_gps()
            rec._calculate_gps()

    @api.depends('source_path_id', 'batch_id.driver_id', 'batch_id.company_id')
    def _compute_destination_path_ids(self):
        for rec in self:
            destination_ids = rec._manual_allowed_destinations(rec.source_path_id).ids
            rec.destination_path_ids = [(6, 0, destination_ids)]

    @api.onchange('source_path_id')
    def _onchange_source_path_id(self):
        self.destination_path_id = False
        self.manual_destination_pricing_line_id = False
        self.pricing_line_id = False
        self.destination_latitude = 0.0
        self.destination_longitude = 0.0
        self.allowed_radius = 0.0
        self.gps_distance = 0.0
        self.gps_valid = False

        source_ids = self._manual_allowed_sources().ids
        destination_ids = self._manual_allowed_destinations(self.source_path_id).ids
        # Force the virtual editable-one2many row to carry the exact list used
        # by the XML domain immediately; do not wait for a later recompute.
        self.destination_path_ids = [(6, 0, destination_ids)]
        return {
            'domain': {
                'source_path_id': [('id', 'in', source_ids or [0])],
                'destination_path_id': [('id', 'in', destination_ids or [0])],
            }
        }

    @api.onchange('product_car_id', 'batch_id')
    def _onchange_available_source_paths(self):
        allowed_cars = self._manual_allowed_cars()
        allowed_sources = self._manual_allowed_sources()
        allowed_car_ids = allowed_cars.ids
        source_ids = allowed_sources.ids

        if self.product_car_id and self.product_car_id not in allowed_cars:
            self.product_car_id = False

        # Every allowed car belongs to the driver's assigned operational area.
        # Keep source synchronized with the selected/default car and clear a
        # stale destination whenever the source changes.
        car_source = (
            self.product_car_id.car_area_id
            if self.product_car_id
            and 'car_area_id' in self.product_car_id._fields
            and self.product_car_id.car_area_id
            else False
        )
        if car_source and car_source in allowed_sources:
            if self.source_path_id != car_source:
                self.source_path_id = car_source
                self.destination_path_id = False
                self.manual_destination_pricing_line_id = False
        elif self.source_path_id and self.source_path_id not in allowed_sources:
            self.source_path_id = False
            self.destination_path_id = False
            self.manual_destination_pricing_line_id = False

        destination_ids = self._manual_allowed_destinations(self.source_path_id).ids
        self.destination_path_ids = [(6, 0, destination_ids)]
        if self.destination_path_id and self.destination_path_id.id not in destination_ids:
            self.destination_path_id = False

        return {
            'domain': {
                'product_car_id': [('id', 'in', allowed_car_ids or [0])],
                'source_path_id': [('id', 'in', source_ids or [0])],
                'destination_path_id': [('id', 'in', destination_ids or [0])],
            }
        }

    @api.onchange('source_path_id', 'destination_path_id')
    def _onchange_destination_path_id(self):
        for rec in self:
            rec._load_destination_gps()
            rec._calculate_gps()

    def _load_destination_gps(self):
        for rec in self.with_context(driver_delivery_workflow_write=True):
            rec.pricing_line_id = False
            rec.destination_latitude = 0.0
            rec.destination_longitude = 0.0
            rec.allowed_radius = 0.0

            if not rec.source_path_id or not rec.destination_path_id:
                continue

            pricing_line = self.env['trnsp.store.pricing.lines'].sudo().search([
                ('header_id.source_path_id', '=', rec.source_path_id.id),
                ('destination_path_id', '=', rec.destination_path_id.id),
            ], limit=1)

            if not pricing_line:
                continue

            rec.pricing_line_id = pricing_line.id

            # Preserve legacy fields and their existing data.
            # Business mapping confirmed for this module:
            # gbs_from -> destination latitude
            # gbs_to   -> destination longitude
            rec.destination_latitude = pricing_line.gbs_from
            rec.destination_longitude = pricing_line.gbs_to
            rec.allowed_radius = pricing_line.gps_radius

    @api.onchange(
        'driver_latitude',
        'driver_longitude',
        'destination_latitude',
        'destination_longitude',
        'allowed_radius'
    )
    def _onchange_driver_gps(self):
        for rec in self:
            rec._calculate_gps()

    def _calculate_gps(self):
        for rec in self.with_context(driver_delivery_workflow_write=True):
            rec.gps_distance = 0.0
            rec.gps_valid = False

            if (
                not rec.driver_latitude
                or not rec.driver_longitude
                or not rec.destination_latitude
                or not rec.destination_longitude
            ):
                continue

            if not (
                -90.0 <= rec.driver_latitude <= 90.0
                and -180.0 <= rec.driver_longitude <= 180.0
                and -90.0 <= rec.destination_latitude <= 90.0
                and -180.0 <= rec.destination_longitude <= 180.0
            ):
                continue

            distance = rec._distance_meters(
                rec.driver_latitude,
                rec.driver_longitude,
                rec.destination_latitude,
                rec.destination_longitude
            )

            rec.gps_distance = distance
            rec.gps_valid = (
                rec.allowed_radius > 0
                and distance <= rec.allowed_radius
            )

    @api.model
    def _distance_meters(self, lat1, lon1, lat2, lon2):
        radius = 6371000.0
        phi1 = math.radians(lat1)
        phi2 = math.radians(lat2)
        delta_phi = math.radians(lat2 - lat1)
        delta_lambda = math.radians(lon2 - lon1)

        a = (
            math.sin(delta_phi / 2.0) ** 2
            + math.cos(phi1)
            * math.cos(phi2)
            * math.sin(delta_lambda / 2.0) ** 2
        )
        c = 2.0 * math.atan2(
            math.sqrt(a),
            math.sqrt(1.0 - a)
        )
        return radius * c

    @api.model
    def _normalize_request_time_value(self, value):
        if not value or not isinstance(value, str):
            return value
        value = value.strip()
        match = re.match(r'^(\d{1,2}):(\d{2})(?::(\d{2}))?$', value)
        if not match:
            return value
        hour, minute, second = match.groups()
        normalized = '%02d:%s' % (int(hour), minute)
        if second is not None:
            normalized += ':' + second
        return normalized

    @api.constrains('request_time')
    def _check_request_time(self):
        time_pattern = re.compile(
            r'^([01]\d|2[0-3]):[0-5]\d(:[0-5]\d)?$'
        )
        for rec in self:
            if rec.request_time and not time_pattern.match(rec.request_time):
                raise ValidationError(
                    _('صيغة الوقت غير صحيحة. استخدم HH:MM أو HH:MM:SS.')
                )

    @api.constrains('driver_latitude', 'driver_longitude')
    def _check_driver_coordinates(self):
        for rec in self:
            if not (-90.0 <= rec.driver_latitude <= 90.0):
                raise ValidationError(
                    _('Latitude السائق يجب أن يكون بين -90 و 90.')
                )
            if not (-180.0 <= rec.driver_longitude <= 180.0):
                raise ValidationError(
                    _('Longitude السائق يجب أن يكون بين -180 و 180.')
                )

    @api.constrains(
        'request_date',
        'batch_id',
        'product_car_id',
        'source_path_id',
        'destination_path_id'
    )
    def _check_line_period_and_route(self):
        for rec in self:
            if rec.request_date and rec.batch_id:
                request_month = '%02d' % rec.request_date.month
                request_year = rec.request_date.year

                if request_month != rec.batch_id.month_name:
                    raise ValidationError(
                        _('تاريخ التوصيلة لا ينتمي إلى الشهر المحدد في ملف السائق.')
                    )
                if request_year != rec.batch_id.year:
                    raise ValidationError(
                        _('تاريخ التوصيلة لا ينتمي إلى السنة المحددة في ملف السائق.')
                    )

            # UI domains are only convenience. Re-derive the same rules
            # server-side so RPC/import cannot bypass driver area/company.
            if rec.batch_id and rec.batch_id.driver_id:
                allowed_cars = rec._manual_allowed_cars()
                allowed_sources = rec._manual_allowed_sources()

                if rec.product_car_id and rec.product_car_id not in allowed_cars:
                    raise ValidationError(
                        _('السيارة المحددة ليست من سيارات منطقة سيارة السائق أو لا تتبع الشركة المسموحة.')
                    )

                if rec.source_path_id and rec.source_path_id not in allowed_sources:
                    raise ValidationError(
                        _('مصدر الشحن يجب أن يطابق منطقة سيارة السائق المحددة.')
                    )

                if rec.source_path_id and rec.destination_path_id:
                    allowed_destinations = rec._manual_allowed_destinations(rec.source_path_id)
                    if rec.destination_path_id not in allowed_destinations:
                        raise ValidationError(
                            _('الوجهة المحددة غير مرتبطة بمصدر الشحن المحدد في شاشة التسعيرات أو لا تتبع الشركة المسموحة.')
                        )
            else:
                # Preserve the legacy validation for incomplete historical rows.
                if rec.source_path_id:
                    pricing_header = self.env['trnsp.store.pricing'].sudo().search([
                        ('source_path_id', '=', rec.source_path_id.id)
                    ], limit=1)
                    if not pricing_header:
                        raise ValidationError(
                            _('مصدر الشحن المحدد غير موجود في شاشة التسعيرات.')
                        )

                if rec.source_path_id and rec.destination_path_id:
                    pricing_line = self.env['trnsp.store.pricing.lines'].sudo().search([
                        ('header_id.source_path_id', '=', rec.source_path_id.id),
                        ('destination_path_id', '=', rec.destination_path_id.id),
                    ], limit=1)
                    if not pricing_line:
                        raise ValidationError(
                            _('الوجهة المحددة غير مرتبطة بمصدر الشحن المحدد في شاشة التسعيرات.')
                        )

    @api.model
    def create(self, vals):
        if not self._line_system_write_allowed() and (
            vals.get('transferred') or vals.get('settlement_id') or vals.get('settlement_line_id')
        ):
            raise AccessError(_('ربط التوصيلة بالتسوية يتم فقط من زر التحويل.'))
        if vals.get('entry_source') not in ('app', 'manual'):
            vals['entry_source'] = 'manual'
        if vals.get('request_time'):
            vals['request_time'] = self._normalize_request_time_value(vals['request_time'])

        batch = self.env['trnsp.store.driver.request.batch'].browse(
            vals.get('batch_id')
        )

        if not vals.get('request_time'):
            vals['request_time'] = self._manual_current_time_value(
                batch if batch and batch.exists() else None
            )

        if batch and batch.exists():
            defaults = self._manual_driver_defaults(batch)
            vals.setdefault('product_car_id', defaults.get('product_car_id'))
            vals.setdefault('source_path_id', defaults.get('source_path_id'))
            # Do not leave explicit False defaults behind; required-field errors
            # should remain Odoo's normal behavior when no safe default exists.
            if not vals.get('product_car_id'):
                vals.pop('product_car_id', None)
            if not vals.get('source_path_id'):
                vals.pop('source_path_id', None)

        if batch and batch.state != 'draft':
            raise ValidationError(
                _('لا يمكن إضافة توصيلات جديدة لأن ملف السائق غير مفتوح.')
            )

        # Serialize creates for the same driver across API and manual Odoo entry.
        # The row lock is held until transaction commit, preventing two simultaneous
        # requests from both passing the daily-limit check.
        if batch and batch.exists() and batch.company_id.driver_app_one_delivery_per_day:
            self.env.cr.execute('SELECT id FROM hr_employee WHERE id = %s FOR UPDATE', (batch.driver_id.id,))
            request_date = vals.get('request_date') or fields.Date.context_today(self)
            if isinstance(request_date, str):
                request_date = fields.Date.from_string(request_date)
            existing = self.sudo().search([
                ('driver_id', '=', batch.driver_id.id),
                ('company_id', '=', batch.company_id.id),
                ('request_date', '=', fields.Date.to_string(request_date)),
            ], limit=1)
            if existing:
                raise ValidationError(_('يسمح إعداد الشركة بتوصيلة واحدة فقط لكل سائق في اليوم المحدد.'))

        rec = super(StoreDriverRequestLine, self).create(vals)
        rec._load_destination_gps()
        rec._calculate_gps()
        return rec

    # Computed by the module (GPS check, pricing, settlement transfer); never
    # typed by a reviewer.
    _SYSTEM_LINE_FIELDS = {
        'gps_valid', 'gps_distance', 'allowed_radius',
        'destination_latitude', 'destination_longitude', 'pricing_line_id',
        'transferred', 'settlement_id', 'settlement_line_id',
    }

    def _line_system_write_allowed(self):
        return bool(
            self.env.su
            or self.env.context.get('driver_delivery_workflow_write')
            or self.env.user.has_group(
                'qimamhd_transportation_driver_delivery.group_driver_request_manager'
            )
        )

    def write(self, vals):
        if vals.get('request_time'):
            vals['request_time'] = self._normalize_request_time_value(vals['request_time'])

        protected_fields = {
            'request_date',
            'request_time',
            'product_car_id',
            'source_path_id',
            'destination_path_id',
            'driver_latitude',
            'driver_longitude',
            'mobile_uuid',
        }

        if 'entry_source' in vals:
            raise ValidationError(_('لا يمكن تعديل مصدر التوصيلة.'))

        if (
            self._SYSTEM_LINE_FIELDS.intersection(vals.keys())
            and not self._line_system_write_allowed()
        ):
            raise AccessError(
                _('نتيجة GPS والتسعيرة وربط التسوية تُحسب من النظام ولا تُعدّل يدويًا.')
            )

        trip_sheet_before = {}
        if 'trip_sheet_image' in vals:
            for rec in self:
                had_image = bool(rec.trip_sheet_image)
                # Adding to an empty line is always allowed; removing or
                # replacing an existing sheet only before review starts.
                if had_image and rec.batch_id.state not in ('draft', 'done'):
                    raise ValidationError(
                        _('لا يمكن حذف أو استبدال صورة شيت الرحلة بعد بدء المراجعة.')
                    )
                trip_sheet_before[rec.id] = had_image

        if {'driver_latitude', 'driver_longitude'}.intersection(vals.keys()):
            if self.filtered(lambda rec: rec.entry_source == 'app'):
                raise ValidationError(
                    _('لا يمكن تعديل إحداثيات السائق في توصيلة مسجّلة من التطبيق.')
                )

        if protected_fields.intersection(vals.keys()):
            for rec in self:
                if rec.batch_id.state != 'draft':
                    raise ValidationError(
                        _('لا يمكن تعديل بيانات التوصيلة بعد بدء المراجعة.')
                    )

        # Workflow buttons are intentionally available in every pre-approval state.
        # Keep protected review fields guarded, while allowing the rejection reason
        # to be completed before approval after pressing Reject.
        protected_review_fields = {
            'review_state',
            'gps_exception_approved', 'gps_exception_reason',
            'gps_exception_user_id', 'gps_exception_date',
        }
        if (
            protected_review_fields.intersection(vals.keys())
            and not self.env.context.get('driver_delivery_workflow_write')
        ):
            for rec in self:
                if rec.batch_id.state != 'review':
                    raise ValidationError(
                        _('نتيجة المراجعة يمكن تعديلها مباشرة فقط أثناء حالة قيد المراجعة.')
                    )

        if 'reject_reason' in vals and not self.env.context.get('driver_delivery_workflow_write'):
            for rec in self:
                if rec.batch_id.state in ('approved', 'rejected', 'transferred', 'cancel'):
                    raise ValidationError(
                        _('لا يمكن تعديل سبب الرفض بعد اعتماد الملف أو إغلاقه.')
                    )

        if 'admin_notes' in vals:
            for rec in self:
                if rec.batch_id.state not in ('review', 'approved'):
                    raise ValidationError(
                        _('ملاحظات الإدارة يمكن تعديلها فقط أثناء المراجعة أو بعد الاعتماد.')
                    )

        if vals.get('gps_exception_approved') or self.env.context.get('driver_delivery_exception_accept'):
            if not self.env.user.has_group(
                'qimamhd_transportation_driver_delivery.group_driver_request_manager'
            ):
                raise AccessError(_('القبول الاستثنائي خارج النطاق متاح لمدير طلبات تطبيق السائقين فقط.'))

        if vals.get('review_state') == 'accepted':
            invalid_gps = self.filtered(lambda rec: not rec.gps_valid)
            if invalid_gps:
                exception_ok = (
                    self.env.context.get('driver_delivery_exception_accept')
                    and vals.get('gps_exception_approved')
                    and vals.get('gps_exception_reason')
                    and vals.get('gps_exception_user_id')
                    and vals.get('gps_exception_date')
                )
                if not exception_ok:
                    raise ValidationError(
                        _(
                            'لا يمكن قبول توصيلة خارج نطاق GPS بالقبول العادي. '
                            'يجب على مدير الطلبات استخدام القبول الاستثنائي مع إدخال السبب.'
                        )
                    )

        if vals.get('review_state') == 'rejected' and not vals.get('reject_reason'):
            # Inline tree may send the reason in a separate write; final approval
            # still enforces it, so do not block the first selection change.
            pass

        result = super(StoreDriverRequestLine, self).write(vals)

        gps_fields = {
            'driver_latitude',
            'driver_longitude',
            'source_path_id',
            'destination_path_id',
        }
        if gps_fields.intersection(vals.keys()):
            self._load_destination_gps()
            self._calculate_gps()

        if trip_sheet_before:
            for rec in self:
                had_image = trip_sheet_before.get(rec.id)
                has_image = bool(vals.get('trip_sheet_image'))
                if had_image and has_image:
                    body = _('تم استبدال صورة شيت الرحلة للتوصيلة رقم %s.') % rec.id
                elif has_image:
                    body = _('تمت إضافة صورة شيت الرحلة للتوصيلة رقم %s.') % rec.id
                elif had_image:
                    body = _('تم حذف صورة شيت الرحلة من التوصيلة رقم %s.') % rec.id
                else:
                    continue
                rec.batch_id.message_post(body=body)

        return result

    def unlink(self):
        for rec in self:
            if rec.batch_id.state != 'draft':
                raise ValidationError(
                    _('لا يمكن حذف التوصيلة بعد بدء المراجعة.')
                )
        return super(StoreDriverRequestLine, self).unlink()
