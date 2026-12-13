from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDashboardSource(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Source = cls.env['tnq.dashboard.source']
        cls.src_count = cls.Source.create({
            'name': 'Partners', 'code': 'test.partner_count', 'res_model': 'res.partner',
            'measure': '__count', 'domain': "[('name', '=like', 'OPTC%')]",
        })

    def test_number(self):
        self.env['res.partner'].create([{'name': 'OPTC%s' % i} for i in range(3)])
        payload = self.src_count.get_data()
        self.assertEqual(payload['type'], 'number')
        self.assertEqual(payload['value'], 3)

    def test_groupby_chart(self):
        payload = self.src_count.get_data({'groupby': 'country_id', 'limit': 5})
        self.assertEqual(payload['type'], 'chart')
        self.assertEqual(len(payload['labels']), len(payload['datasets'][0]['data']))

    def test_method_name_guard(self):
        with self.assertRaises(ValidationError):
            self.Source.create({'name': 'Bad', 'code': 'bad', 'res_model': 'res.partner',
                                'source_type': 'method', 'method_name': 'unlink'})

    def test_group_restriction(self):
        self.src_count.group_ids = self.env.ref('base.group_system')
        user = self.env['res.users'].create({'name': 'U', 'login': 'tnq_u',
                                             'group_ids': [(6, 0, [self.env.ref('base.group_user').id])]})
        with self.assertRaises(AccessError):
            self.src_count.with_user(user).get_data()
        self.assertNotIn('test.partner_count',
                         [s['code'] for s in self.Source.with_user(user).get_available_sources()])

    def test_datetime_last_day_included(self):
        src = self.Source.create({'name': 'Partners by create', 'code': 'test.partner_created',
                                  'res_model': 'res.partner', 'domain': "[('name', '=like', 'OPTD%')]",
                                  'date_field': 'create_date'})
        p = self.env['res.partner'].create({'name': 'OPTD1'})
        self.env.cr.execute("UPDATE res_partner SET create_date = '2026-01-31 18:30:00' WHERE id = %s", [p.id])
        self.env.invalidate_all()
        payload = src.get_data({'date_from': '2026-01-01', 'date_to': '2026-01-31'})
        self.assertEqual(payload['value'], 1)
        self.assertEqual(payload['previous'], 0)
