
# This file is part of Tryton.  The COPYRIGHT file at the top level of
# this repository contains the full copyright notices and license terms.

from datetime import date
from unittest.mock import patch
from trytond.tests.test_tryton import (
    DB_NAME, USER, ModuleTestCase, activate_module, with_transaction)
from trytond.pool import Pool
from trytond.pyson import Eval
from trytond.transaction import Transaction
from trytond.modules.company.tests import create_company, set_company, CompanyTestMixin
from trytond.modules.account_es.tests.tax_result import tax_result
from trytond.modules.account.tests import get_fiscalyear
from trytond.modules.account_invoice.tests import set_invoice_sequences
from trytond.modules.currency.tests import create_currency, add_currency_rate
from decimal import Decimal


def create_chart(company, tax=False):
    pool = Pool()
    AccountTemplate = pool.get('account.account.template')
    ModelData = pool.get('ir.model.data')
    CreateChart = pool.get('account.create_chart', type='wizard')
    Account = pool.get('account.account')

    template = AccountTemplate(ModelData.get_id(
            'account_es', 'pgc_0'))

    session_id, _, _ = CreateChart.create()
    create_chart = CreateChart(session_id)
    create_chart.account.account_template = template
    create_chart.account.company = company
    create_chart.transition_create_account()
    create_chart.properties.company = company
    properties_state = create_chart.states['properties']
    for name, value in properties_state.get_defaults(
            create_chart, 'properties',
            list(create_chart.properties._fields.keys())).items():
        if name in create_chart.properties._fields:
            setattr(create_chart.properties, name, value)
    if not create_chart.properties.account_receivable:
        receivable, = Account.search([
                ('type.receivable', '=', True),
                ('party_required', '=', True),
                ('company', '=', company.id),
                ], limit=1)
        create_chart.properties.account_receivable = receivable
    if not create_chart.properties.account_payable:
        payable, = Account.search([
                ('type.payable', '=', True),
                ('party_required', '=', True),
                ('company', '=', company.id),
                ], limit=1)
        create_chart.properties.account_payable = payable
    create_chart.transition_create_properties()


def get_tax(xml_id):
    pool = Pool()
    ModelData = pool.get('ir.model.data')
    AccountTax = pool.get('account.tax')
    AccountTaxTemplate = pool.get('account.tax.template')

    data, = ModelData.search([
            ('module', '=', 'account_es'),
            ('fs_id', '=', xml_id),
            ], limit=1)
    template = AccountTaxTemplate(data.db_id)
    tax, = AccountTax.search([('template', '=', template.id)], limit=1)
    return (template, tax)


def get_codes(xml_ids):
    pool = Pool()
    ModelData = pool.get('ir.model.data')
    TaxCodeTemplate = pool.get('account.tax.code.template')

    datas = ModelData.search([
            ('module', '=', 'account_es'),
            ('fs_id', 'in', xml_ids),
            ])
    res = {}
    for data in datas:
        res[TaxCodeTemplate(data.db_id)] = data.fs_id
    return res


class AccountEsTestCase(CompanyTestMixin, ModuleTestCase):
    'Test AccountEs module'
    module = 'account_es'
    extras = ['account_payment', 'account_product_accounting']

    @classmethod
    def setUpClass(cls):
        # The tax rules look up Spain and its subdivisions during activation.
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
        activate_module([cls.module, *cls.extras], lang=cls.language)

    @with_transaction()
    def test_party_identifier_default_type(self):
        Identifier = Pool().get('party.identifier')

        self.assertEqual(Identifier.default_type(), 'es_vat')
        self.assertEqual(
            Identifier.default_get(['type'], with_rec_name=False)['type'],
            'es_vat')

    @with_transaction()
    def test_invoice_tax_identifier_domain_types(self):
        """Test Spanish identifier types are in invoice domains."""
        Invoice = Pool().get('account.invoice')
        spanish_types = {'es_dni', 'es_cae', 'es_cif', 'es_nie'}

        for field_name in ['tax_identifier', 'party_tax_identifier']:
            with self.subTest(field=field_name):
                domain = Invoice._fields[field_name].domain
                type_domain = next(
                    clause for clause in domain
                    if clause[:2] == ('type', 'in'))
                self.assertLessEqual(spanish_types, set(type_domain[2]))

    @with_transaction()
    def test_invoice_spanish_tax_identifiers_on_change_party(self):
        """Test Spanish identifiers are selected when changing the party."""
        pool = Pool()
        Company = pool.get('company.company')
        Invoice = pool.get('account.invoice')
        Party = pool.get('party.party')
        Identifier = pool.get('party.identifier')
        identifiers = {
            'es_dni': '54362315K',
            'es_cae': 'ES00008V1488Q',
            'es_cif': 'J99216582',
            'es_nie': 'X2482300W',
            }

        base_company = create_company()
        for type_, code in identifiers.items():
            with self.subTest(type=type_):
                company_party, party = Party.create([{
                            'name': 'Company Party',
                            'addresses': [('create', [{}])],
                            }, {
                            'name': 'Party',
                            'addresses': [('create', [{}])],
                            }])
                company = Company(
                    party=company_party, currency=base_company.currency)
                company.save()
                company_identifier, party_identifier = Identifier.create([{
                            'party': company_party.id,
                            'type': type_,
                            'code': code,
                            }, {
                            'party': party.id,
                            'type': type_,
                            'code': code,
                            }])

                invoice = Invoice(company=company, party=party)
                invoice.on_change_party()

                self.assertEqual(invoice.tax_identifier, company_identifier)
                self.assertEqual(
                    invoice.party_tax_identifier, party_identifier)

    @with_transaction()
    def test_account_product_accounting_domain(self):
        'Test account_expense domain for product template accounting'
        pool = Pool()
        ProductTemplate = pool.get('product.template')
        ProductTemplateAccount = pool.get('product.template.account')
        AccountType = pool.get('account.account.type')

        if hasattr(AccountType, 'fixed_asset'):
            expected_type_domain = ['OR',
                [
                    ('type.supplier_balance', '=', True),
                    ('type.fixed_asset', '=', False),
                    ],
                ('type.expense', '=', True),
                ]
        else:
            expected_type_domain = ['OR',
                ('type.expense', '=', True),
                ('type.supplier_balance', '=', True),
                ]

        self.assertEqual(ProductTemplate.account_expense.domain, [
                ('company', '=', Eval('context', {}).get('company', -1)),
                expected_type_domain,
                ])
        self.assertEqual(ProductTemplateAccount.account_expense.domain, [
                ('company', '=', Eval('company', -1)),
                expected_type_domain,
                ])

    @with_transaction()
    def test_account_chart(self):
        'Test creation of minimal chart of accounts'
        create_company()
        # with set_company(company):
        #     create_chart(company, tax=True)

    @with_transaction()
    def test_taxes(self):
        pool = Pool()
        FiscalYear = pool.get('account.fiscalyear')
        Journal = pool.get('account.journal')
        Account = pool.get('account.account')
        Party = pool.get('party.party')
        PaymentTerm = pool.get('account.invoice.payment_term')
        Invoice = pool.get('account.invoice')
        InvoiceLine = pool.get('account.invoice.line')
        Address = pool.get('party.address')
        TaxCode = pool.get('account.tax.code')
        cursor = Transaction().connection.cursor()
        historical_tax_dates = {
            'irpf_45': date(2020, 12, 31),
            'irpf_sale_45': date(2020, 12, 31),
            'iva_sop_5': date(2024, 9, 30),
            }

        company = create_company()
        with set_company(company):
            create_chart(company, tax=True)

        party = Party(name='Party')
        party.save()
        address, = Address.create([{
                    'party': party.id,
                    'street': 'St sample, 15',
                    'city': 'City',
                    }])

        cu1 = create_currency('cu1')
        add_currency_rate(cu1, Decimal("1.0"))

        term, = PaymentTerm.create([{
            'name': 'cash',
            'lines': [
                ('create', [{
                            'sequence': 0,
                            'type': 'remainder',
                            'relativedeltas': [('create', [{
                                            'days': 30,
                                            },
                                        ]),
                                ],
                }])]}])

        with set_company(company):
            fiscalyear = get_fiscalyear(company)
            fiscalyear = set_invoice_sequences(fiscalyear)
            fiscalyear.save()
            FiscalYear.create_period([fiscalyear])

            journal_revenue, = Journal.search([
                    ('code', '=', 'REV'),
                    ])
            journal_expense, = Journal.search([
                    ('code', '=', 'EXP'),
                    ])
            revenue, = Account.search([
                    ('type.revenue', '=', True),
                    ('code', 'like', '7000%'),
                    ], limit=1)
            receivable, = Account.search([
                    ('type.receivable', '=', True),
                    ('code', 'like', '430%')
                    ], limit=1)
            expense, = Account.search([
                    ('type.expense', '=', True),
                    ('code', 'like', '600%')
                    ], limit=1)
            payable, = Account.search([
                    ('type.payable', '=', True),
                    ('code', 'like', '400%')
                    ], limit=1)

            # with set_company(company):
            with Transaction().set_context(
                    periods=[x.id for x in fiscalyear.periods]):
                count = 0
                for key in sorted(tax_result.keys()):
                    count += 1
                    xml_tax, tax_name = key
                    # print('%s (%s)     %s/%s' % (tax_name, xml_tax, count,
                    #         len(tax_result.keys())), file=sys.stderr)
                    for type_ in sorted(tax_result[key].keys()):
                        in_out, credit_invoice = type_
                        # print('- %s %s' % (credit_invoice, in_out),
                        #     file=sys.stderr)
                        invoice = Invoice()
                        invoice.type = in_out
                        invoice.state = 'draft'
                        invoice.currency = cu1
                        invoice.company = company
                        if in_out == 'in':
                            invoice.account = payable
                        else:
                            invoice.account = receivable
                        invoice.set_journal()

                        invoice.party = party
                        invoice.on_change_party()
                        invoice.payment_term = term
                        line = InvoiceLine()
                        line.currency = invoice.currency
                        line.company = invoice.company
                        line.type = 'line'
                        line.account = revenue if in_out == 'out' else expense
                        line.quantity = (1 if credit_invoice == 'invoice' else
                            -1)
                        line.unit_price = Decimal('100.00')
                        line.on_change_with_amount()
                        template, tax = get_tax(xml_tax)
                        line.taxes_date = historical_tax_dates.get(xml_tax)
                        line.taxes = [tax]
                        invoice.lines = [line]
                        invoice.invoice_date = date.today()
                        if in_out == 'in':
                            invoice.accounting_date = date.today()
                        invoice.on_change_lines()
                        invoice.save()
                        Invoice.post([invoice])
                        case = (tax.name, in_out, credit_invoice)
                        self.assertEqual(invoice.tax_amount,
                            tax_result[key][type_]['tax'], case)
                        self.assertEqual(invoice.untaxed_amount,
                            tax_result[key][type_]['base'], case)

                        xml_codes = list(
                            tax_result[key][type_]['codes'].keys())
                        template_codes = get_codes(xml_codes)
                        tax_code = TaxCode.search([
                                ('template', 'in', template_codes),
                                ])
                        res_codes = tax_result[key][type_]['codes']

                        txc = [template_codes[x.template] for x in tax_code]
                        self.assertEqual((set(txc) - set(res_codes.keys())),
                            set())

                        for tc in tax_code:
                            v = template_codes[tc.template]
                            amount = TaxCode.get_amount([tc],
                                res_codes[v][0])[tc.id]
                            self.assertEqual(amount, res_codes[v][1][1],
                                tc.name)

                        # Not TRUNCATE tables because SQLITE not support it
                        cursor.execute('DELETE FROM account_invoice')
                        cursor.execute('DELETE FROM account_invoice_line')
                        cursor.execute('DELETE FROM account_invoice_tax')
                        cursor.execute('DELETE FROM account_move')
                        cursor.execute('DELETE FROM account_move_line')
                        cursor.execute('DELETE FROM account_tax_line')
                        cursor.execute(
                            'DELETE FROM '
                            '"account_invoice-account_move_line"')
                        cursor.execute(
                            'DELETE FROM '
                            '"account_invoice_line-account_tax"')

    @with_transaction()
    def test_supplier_tax_deductible_rate_zero_with_account_category(self):
        pool = Pool()
        FiscalYear = pool.get('account.fiscalyear')
        Account = pool.get('account.account')
        Party = pool.get('party.party')
        PaymentTerm = pool.get('account.invoice.payment_term')
        Invoice = pool.get('account.invoice')
        InvoiceLine = pool.get('account.invoice.line')
        ProductCategory = pool.get('product.category')
        ProductTemplate = pool.get('product.template')
        Product = pool.get('product.product')
        ProductUom = pool.get('product.uom')
        Address = pool.get('party.address')

        company = create_company()
        with set_company(company):
            create_chart(company, tax=True)

        party = Party(name='Party')
        party.save()
        Address.create([{
            'party': party.id,
            'street': 'St sample, 15',
            'city': 'City',
        }])

        cu1 = create_currency('cu1')
        add_currency_rate(cu1, Decimal('1.0'))

        term, = PaymentTerm.create([{
            'name': 'cash',
            'lines': [('create', [{
                'sequence': 0,
                'type': 'remainder',
                'relativedeltas': [('create', [{
                    'days': 30,
                }])],
            }])],
        }])

        with set_company(company):
            fiscalyear = get_fiscalyear(company)
            fiscalyear = set_invoice_sequences(fiscalyear)
            fiscalyear.save()
            FiscalYear.create_period([fiscalyear])

            expense, = Account.search([
                ('type.expense', '=', True),
                ('code', 'like', '600%'),
            ], limit=1)
            payable, = Account.search([
                ('type.payable', '=', True),
                ('code', 'like', '400%'),
            ], limit=1)
            unit, = ProductUom.search([
                ('name', '=', 'Unit'),
            ], limit=1)
            _, tax = get_tax('iva_sop_21')

            category = ProductCategory(
                name='Non Deductible Purchase Category')
            category.accounting = True
            category.account_expense = expense
            category.supplier_taxes = [tax]
            category.supplier_taxes_deductible_rate = Decimal('0')
            category.save()

            template, = ProductTemplate.create([{
                'name': 'Non Deductible Purchase Product',
                'default_uom': unit.id,
                'type': 'service',
                'list_price': Decimal('100.00'),
                'account_category': category.id,
            }])
            product, = Product.create([{
                'template': template.id,
            }])

            with Transaction().set_context(
                    periods=[x.id for x in fiscalyear.periods]):
                invoice = Invoice(type='in')
                invoice.currency = cu1
                invoice.company = company
                invoice.account = payable
                invoice.set_journal()
                invoice.party = party
                invoice.on_change_party()
                invoice.payment_term = term

                line = InvoiceLine()
                line.invoice = invoice
                line.currency = invoice.currency
                line.company = invoice.company
                line.type = 'line'
                line.product = product
                line.on_change_product()
                line.quantity = 1
                line.unit_price = Decimal('100.00')
                amount = line.on_change_with_amount()

                self.assertEqual(line.taxes_deductible_rate, Decimal('0'))
                self.assertEqual({t.id for t in line.taxes}, {tax.id})
                self.assertEqual(amount, Decimal('121.00'))

                with self.subTest(deductible_rate='25%'):
                    line.taxes_deductible_rate = Decimal('0.25')
                    invoice_tax, = line._get_taxes().values()
                    self.assertEqual(invoice_tax.amount, Decimal('5.25'))
                line.taxes_deductible_rate = Decimal('0')

                invoice.lines = [line]
                invoice.invoice_date = date.today()
                invoice.accounting_date = date.today()
                invoice.on_change_lines()
                invoice.save()
                Invoice.post([invoice])

                self.assertEqual(invoice.untaxed_amount, Decimal('121.00'))
                self.assertEqual(invoice.tax_amount, Decimal('0.00'))
                self.assertEqual(invoice.total_amount, Decimal('121.00'))


del ModuleTestCase
