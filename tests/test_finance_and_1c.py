import json
import os
import tempfile
import unittest
from datetime import date, timedelta

from app import create_app
from integrations.onec_adapters import Mock1CAdapter
from integrations.onec_sync import (
    OneCSyncEngine,
    export_1c_clientbank_file,
    get_or_create_1c_config,
    import_1c_clientbank_file,
    parse_1c_clientbank_exchange,
)
from models import (
    Client,
    Contract,
    FinanceAct,
    FinanceInvoice,
    FinanceTransaction,
    Integration1CConfig,
    Integration1CLog,
    Mock1CObject,
    PaymentStage,
    Project,
    User,
    db,
)


class FinanceAnd1CTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp_dir = tempfile.TemporaryDirectory()
        db_path = os.path.join(self._tmp_dir.name, "test_finance.db")
        self.app = create_app()
        self.app.config.update(
            TESTING=True,
            SQLALCHEMY_DATABASE_URI=f"sqlite:///{db_path}",
            WTF_CSRF_ENABLED=False,
        )
        with self.app.app_context():
            db.drop_all()
            db.create_all()

            self.manager = User(
                username="gap_user",
                full_name="Елена Морозова",
                email="gap@test.local",
                role="manager",
                hourly_rate=3000.0,
            )
            self.manager.set_password("pass123")

            self.employee = User(
                username="arch_emp",
                full_name="Иван Иванов",
                email="emp@test.local",
                role="employee",
                hourly_rate=2000.0,
            )
            self.employee.set_password("pass123")
            db.session.add_all([self.manager, self.employee])
            db.session.flush()

            self.client_obj = Client(
                name="ООО «ТестДевелопмент»",
                client_type="company",
                inn="7701112233",
                kpp="770101001",
                status="active",
                manager_id=self.manager.id,
            )
            db.session.add(self.client_obj)
            db.session.flush()

            self.project = Project(
                code="PRJ-901",
                title="ЖК «Тестовый квартал»",
                client_name=self.client_obj.name,
                client_id=self.client_obj.id,
                start_date=date.today(),
                end_date=date.today() + timedelta(days=30),
                budget=2000000.0,
                manager_id=self.manager.id,
                members=[self.manager, self.employee],
            )
            db.session.add(self.project)
            db.session.commit()

            self.cid = self.client_obj.id
            self.pid = self.project.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()
        self._tmp_dir.cleanup()

    def _login(self, username, password):
        client = self.app.test_client()
        resp = client.post(
            "/login",
            data={"username": username, "password": password},
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        return client

    def test_finance_pages_rbac_and_dashboard_fix(self):
        mgr = self._login("gap_user", "pass123")
        emp = self._login("arch_emp", "pass123")

        # Dashboard renders commercial & finance block inside body (not trapped in <title>)
        dash_html = mgr.get("/").get_data(as_text=True)
        self.assertIn("<title>Дэшборд задач — ARCH_CRM</title>", dash_html)
        self.assertIn("Коммерция и финансы бюро", dash_html)

        # Manager has full access to finance pages
        for url in (
            "/finance",
            "/finance/invoices",
            "/finance/invoices?tab=contracts",
            "/finance/invoices?tab=acts",
            "/finance/transactions",
            "/finance/transactions?tab=stages",
            "/finance/sync-1c",
            f"/projects/{self.pid}",
            f"/clients/{self.cid}",
        ):
            r = mgr.get(url)
            self.assertEqual(r.status_code, 200, f"Failed rendering {url}")

        # Employee is redirected away from /finance
        r_emp = emp.get("/finance", follow_redirects=False)
        self.assertEqual(r_emp.status_code, 302)

    def test_invoice_payment_and_bidirectional_mock_1c_sync(self):
        mgr = self._login("gap_user", "pass123")

        # 1. Create contract, stage, invoice, and expense via HTTP routes
        r_ct = mgr.post(
            "/finance/contracts/create",
            data={
                "number": "ДОГ-TEST-01",
                "title": "Проектирование АР и КР",
                "client_id": self.cid,
                "project_id": self.pid,
                "total_amount": "2000000",
                "vat_rate": "20",
            },
            follow_redirects=False,
        )
        self.assertEqual(r_ct.status_code, 302)

        r_inv = mgr.post(
            "/finance/invoices/create",
            data={
                "number": "СЧ-TEST-001",
                "title": "Аванс 50% по ЖК Тестовый квартал",
                "client_id": self.cid,
                "project_id": self.pid,
                "amount": "1000000",
                "vat_rate": "20",
                "status": "issued",
            },
            follow_redirects=False,
        )
        self.assertEqual(r_inv.status_code, 302)

        r_exp = mgr.post(
            "/finance/transactions/create",
            data={
                "tx_type": "expense",
                "amount": "150000",
                "category": "Субподряд (инженерия/визуализация)",
                "project_id": self.pid,
                "counterparty_name": "ООО «Изыскания»",
                "purpose": "Геология участка",
            },
            follow_redirects=False,
        )
        self.assertEqual(r_exp.status_code, 302)

        # Verify printable invoice renders cleanly
        with self.app.app_context():
            inv = FinanceInvoice.query.filter_by(number="СЧ-TEST-001").first()
            self.assertIsNotNone(inv)
            inv_id = inv.id
        r_print = mgr.get(f"/finance/invoices/{inv_id}/print")
        self.assertEqual(r_print.status_code, 200)
        self.assertIn("СЧ-TEST-001", r_print.get_data(as_text=True))

        # 2. Push CRM objects to Mock 1C, then simulate 1C payment + new 1C counterparty, then Pull back
        r_sync_push = mgr.post("/finance/sync-1c/run", data={"direction": "crm_to_1c"}, follow_redirects=False)
        self.assertEqual(r_sync_push.status_code, 302)

        with self.app.app_context():
            client_after_push = db.session.get(Client, self.cid)
            inv_after_push = db.session.get(FinanceInvoice, inv_id)
            self.assertEqual(client_after_push.sync_status, "synced")
            self.assertTrue(bool(client_after_push.external_1c_guid))
            self.assertEqual(inv_after_push.sync_status, "synced")
            self.assertGreaterEqual(Mock1CObject.query.count(), 4)

        # Simulate 1C side creating payment for СЧ-TEST-001 + new client ООО «МонолитПроект Строй»
        r_sim = mgr.post("/finance/sync-1c/simulate", follow_redirects=False)
        self.assertEqual(r_sim.status_code, 302)

        r_sync_bi = mgr.post("/finance/sync-1c/run", data={"direction": "bidirectional"}, follow_redirects=False)
        self.assertEqual(r_sync_bi.status_code, 302)

        with self.app.app_context():
            inv_paid = db.session.get(FinanceInvoice, inv_id)
            self.assertEqual(inv_paid.status, "paid")
            self.assertEqual(inv_paid.paid_amount, 1000000.0)
            self.assertIsNotNone(Client.query.filter_by(inn="7714905512").first())

            proj = db.session.get(Project, self.pid)
            fs = proj.finance_summary
            self.assertEqual(fs["paid"], 1000000.0)
            self.assertEqual(fs["expenses"], 150000.0)
            self.assertEqual(fs["net_margin"], 850000.0)

        # 3. Verify API summary & CSV export
        api_sum = mgr.get("/api/finance/summary").get_json()
        self.assertTrue(api_sum["ok"])
        self.assertEqual(api_sum["total_income"], 1000000.0)
        self.assertEqual(api_sum["total_expenses"], 150000.0)

        csv_resp = mgr.get("/api/finance/export.csv")
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn("Геология участка", csv_resp.get_data(as_text=True))

    def test_1c_external_api_webhook_and_clientbank_exchange(self):
        with self.app.app_context():
            cfg = get_or_create_1c_config()
            token = cfg.api_token
            inv = FinanceInvoice(
                number="СЧ-2026-777",
                title="Разработка Стадии П",
                client_id=self.cid,
                project_id=self.pid,
                amount=500000.0,
                status="issued",
            )
            db.session.add(inv)
            db.session.commit()

        raw_client = self.app.test_client()
        # Unauthorized without token
        r_unauth = raw_client.get("/api/1c/export")
        self.assertEqual(r_unauth.status_code, 401)

        headers = {"Authorization": f"Bearer {token}"}
        r_health = raw_client.get("/api/1c/health", headers=headers)
        self.assertEqual(r_health.status_code, 200)
        self.assertTrue(r_health.get_json()["ok"])

        # 1C pulls export bundle
        r_exp = raw_client.get("/api/1c/export", headers=headers)
        self.assertEqual(r_exp.status_code, 200)
        exp_data = r_exp.get_json()
        self.assertTrue(any(i["Number"] == "СЧ-2026-777" for i in exp_data["invoices"]))

        # 1C pushes partial payment via webhook
        r_in = raw_client.post(
            "/api/1c/inbound",
            headers=headers,
            json={
                "income_payments": [
                    {
                        "Ref_Key": "11111111-2222-3333-4444-555555555555",
                        "Number": "ПП-1C-99",
                        "Date": "2026-12-08T10:00:00",
                        "СуммаДокумента": 200000,
                        "КонтрагентИНН": "7701112233",
                        "НазначениеПлатежа": "Частичная оплата по счёту СЧ-2026-777",
                        "Проведен": True,
                    }
                ]
            },
        )
        self.assertEqual(r_in.status_code, 200)
        self.assertEqual(r_in.get_json()["created"], 1)

        with self.app.app_context():
            inv = FinanceInvoice.query.filter_by(number="СЧ-2026-777").first()
            self.assertEqual(inv.status, "partial")
            self.assertEqual(inv.paid_amount, 200000.0)

        # Test 1CClientBankExchange import closing the remaining 300 000 ₽
        bank_txt = (
            "1CClientBankExchange\r\n"
            "ВерсияФормата=1.03\r\n"
            "СекцияДокумент=Платежное поручение\r\n"
            "Номер=884\r\n"
            "Дата=08.12.2026\r\n"
            "ДатаПоступило=08.12.2026\r\n"
            "Сумма=300000.00\r\n"
            "ПлательщикИНН=7701112233\r\n"
            "Плательщик=ООО «ТестДевелопмент»\r\n"
            "ПолучательИНН=7709123456\r\n"
            "Получатель=ООО «АРХ-БЮРО ПРОЕКТ»\r\n"
            "НазначениеПлатежа=Окончательный расчёт по счёту СЧ-2026-777\r\n"
            "КонецДокумента\r\n"
            "КонецФайла\r\n"
        )
        parsed = parse_1c_clientbank_exchange(bank_txt)
        self.assertEqual(len(parsed), 1)

        with self.app.app_context():
            imp_res = import_1c_clientbank_file(bank_txt.encode("cp1251"))
            self.assertTrue(imp_res["ok"])
            self.assertEqual(imp_res["created"], 1)
            self.assertEqual(imp_res["matched_invoices"], 1)

            # Re-importing the exact same statement skips duplicate
            imp_dup = import_1c_clientbank_file(bank_txt.encode("utf-8"))
            self.assertEqual(imp_dup["created"], 0)
            self.assertEqual(imp_dup["skipped"], 1)

            inv = FinanceInvoice.query.filter_by(number="СЧ-2026-777").first()
            self.assertEqual(inv.status, "paid")
            self.assertEqual(inv.paid_amount, 500000.0)

            cfg = get_or_create_1c_config()
            exported = export_1c_clientbank_file(cfg, FinanceTransaction.query.all())
            self.assertIn("1CClientBankExchange", exported)
            self.assertIn("СЧ-2026-777", exported)

    def test_odata_http_adapter_and_agent_generation(self):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        received_posts = []

        class Fake1CODataHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_GET(self):
                if self.path.startswith("/?$format=json"):
                    body = {"value": [{"name": "Catalog_Контрагенты"}]}
                elif "Catalog_%D0%9A%D0%BE%D0%BD%D1%82%D1%80%D0%B0%D0%B3%D0%B5%D0%BD%D1%82%D1%8B" in self.path or "Catalog_Контрагенты" in self.path:
                    body = {
                        "value": [
                            {
                                "Ref_Key": "aaaa1111-bbbb-2222-cccc-333344445555",
                                "Code": "00-001",
                                "Description": "ООО «OData Партнёр»",
                                "ИНН": "7799887766",
                                "КПП": "779901001",
                            }
                        ]
                    }
                else:
                    body = {"value": []}
                raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                received_posts.append((self.path, data))
                res = {**data, "Ref_Key": "99998888-7777-6666-5555-444433332222"}
                raw = json.dumps(res, ensure_ascii=False).encode("utf-8")
                self.send_response(201)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Fake1CODataHandler)
        port = server.server_address[1]
        th = threading.Thread(target=server.serve_forever, daemon=True)
        th.start()

        try:
            mgr = self._login("gap_user", "pass123")
            r_cfg = mgr.post(
                "/finance/sync-1c/config",
                data={
                    "name": "Боевая 1С OData",
                    "adapter_type": "odata_buh30",
                    "sync_direction": "bidirectional",
                    "is_enabled": "on",
                    "base_url": f"http://127.0.0.1:{port}",
                    "username": "odata_user",
                    "password_enc": "secret",
                    "organization_name": "ООО «Тест Бюро»",
                    "organization_inn": "7709123456",
                },
                follow_redirects=False,
            )
            self.assertEqual(r_cfg.status_code, 302)

            with self.app.app_context():
                cfg = get_or_create_1c_config()
                res = OneCSyncEngine(cfg).run_full_sync()
                self.assertTrue(res["ok"])
                self.assertGreaterEqual(len(received_posts), 1)
                self.assertIsNotNone(Client.query.filter_by(inn="7799887766").first())

            agent_resp = mgr.get("/finance/sync-1c/agent.py")
            self.assertEqual(agent_resp.status_code, 200)
            agent_code = agent_resp.get_data(as_text=True)
            self.assertIn("ONEC_ODATA_URL", agent_code)
            self.assertIn(f"http://127.0.0.1:{port}", agent_code)
            compile(agent_code, "sync_1c_agent.py", "exec")
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
