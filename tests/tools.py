# This file is part of Tryton.  The COPYRIGHT file at the top level of
# this repository contains the full copyright notices and license terms.
from functools import partial
from unittest.mock import patch

from proteus import Model, Wizard
from proteus.config import get_config
from trytond.modules.company.tests.tools import get_company
from trytond.pool import Pool
from trytond.tests.test_tryton import DB_NAME, USER, activate_module
from trytond.tests.tools import activate_modules
from trytond.transaction import Transaction


class AccountEsTestMixin:
    """Prepare Spanish territories before ModuleTestCase activates account_es."""

    @classmethod
    def setUpClass(cls):
        with patch.multiple(cls, module='country', extras=None):
            super().setUpClass()
        with Transaction().start(DB_NAME, USER):
            pool = Pool()
            Country = pool.get('country.country')
            Subdivision = pool.get('country.subdivision')
            spain = Country(name='Spain', code='ES', code3='ESP')
            spain.subdivisions = [
                Subdivision(name='Ceuta', code='ES-CE'),
                Subdivision(name='Melilla', code='ES-ML'),
                Subdivision(name='Canarias', code='ES-CN'),
                ]
            spain.save()
        modules = [cls.module, *(cls.extras or [])]
        activate_module(modules, lang=cls.language)


def activate_es_modules(modules, *setup):
    """Load Spanish territories before account_es imports its tax rules."""
    activate = partial(_activate_with_spain, sorted(modules))
    return activate_modules('country', activate, *setup)


def _activate_with_spain(modules, config):
    Country = Model.get('country.country', config=config)
    spain = Country(name='Spain', code='ES', code3='ESP')
    spain.subdivisions.new(name='Ceuta', code='ES-CE')
    spain.subdivisions.new(name='Melilla', code='ES-ML')
    spain.subdivisions.new(name='Canarias', code='ES-CN')
    spain.save()

    Module = Model.get('ir.module', config=config)
    records = Module.find([('name', 'in', modules)])
    missing = set(modules) - {record.name for record in records}
    assert not missing, f"Modules not found: {', '.join(sorted(missing))}"
    Module.click(records, 'activate')
    Wizard('ir.module.activate_upgrade', config=config).execute('upgrade')
    Model.reset(config)


def create_chart(company=None, account_code_digits=8, config=None):
    "Create chart of accounts"
    if config is None:
        config = get_config()

    AccountConf = Model.get('account.configuration')
    AccountTemplate = Model.get('account.account.template', config=config)
    ModelData = Model.get('ir.model.data', config=config)

    if not company:
        company = get_company(config=config)

    chart_id = ModelData.get_id('account_es', 'pgc_0', config.context)

    account_conf = AccountConf(1)
    if hasattr(AccountConf, 'default_account_code_digits'):
        account_conf.default_account_code_digits = account_code_digits
    account_conf.save()

    account_template = AccountTemplate(chart_id)

    create_chart = Wizard('account.create_chart', config=config)
    create_chart.execute('account')
    create_chart.form.account_template = account_template
    create_chart.form.company = company
    create_chart.execute('create_account')

    accounts = get_accounts(company, config=config)

    if accounts['receivable'].party_required:
        create_chart.form.account_receivable = accounts['receivable']
    if accounts['payable'].party_required:
        create_chart.form.account_payable = accounts['payable']
    create_chart.execute('create_properties')
    return create_chart


def get_accounts(company=None, config=None):
    "Return accounts per kind"
    if config is None:
        config = get_config()

    Account = Model.get('account.account', config=config)
    ModelData  = Model.get('ir.model.data', config=config)

    pgc_570_id = ModelData.get_id('account_es', 'pgc_570_child',
        config.context)
    pgc_4700_id = ModelData.get_id('account_es', 'pgc_4700_child',
        config.context)

    if not company:
        company = get_company(config=config)
    accounts = {}
    accounts['receivable'], = Account.find([
            ('type.receivable', '=', True),
            ('company', '=', company.id),
            ], limit=1)
    accounts['payable'], = Account.find([
            ('type.payable', '=', True),
            ('company', '=', company.id),
            ], limit=1)
    accounts['revenue'], = Account.find([
            ('type.revenue', '=', True),
            ('company', '=', company.id),
            ], limit=1)
    accounts['expense'], = Account.find([
            ('type.expense', '=', True),
            ('company', '=', company.id),
            ], limit=1)
    accounts['cash'], = Account.find([
            ('company', '=', company.id),
            ('template', '=', pgc_570_id),
            ], limit=1)
    accounts['tax'], = Account.find([
            ('company', '=', company.id),
            ('template', '=', pgc_4700_id),
            ], limit=1)
    return accounts


def create_tax(rate, company=None, config=None):
    "Create a tax of rate"
    if config is None:
        config = get_config()

    Tax = Model.get('account.tax', config=config)

    if not company:
        company = get_company(config=config)

    accounts = get_accounts(company, config=config)

    tax = Tax()
    tax.name = 'Tax %s' % rate
    tax.description = tax.name
    tax.type = 'percentage'
    tax.rate = rate
    tax.invoice_account = accounts['tax']
    tax.credit_note_account = accounts['tax']
    tax.tax_kind = 'vat'
    return tax

def get_taxes(company=None, config=None):
    "Return accounts per kind"
    if config is None:
        config = get_config()

    Account = Model.get('account.tax', config=config)
    ModelData = Model.get('ir.model.data', config=config)

    iva_rep_21_id = ModelData.get_id('account_es', 'iva_rep_21', config.context)
    iva_X21_compras_bc_id = ModelData.get_id('account_es', 'iva_X21_compras_bc', config.context)
    iva_rep_10_id = ModelData.get_id('account_es', 'iva_rep_10', config.context)
    iva_X10_compras_bc_id = ModelData.get_id('account_es', 'iva_X10_compras_bc', config.context)

    if not company:
        company = get_company()
    taxes = {}
    taxes['customer_tax'], = Account.find([
            ('template', '=', iva_rep_21_id),
            ('company', '=', company.id),
            ], limit=1)
    taxes['supplier_tax'], = Account.find([
            ('template', '=', iva_X21_compras_bc_id),
            ('company', '=', company.id),
            ], limit=1)
    taxes['customer_tax_10'], = Account.find([
            ('template', '=', iva_rep_10_id),
            ('company', '=', company.id),
            ], limit=1)
    taxes['supplier_tax_10'], = Account.find([
            ('template', '=', iva_X10_compras_bc_id),
            ('company', '=', company.id),
            ], limit=1)
    return taxes

def get_tax(code, company=None, config=None):
    if config is None:
        config = get_config()

    Tax = Model.get('account.tax')
    ModelData = Model.get('ir.model.data', config=config)

    if not company:
        company = get_company()

    tax_id = ModelData.get_id('account_es', code, config.context)

    assert tax_id, f'Tax template {code} not found'
    taxes = Tax.find([
        ('template', '=', tax_id),
        ('company', '=', company),
        ], limit=1)
    assert taxes, f'Tax {code} not found in company {company.rec_name}'
    return taxes[0]
