"""
Кросс-браузерные и кросс-платформенные E2E-автотесты для ARCH_CRM_SYSTEM.

Покрывают:
1. Три браузерных движка: Chromium, Firefox, WebKit (Safari).
2. Три разрешения экрана: Desktop (1920x1080), Laptop (1366x768), Mobile (390x844).
3. Ключевые пользовательские сценарии:
   - Авторизация под ролями: Администратор, Менеджер, Сотрудник;
   - Канбан-доска сделок (отсутствие горизонтального переполнения страницы,
     переключение этапов через Drag-and-Drop / мобильный select и API PATCH);
   - Единое окно задачи (#taskCollabModal): чек-лист и чат по задаче;
   - Диаграмма Ганта (/tasks?view=gantt) и интерактивный дашборд (/):
     проверка отсутствия JS-ошибок в консоли и HTTP 200 от API-эндпоинтов.

Запуск:
    pytest tests/test_cross_browser.py -v
"""

import socket
import threading
from contextlib import contextmanager

import pytest
from werkzeug.serving import make_server

sync_playwright = pytest.importorskip(
    "playwright.sync_api",
    reason="Playwright не установлен. Установите: pip install -r requirements.txt && playwright install",
).sync_playwright

from app import create_app
from models import Deal, Task, db
from seed import seed_database, seed_finance_demo_data


BROWSERS = ("chromium", "firefox", "webkit")

VIEWPORTS = {
    "desktop": {"width": 1920, "height": 1080, "is_mobile": False, "has_touch": False},
    "laptop": {"width": 1366, "height": 768, "is_mobile": False, "has_touch": False},
    "mobile": {"width": 390, "height": 844, "is_mobile": True, "has_touch": True},
}

ROLE_CREDENTIALS = [
    ("admin", "admin123", True, True),
    ("manager", "manager123", False, True),
    ("ivanov", "user123", False, False),
]


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def crm_server(tmp_path_factory):
    """Поднимает изолированный экземпляр Flask + временную SQLite БД с демо-данными."""
    db_dir = tmp_path_factory.mktemp("e2e_db")
    db_path = db_dir / "arch_crm_e2e.db"

    app = create_app()
    app.config.update(
        TESTING=True,
        SQLALCHEMY_DATABASE_URI=f"sqlite:///{db_path}",
        WTF_CSRF_ENABLED=False,
    )

    with app.app_context():
        db.drop_all()
        db.create_all()
        seed_database()
        seed_finance_demo_data()

    port = _find_free_port()
    server = make_server("127.0.0.1", port, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}"
    yield base_url, app

    server.shutdown()
    with app.app_context():
        db.session.remove()
        db.engine.dispose()


@pytest.fixture(scope="module")
def playwright_instance():
    with sync_playwright() as p:
        yield p


@contextmanager
def open_browser_page(playwright_inst, browser_name: str, viewport_key: str):
    """Открывает страницу в указанном браузерном движке и разрешении, отслеживая JS-ошибки."""
    browser_launcher = getattr(playwright_inst, browser_name)
    browser = browser_launcher.launch(headless=True)
    vp = VIEWPORTS[viewport_key]

    context_kwargs = {
        "viewport": {"width": vp["width"], "height": vp["height"]},
        "has_touch": vp["has_touch"],
    }
    # WebKit не поддерживает is_mobile в некоторых версиях, для mobile выставляем корректный flag только там, где поддерживается
    if browser_name != "firefox" and vp["is_mobile"]:
        context_kwargs["is_mobile"] = True

    context = browser.new_context(**context_kwargs)
    page = context.new_page()

    js_errors = []
    local_console_errors = []

    def _on_page_error(exc):
        js_errors.append(str(exc))

    def _on_console(msg):
        if msg.type == "error":
            text = msg.text or ""
            # Игнорируем возможные ошибки загрузки внешних CDN в оффлайн-среде, проверяем ошибки приложения
            if "127.0.0.1" in text or ("cdn.jsdelivr.net" not in text and "net::ERR" not in text):
                local_console_errors.append(text)

    page.on("pageerror", _on_page_error)
    page.on("console", _on_console)

    try:
        yield page, js_errors, local_console_errors
    finally:
        context.close()
        browser.close()


def _login_via_ui(page, base_url: str, username: str, password: str):
    page.goto(f"{base_url}/login", wait_until="domcontentloaded")
    page.fill('input[name="username"]', username)
    page.fill('input[name="password"]', password)
    with page.expect_navigation(wait_until="domcontentloaded"):
        page.click('button[type="submit"]')
    assert "/login" not in page.url, f"Не удалось авторизоваться под {username}"


def _assert_no_horizontal_overflow(page, label: str):
    dims = page.evaluate(
        "() => ({ scrollWidth: document.documentElement.scrollWidth, innerWidth: window.innerWidth })"
    )
    assert dims["scrollWidth"] <= dims["innerWidth"] + 2, (
        f"Горизонтальное переполнение на {label}: scrollWidth={dims['scrollWidth']}, "
        f"innerWidth={dims['innerWidth']}"
    )


@pytest.mark.parametrize("browser_name", BROWSERS)
@pytest.mark.parametrize("username,password,expect_admin,expect_finance", ROLE_CREDENTIALS)
def test_auth_roles_and_rbac_cross_browser(
    playwright_instance, crm_server, browser_name, username, password, expect_admin, expect_finance
):
    """Сценарий 1: Авторизация под ролями (Админ, Менеджер, Сотрудник) и проверка RBAC в 3 движках."""
    base_url, _ = crm_server
    with open_browser_page(playwright_instance, browser_name, "laptop") as (page, js_errors, console_errors):
        _login_via_ui(page, base_url, username, password)
        page.wait_for_selector("#kpiTotalTasks")

        body_text = page.locator("#appSidebar").inner_text()
        if expect_admin:
            assert "Сотрудники и роли" in body_text
        else:
            assert "Сотрудники и роли" not in body_text

        if expect_finance:
            assert "Финансы и 1С" in body_text
        else:
            assert "Финансы и 1С" not in body_text

        assert not js_errors, f"JS-ошибки ({browser_name}/{username}): {js_errors}"
        assert not console_errors, f"Ошибки консоли ({browser_name}/{username}): {console_errors}"


@pytest.mark.parametrize("browser_name", BROWSERS)
@pytest.mark.parametrize("viewport_key", ("desktop", "laptop", "mobile"))
def test_deals_kanban_responsive_and_stage_switch(
    playwright_instance, crm_server, browser_name, viewport_key
):
    """Сценарий 2: Канбан сделок без переполнения на 3 разрешениях + переключение этапа (DnD / select + API)."""
    base_url, app = crm_server
    with app.app_context():
        deal = Deal.query.filter(Deal.stage != "negotiation").first()
        assert deal is not None
        deal_id = deal.id
        orig_stage = deal.stage

    with open_browser_page(playwright_instance, browser_name, viewport_key) as (page, js_errors, console_errors):
        _login_via_ui(page, base_url, "manager", "manager123")
        page.goto(f"{base_url}/deals?view=kanban", wait_until="domcontentloaded")
        page.wait_for_selector(".deals-kanban-board")

        _assert_no_horizontal_overflow(page, f"/deals ({browser_name}, {viewport_key})")

        # Проверяем мобильное меню на узком экране (390x844)
        if viewport_key == "mobile":
            toggle = page.locator("#sidebarToggle")
            assert toggle.is_visible()
            toggle.click()
            assert page.locator("#appSidebar.open").count() == 1
            page.locator("#sidebarBackdrop").click()
            assert page.locator("#appSidebar.open").count() == 0

        # Переключение этапа сделки: через fallback-селект (работает на Mobile/Touch и Desktop)
        target_stage = "negotiation" if orig_stage != "negotiation" else "proposal"
        stage_select = page.locator(f'.js-deal-stage-select[data-deal-id="{deal_id}"]')
        assert stage_select.count() == 1

        with page.expect_response(
            lambda r: f"/api/deals/{deal_id}/stage" in r.url and r.request.method == "PATCH"
        ) as resp_info:
            stage_select.select_option(target_stage)
        resp = resp_info.value
        assert resp.status == 200
        assert resp.json()["deal"]["stage"] == target_stage

        # На Desktop дополнительно проверяем HTML5 Drag-and-Drop перенос обратно
        if viewport_key == "desktop":
            page.wait_for_load_state("domcontentloaded")
            page.wait_for_selector(f'.kanban-card[data-deal-id="{deal_id}"]')
            src_card = page.locator(f'.kanban-card[data-deal-id="{deal_id}"]')
            dst_col = page.locator(f'.js-deal-stage-list[data-stage="{orig_stage}"]')
            with page.expect_response(
                lambda r: f"/api/deals/{deal_id}/stage" in r.url and r.request.method == "PATCH"
            ) as dnd_resp_info:
                src_card.drag_to(dst_col)
            assert dnd_resp_info.value.status == 200
        else:
            # Восстанавливаем исходный этап через API, чтобы не влиять на последующие прогоны
            with app.app_context():
                d_obj = db.session.get(Deal, deal_id)
                if d_obj:
                    d_obj.stage = orig_stage
                    db.session.commit()

        assert not js_errors, f"JS-ошибки ({browser_name}/{viewport_key}): {js_errors}"
        assert not console_errors, f"Ошибки консоли ({browser_name}/{viewport_key}): {console_errors}"


@pytest.mark.parametrize("browser_name", BROWSERS)
@pytest.mark.parametrize("viewport_key", ("desktop", "mobile"))
def test_task_modal_checklist_and_chat_cross_browser(
    playwright_instance, crm_server, browser_name, viewport_key
):
    """Сценарий 3: Единое окно задачи (#taskCollabModal), добавление/переключение чек-листа и чат."""
    base_url, app = crm_server
    with app.app_context():
        task = Task.query.first()
        assert task is not None
        task_id = task.id

    with open_browser_page(playwright_instance, browser_name, viewport_key) as (page, js_errors, console_errors):
        _login_via_ui(page, base_url, "ivanov", "user123")
        page.goto(f"{base_url}/tasks?view=list", wait_until="domcontentloaded")
        page.wait_for_selector(f'[data-open-task="{task_id}"]')
        _assert_no_horizontal_overflow(page, f"/tasks?view=list ({browser_name}, {viewport_key})")

        # Открываем единое окно задачи и ждём API details = 200
        with page.expect_response(lambda r: f"/api/tasks/{task_id}/details" in r.url) as det_resp_info:
            page.locator(f'[data-open-task="{task_id}"]').first.click()
        assert det_resp_info.value.status == 200

        modal = page.locator("#taskCollabModal")
        modal.wait_for(state="visible")

        # 1) Добавляем пункт чек-листа
        chk_title = f"E2E-проверка {browser_name}-{viewport_key}"
        page.fill("#collabChecklistInput", chk_title)
        with page.expect_response(
            lambda r: f"/api/tasks/{task_id}/checklist" in r.url and r.request.method == "POST"
        ) as chk_resp_info:
            page.click('#collabAddChecklistForm button[type="submit"]')
        chk_resp = chk_resp_info.value
        assert chk_resp.status == 200
        item_id = chk_resp.json()["item"]["id"]

        # 2) Переключаем созданный чекбокс
        chk_box = page.locator(f'#collabChecklistContainer .js-collab-chk-toggle[data-chk-id="{item_id}"]')
        chk_box.wait_for(state="visible")
        with page.expect_response(
            lambda r: f"/api/tasks/checklist/{item_id}/toggle" in r.url
        ) as tog_resp_info:
            chk_box.click()
        assert tog_resp_info.value.status == 200

        # 3) Отправляем сообщение в чат задачи
        msg_text = f"Комментарий из {browser_name} ({viewport_key})"
        page.fill("#collabCommentInput", msg_text)
        with page.expect_response(
            lambda r: f"/api/tasks/{task_id}/comments" in r.url and r.request.method == "POST"
        ) as cmt_resp_info:
            page.click('#collabAddCommentForm button[type="submit"]')
        assert cmt_resp_info.value.status == 200

        page.wait_for_function(
            "expected => document.getElementById('collabCommentsContainer').innerText.includes(expected)",
            arg=msg_text,
        )

        assert not js_errors, f"JS-ошибки ({browser_name}/{viewport_key}): {js_errors}"
        assert not console_errors, f"Ошибки консоли ({browser_name}/{viewport_key}): {console_errors}"


@pytest.mark.parametrize("browser_name", BROWSERS)
@pytest.mark.parametrize("viewport_key", ("desktop", "laptop", "mobile"))
def test_dashboard_and_gantt_api_and_console_clean(
    playwright_instance, crm_server, browser_name, viewport_key
):
    """Сценарий 4: Интерактивный дашборд и диаграмма Ганта — HTTP 200 от API, 0 JS-ошибок, без переполнения."""
    base_url, _ = crm_server
    with open_browser_page(playwright_instance, browser_name, viewport_key) as (page, js_errors, console_errors):
        _login_via_ui(page, base_url, "admin", "admin123")

        # 1) Главная страница / (интерактивный дашборд)
        page.goto(f"{base_url}/", wait_until="domcontentloaded")
        for sel in ("#statusChart", "#monthlyTrendChart", "#workloadChart", "#funnelChart"):
            page.wait_for_selector(sel)
        _assert_no_horizontal_overflow(page, f"/ dashboard ({browser_name}, {viewport_key})")

        # Проверяем AJAX-пересчёт фильтров дашборда и HTTP 200 от /api/dashboard/summary
        with page.expect_response(lambda r: "/api/dashboard/summary" in r.url) as dash_resp_info:
            page.select_option("#filterPeriod", "30d")
        dash_resp = dash_resp_info.value
        assert dash_resp.status == 200
        assert dash_resp.json()["ok"] is True

        # 2) Диаграмма Ганта (/tasks?view=gantt)
        page.goto(f"{base_url}/tasks?view=gantt", wait_until="domcontentloaded")
        page.wait_for_selector("#ganttContainer")
        _assert_no_horizontal_overflow(page, f"/tasks?view=gantt ({browser_name}, {viewport_key})")

        # Проверяем клиентскую и финансовую страницы на отсутствие горизонтального переполнения
        for route in ("/clients", "/finance", "/finance/invoices"):
            resp = page.goto(f"{base_url}{route}", wait_until="domcontentloaded")
            assert resp is not None and resp.status == 200
            _assert_no_horizontal_overflow(page, f"{route} ({browser_name}, {viewport_key})")

        assert not js_errors, f"JS-ошибки ({browser_name}/{viewport_key}): {js_errors}"
        assert not console_errors, f"Ошибки консоли ({browser_name}/{viewport_key}): {console_errors}"
