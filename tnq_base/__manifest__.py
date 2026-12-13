{
    'name': 'Optimize Base',
    'version': '20.0.1.0.0',
    'category': 'Hidden',
    'summary': 'Shared access levels, top menu and dashboard data-source contract for the Optimize apps',
    'author': 'TNQ',
    'license': 'LGPL-3',
    'depends': ['base', 'web', 'mail'],
    'data': [
        'security/tnq_security.xml',
        'security/ir.access.csv',
        'views/tnq_menus.xml',
        'views/tnq_dashboard_source_views.xml',
    ],
    'installable': True,
    'application': False,
}
