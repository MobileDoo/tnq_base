"""Dashboard data-source contract shared by every Optimize module.

A *source* is a named, reusable query that a dashboard widget can display.
Other modules (KPI, Finance, Skills/CV, industry packs) declare sources as data
records; the dashboard module only renders them. That keeps those modules free
of any dependency on the dashboard UI.

Two kinds of source:

* ``read_group``: generic aggregation on any model (domain + measure + groupby),
  run with the *viewer's* access rights, so record rules always apply.
* ``method``: Python provider. ``res_model`` must define a method named
  ``method_name`` that starts with ``_tnq_dash_`` and has the signature
  ``def _tnq_dash_xxx(self, params) -> dict`` (called on an empty recordset of
  ``res_model`` with the viewer's environment). The provider is responsible
  for applying the viewer's scope (see ``res.users._tnq_scope_*`` in
  tnq_project_base) when it reads data with sudo().

Every source returns a *payload* dict; see PAYLOAD SPEC in docs/design.md:

    {"type": "number", "value": 12.5, "previous": 10.0, "format": "percent",
     "unit": "%", "currency_id": 2, "trend": [..], "target": 15, "help": ".."}
    {"type": "chart", "chart": "bar|line|area|pie|doughnut|stacked_bar|hbar",
     "labels": [..], "datasets": [{"label": "..", "data": [..]}], "format": ".."}
    {"type": "table", "columns": [{"key": "..", "label": "..", "format": ".."}],
     "rows": [{..}], "action": {...optional act_window to open}}
    {"type": "gauge", "value": 72, "min": 0, "max": 100,
     "thresholds": [{"value": 60, "color": "danger"}, ...], "format": ".."}
    {"type": "text", "html": "<p>..</p>"}

Common params passed to every source (all optional):
    date_from, date_to (ISO date strings), company_ids (list), department_id,
    employee_id, project_id, limit, plus anything from default_params and the
    widget's own config.
"""
import json
import logging
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.fields import Domain
from odoo.tools.safe_eval import safe_eval

_logger = logging.getLogger(__name__)

PAYLOAD_TYPES = [
    ('number', 'Number / KPI card'),
    ('chart', 'Chart'),
    ('table', 'Table'),
    ('gauge', 'Gauge'),
    ('text', 'Text'),
]
VALUE_FORMATS = [
    ('integer', 'Integer'),
    ('float', 'Decimal'),
    ('percent', 'Percent'),
    ('currency', 'Currency'),
    ('duration', 'Hours'),
]


class OptDashboardSource(models.Model):
    _name = 'tnq.dashboard.source'
    _description = 'Dashboard data source'
    _order = 'category, sequence, name'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True, help="Stable technical identifier, e.g. 'kpi.team_utilization'.")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    category = fields.Char(
        default='General', translate=True,
        help="Grouping shown in the widget library (e.g. Manufacturing, Delivery, Finance, KPI, People).",
    )
    description = fields.Text(translate=True)
    source_type = fields.Selection(
        [('read_group', 'Aggregation on a model'), ('method', 'Python provider')],
        required=True, default='read_group',
    )
    payload_type = fields.Selection(PAYLOAD_TYPES, required=True, default='number',
                                    help="Default shape of the data; widgets may render read_group sources differently.")
    res_model = fields.Char(string='Model', required=True)
    method_name = fields.Char(help="Provider method on the model, must start with '_tnq_dash_'.")
    domain = fields.Char(default='[]', help="Domain (evaluated with uid, today, date_from, date_to).")
    measure = fields.Char(default='__count', help="Field to aggregate, e.g. 'amount_total:sum' or '__count'.")
    groupby = fields.Char(help="Optional groupby, e.g. 'state' or 'date_order:month'.")
    date_field = fields.Char(help="Date field filtered by the dashboard date range.")
    value_format = fields.Selection(VALUE_FORMATS, default='integer')
    default_params = fields.Text(default='{}', help="JSON object merged into params before the call.")
    group_ids = fields.Many2many(
        'res.groups', string='Allowed groups',
        help="If set, only members of these groups can add or see widgets using this source.",
    )

    _code_uniq = models.Constraint('UNIQUE(code)', 'The source code must be unique.')

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------
    @api.constrains('source_type', 'method_name', 'res_model')
    def _check_method(self):
        for src in self:
            if src.res_model not in self.env:
                raise ValidationError(self.env._("Unknown model %s", src.res_model))
            if src.source_type == 'method':
                if not src.method_name or not src.method_name.startswith('_tnq_dash_'):
                    raise ValidationError(self.env._("Provider methods must start with '_tnq_dash_'."))

    @api.constrains('default_params')
    def _check_default_params(self):
        for src in self:
            try:
                value = json.loads(src.default_params or '{}')
            except ValueError as e:
                raise ValidationError(self.env._("Default parameters must be valid JSON: %s", e))
            if not isinstance(value, dict):
                raise ValidationError(self.env._("Default parameters must be a JSON object."))

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def _tnq_user_allowed(self, user=None):
        self.ensure_one()
        user = user or self.env.user
        return not self.group_ids or bool(self.group_ids & user.all_group_ids)

    @api.model
    def get_available_sources(self):
        """Sources the current user may use, for the widget library."""
        sources = self.search([])
        return [
            {
                'id': s.id, 'code': s.code, 'name': s.name, 'category': s.category or 'General',
                'description': s.description or '', 'payload_type': s.payload_type,
                'source_type': s.source_type, 'value_format': s.value_format,
            }
            for s in sources if s._tnq_user_allowed()
        ]

    def get_data(self, params=None):
        """Return the payload for this source, computed as the current user."""
        self.ensure_one()
        if not self._tnq_user_allowed():
            raise AccessError(self.env._("You are not allowed to use the data source %s.", self.name))
        merged = dict(json.loads(self.default_params or '{}'))
        merged.update(params or {})
        if self.source_type == 'method':
            payload = self._get_data_method(merged)
        else:
            payload = self._get_data_read_group(merged)
        payload.setdefault('format', self.value_format)
        return payload

    @api.model
    def get_data_by_code(self, code, params=None):
        source = self.search([('code', '=', code)], limit=1)
        if not source:
            raise UserError(self.env._("Unknown dashboard source %s", code))
        return source.get_data(params)

    # ------------------------------------------------------------------
    # Implementations
    # ------------------------------------------------------------------
    def _get_data_method(self, params):
        model = self.env[self.res_model]
        method = getattr(model, self.method_name, None)
        if not callable(method):
            raise UserError(self.env._("Provider %s.%s does not exist.", self.res_model, self.method_name))
        return method(params)

    def _eval_domain(self, params):
        ctx = {
            'uid': self.env.uid,
            'user': self.env.user,
            'today': fields.Date.context_today(self),
            'date_from': params.get('date_from'),
            'date_to': params.get('date_to'),
            'company_ids': params.get('company_ids') or self.env.companies.ids,
        }
        domain = Domain(safe_eval(self.domain or '[]', ctx))
        if self.date_field:
            field = self.env[self.res_model]._fields.get(self.date_field)
            if params.get('date_from'):
                domain &= Domain(self.date_field, '>=', params['date_from'])
            if params.get('date_to'):
                if field is not None and field.type == 'datetime':
                    # inclusive last day: everything before the next midnight
                    end = fields.Date.to_date(params['date_to']) + timedelta(days=1)
                    domain &= Domain(self.date_field, '<', fields.Date.to_string(end))
                else:
                    domain &= Domain(self.date_field, '<=', params['date_to'])
        if params.get('extra_domain'):
            domain &= Domain(params['extra_domain'])
        return domain

    def _get_data_read_group(self, params):
        model = self.env[self.res_model]  # viewer's rights: record rules apply
        domain = self._eval_domain(params)
        measure = params.get('measure') or self.measure or '__count'
        groupby = params.get('groupby', self.groupby)
        if groupby:
            limit = params.get('limit') or 12
            groups = model._read_group(domain, [groupby], [measure], limit=limit,
                                       order=params.get('order'))
            labels, data = [], []
            for key, value in groups:
                labels.append(self._label(key))
                data.append(value or 0)
            return {
                'type': 'chart',
                'chart': params.get('chart') or 'bar',
                'labels': labels,
                'datasets': [{'label': self.name, 'data': data}],
            }
        [(value,)] = model._read_group(domain, [], [measure])
        payload = {'type': 'number', 'value': value or 0}
        # previous period comparison when a date range is given
        if self.date_field and params.get('date_from') and params.get('date_to'):
            prev = self._previous_range(params['date_from'], params['date_to'])
            prev_params = dict(params, date_from=prev[0], date_to=prev[1])
            [(prev_value,)] = model._read_group(self._eval_domain(prev_params), [], [measure])
            payload['previous'] = prev_value or 0
        return payload

    @staticmethod
    def _previous_range(date_from, date_to):
        start, end = fields.Date.to_date(date_from), fields.Date.to_date(date_to)
        span = end - start
        prev_end = start - timedelta(days=1)
        return fields.Date.to_string(prev_end - span), fields.Date.to_string(prev_end)

    @staticmethod
    def _label(key):
        if isinstance(key, models.BaseModel):
            return key.display_name or ''
        if key is False or key is None:
            return 'None'
        if hasattr(key, 'isoformat'):
            return key.isoformat()
        return str(key)
