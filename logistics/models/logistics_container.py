import logging
from datetime import timedelta

from odoo import api, fields, models
from odoo.fields import Command

from .logistics_container_child_state import CONTAINER_STATE_SELECTION

_logger = logging.getLogger(__name__)

TRANSPORT_UNIT_SELECTION = [
    ('container', 'Container'),
    ('truck', 'Truck'),
    ('bulk_vessel', 'Bulk Vessel'),
]


class LogisticsContainer(models.Model):
    _name = 'logistics.container'
    _description = 'Shipping Container'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'
    _rec_names_search = ['name', 'container_number']
    _sql_constraints = [
        ('container_number_unique', 'UNIQUE(container_number)',
         'Container No. must be unique.'),
    ]

    name = fields.Char(
        string='Reference', required=True, copy=False,
        readonly=True, default='New',
    )
    transport_unit = fields.Selection(
        selection=TRANSPORT_UNIT_SELECTION,
        string='Transport Unit', tracking=True,
    )
    container_number = fields.Char(string='Container No.', tracking=True, copy=False)
    container_type = fields.Selection(
        selection=[
            ('20', '20ft'),
            ('40', '40ft'),
            ('other', 'Other'),
        ],
        string='Container Type', tracking=True,
    )

    bill_lading_id = fields.Many2one('logistics.bill.lading', string='Bill of Lading', tracking=True)
    requisition_ids = fields.Many2many(
        'purchase.requisition',
        'logistics_container_requisition_rel',
        'container_id', 'requisition_id',
        string='Purchase Agreements', tracking=True,
    )
    purchase_order_id = fields.Many2one(
        'purchase.order', string='Purchase Order', tracking=True,
    )

    forwarder_id = fields.Many2one(
        'res.partner', string='Forwarder',
        related='bill_lading_id.forwarder_id', store=True,
    )
    vessel = fields.Char(
        string='Vessel',
        related='bill_lading_id.vessel', store=True,
    )
    port_of_loading_id = fields.Many2one(
        'logistics.port', string='Port From',
        related='bill_lading_id.port_of_loading_id', store=True,
    )
    port_of_discharge_id = fields.Many2one(
        'logistics.port', string='Port To',
        related='bill_lading_id.port_of_discharge_id', store=True,
    )
    departure_date = fields.Date(
        string='Departure Date',
        related='bill_lading_id.departure_date', store=True,
    )
    arrival_date = fields.Date(
        string='Arriving Date',
        related='bill_lading_id.arrival_date', store=True,
    )
    invoice_no = fields.Char(string='Invoice No.', tracking=True)
    invoice_date = fields.Date(string='Invoice Date', tracking=True)
    wh_arriving_date = fields.Date(string='WH Arriving Date', tracking=True)
    readiness_date = fields.Date(string='Readiness Date', tracking=True)
    eeta_date = fields.Date(
        string='EETA', compute='_compute_eeta_date', store=True,
        help='Arriving Date if set, otherwise Readiness Date + 75 days.',
    )
    port_exiting_date = fields.Date(string='Port Exiting Date', tracking=True)
    antrepo_arrival_date = fields.Date(string='Antrepo Arrival Date', tracking=True)
    declaration_type_id = fields.Many2one(
        'logistics.declaration.type', string='Declaration Type', tracking=True,
    )
    destination_country_id = fields.Many2one(
        'res.country', string='Destination Country', tracking=True,
    )
    dest_city_id = fields.Many2one(
        'res.country.state', string='Destination City', tracking=True,
    )

    ship_fee_amount = fields.Monetary(
        string='Shipping Fee', currency_field='ship_fee_currency_id', tracking=True,
    )
    ship_fee_currency_id = fields.Many2one(
        'res.currency', string='Ship Fee Currency',
        default=lambda self: self.env.company.currency_id,
    )
    extra_fee_payment_term_id = fields.Many2one(
        'account.payment.term', string='Extra Fee Payment Terms', tracking=True,
    )

    currency_id = fields.Many2one(
        'res.currency', string='Currency',
        default=lambda self: self.env.company.currency_id,
    )
    amount_subtotal = fields.Monetary(
        string='Subtotal', compute='_compute_amount_totals',
        store=True, currency_field='currency_id',
    )
    amount_total = fields.Monetary(
        string='Total', compute='_compute_amount_totals',
        store=True, currency_field='currency_id',
    )

    container_line_ids = fields.One2many(
        'logistics.container.line', 'container_id', string='Container Lines',
    )
    company_id = fields.Many2one(
        'res.company', string='Company', required=True,
        default=lambda self: self.env.company,
    )

    state = fields.Selection(
        selection=CONTAINER_STATE_SELECTION,
        string='Status', default='purchase', required=True,
        copy=False, tracking=True,
    )
    child_state_id = fields.Many2one(
        'logistics.container.child.state', string='Child State',
        required=True, tracking=True,
        default=lambda self: self._first_child_state('purchase'),
    )

    # --- Computed counts ---
    line_count = fields.Integer(compute='_compute_line_count')
    has_remaining_allocation = fields.Boolean(
        compute='_compute_has_remaining_allocation',
        store=True,
    )

    @api.model
    def default_get(self, fields_list):
        defaults = super().default_get(fields_list)
        if 'requisition_ids' in fields_list and not defaults.get('requisition_ids'):
            bill_lading_id = defaults.get('bill_lading_id') or self.env.context.get('default_bill_lading_id')
            if bill_lading_id:
                bill_lading = self.env['logistics.bill.lading'].browse(bill_lading_id)
                if bill_lading.requisition_ids:
                    defaults['requisition_ids'] = [Command.set(bill_lading.requisition_ids.ids)]
        return defaults

    def _compute_display_name(self):
        for rec in self:
            rec.display_name = rec.container_number or rec.name

    @api.model
    def _first_child_state(self, state):
        """First child state (in the model's _order) for the given parent state."""
        return self.env['logistics.container.child.state'].search(
            [('parent_state', '=', state)], limit=1,
        )

    @api.onchange('state')
    def _onchange_state(self):
        if self.child_state_id.parent_state != self.state:
            self.child_state_id = self._first_child_state(self.state)

    @api.onchange('requisition_ids')
    def _onchange_requisition_ids(self):
        # self.container_line_ids is empty in onchange for saved containers —
        # the client only sends dirty fields; untouched One2many lines are absent.
        # Use _origin (saved DB record) as the reliable source.
        origin_lines = (
            self.env['logistics.container.line'].search(
                [('container_id', '=', self._origin.id)]
            )
            if self._origin.id
            else self.env['logistics.container.line']
        )
        covered_pairs = {
            (line.requisition_id.id, line.product_id.id)
            for line in (origin_lines | self.container_line_ids)
            if line.requisition_id and line.product_id
        }
        _logger.info(
            "[container %s] onchange_requisition_ids: origin_id=%s "
            "virtual_lines=%d origin_lines=%d covered_pairs=%s reqs=%s",
            self.name or 'NEW', self._origin.id,
            len(self.container_line_ids), len(origin_lines),
            covered_pairs, self.requisition_ids.mapped('name'),
        )

        new_lines = self.env['logistics.container.line']
        for req in self.requisition_ids:
            # In onchange, Many2many records are virtual copies; req.id = NewId.
            # Use _origin.id to get the actual integer DB ID.
            req_id = req._origin.id
            if not req_id or not req.line_ids:
                continue
            domain = [('requisition_id', '=', req_id)]
            if self._origin.id:
                domain.append(('container_id', '!=', self._origin.id))
            other_lines = self.env['logistics.container.line'].search(domain)
            used_qty = {}
            for ol in other_lines:
                pid = ol.product_id.id
                used_qty[pid] = used_qty.get(pid, 0.0) + ol.product_qty

            for line in req.line_ids:
                pid = line.product_id.id
                if (req_id, pid) in covered_pairs:
                    _logger.info(
                        "[container %s] req=%s product=%s COVERED skip",
                        self.name or 'NEW', req.name, line.product_id.name,
                    )
                    continue
                remaining = line.product_qty - used_qty.get(pid, 0.0)
                # Still add the line even when fully (or over) allocated elsewhere —
                # it starts at 0 so the user can knowingly raise it via the
                # container.line "Confirm Over Quantity" action instead of the
                # product silently never appearing on this container.
                qty = max(remaining, 0.0)
                _logger.info(
                    "[container %s] req=%s product=%s ADDING qty=%.2f (remaining=%.2f)",
                    self.name or 'NEW', req.name, line.product_id.name, qty, remaining,
                )
                new_lines |= self.env['logistics.container.line'].new({
                    'product_id': pid,
                    'product_qty': qty,
                    'product_uom_id': line.product_uom_id.id,
                    'sku_price': line.price_unit,
                    'requisition_id': req_id,
                    'sku_weight': line.product_id.weight or 0.0,
                })

        if new_lines:
            self.container_line_ids = self.container_line_ids | new_lines

    @api.onchange('container_line_ids')
    def _onchange_container_line_ids(self):
        if not self.requisition_ids:
            return

        req_product_ids = set(
            line.product_id.id
            for req in self.requisition_ids
            for line in req.line_ids
            if line.product_id
        )

        for line in self.container_line_ids:
            if line.product_id and line.product_id.id not in req_product_ids:
                return {
                    'warning': {
                        'title': 'Product Not in Deal',
                        'message': (
                            f'"{line.product_id.display_name}" is not listed in any '
                            f'selected deal. It will be saved as-is.'
                        ),
                    }
                }

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code(
                    'logistics.container') or 'New'
            if not vals.get('child_state_id'):
                vals['child_state_id'] = self._first_child_state(
                    vals.get('state') or 'purchase').id
        records = super().create(vals_list)
        bls = records.mapped('bill_lading_id').filtered(bool)
        records._sync_bl_requisitions(bls)
        return records

    def write(self, vals):
        # Line refs start with the container number ('False' while it has none):
        # remember each container's current prefix so it can be swapped below.
        old_ref_prefixes = {
            container.id: f"{container.container_number or 'False'}/"
            for container in self
        } if vals.get('container_number') else {}

        # Keep Status and Child State consistent when they're written outside the
        # form onchange (list multi-edit, imports): a child state implies its parent.
        if vals.get('child_state_id') and 'state' not in vals:
            child = self.env['logistics.container.child.state'].browse(vals['child_state_id'])
            vals = dict(vals, state=child.parent_state)

        needs_sync = 'bill_lading_id' in vals or 'requisition_ids' in vals
        old_bls = {
            container.id: container.bill_lading_id
            for container in self
        } if needs_sync else {}

        result = super().write(vals)

        # Status changed without a matching child state → first child of the new status.
        if 'state' in vals:
            mismatched = self.filtered(lambda c: c.child_state_id.parent_state != c.state)
            for state in set(mismatched.mapped('state')):
                mismatched.filtered(lambda c: c.state == state).write(
                    {'child_state_id': self._first_child_state(state).id},
                )

        # Sync internal_ref ('<container number>/<agreement>/<seq>') with the new number
        for container in self.filtered(lambda c: c.id in old_ref_prefixes):
            old_prefix = old_ref_prefixes[container.id]
            new_prefix = f'{container.container_number}/'
            if old_prefix == new_prefix:
                continue
            for line in container.container_line_ids:
                if line.internal_ref and line.internal_ref.startswith(old_prefix):
                    line.internal_ref = new_prefix + line.internal_ref[len(old_prefix):]

        if needs_sync and not self.env.context.get('from_bl_req_sync'):
            bls = self.env['logistics.bill.lading']
            for container in self:
                if container.bill_lading_id:
                    bls |= container.bill_lading_id
                old_bl = old_bls.get(container.id)
                if old_bl and old_bl != container.bill_lading_id:
                    bls |= old_bl
            self._sync_bl_requisitions(bls)

        return result

    def _sync_bl_requisitions(self, bls):
        for bl in bls:
            bl.requisition_ids = bl.container_ids.requisition_ids
            for req in bl.requisition_ids:
                if bl not in req.bill_lading_ids:
                    req.bill_lading_ids = [Command.link(bl.id)]

    def copy(self, default=None):
        self.ensure_one()
        default = dict(default or {})
        default['container_line_ids'] = [(5,)]
        new_container = super().copy(default)

        ContainerLine = self.env['logistics.container.line']
        new_lines = []
        for line in self.container_line_ids:
            vals = {
                'product_id': line.product_id.id,
                'product_qty': line.product_qty,
                'product_uom_id': line.product_uom_id.id,
                'sku_price': line.sku_price,
                'requisition_id': line.requisition_id.id,
                'sku_weight': line.sku_weight,
            }
            req_line = (
                line.requisition_id.line_ids.filtered(
                    lambda l: l.product_id == line.product_id
                )[:1]
                if line.requisition_id and line.product_id
                else self.env['purchase.requisition.line']
            )
            if req_line:
                other_lines = ContainerLine.search([
                    ('requisition_id', '=', line.requisition_id.id),
                    ('product_id', '=', line.product_id.id),
                ])
                used_qty = sum(other_lines.mapped('product_qty'))
                remaining = req_line.product_qty - used_qty
                if remaining <= 0:
                    continue
                vals['product_qty'] = min(line.product_qty, remaining)
            new_lines.append((0, 0, vals))

        if new_lines:
            new_container.write({'container_line_ids': new_lines})
        return new_container


    @api.depends(
        'container_line_ids.subtotal',
        'ship_fee_amount',
    )
    def _compute_amount_totals(self):
        for rec in self:
            rec.amount_subtotal = sum(rec.container_line_ids.mapped('subtotal'))
            rec.amount_total = (
                rec.amount_subtotal
                + (rec.ship_fee_amount or 0.0)
            )

    @api.depends('arrival_date', 'readiness_date')
    def _compute_eeta_date(self):
        for rec in self:
            rec.eeta_date = rec.arrival_date or (
                rec.readiness_date and rec.readiness_date + timedelta(days=75))

    @api.depends('container_line_ids')
    def _compute_line_count(self):
        for rec in self:
            rec.line_count = len(rec.container_line_ids)

    @api.depends('requisition_ids', 'requisition_ids.remaining_qty')
    def _compute_has_remaining_allocation(self):
        for container in self:
            container.has_remaining_allocation = any(
                req.remaining_qty > 0 for req in container.requisition_ids
            )

    def action_view_lines(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Container Lines',
            'res_model': 'logistics.container.line',
            'view_mode': 'list,form',
            'domain': [('container_id', '=', self.id)],
            'context': {'default_container_id': self.id},
        }
