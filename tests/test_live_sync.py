import threading
from datetime import date, timedelta
import pytest
from app import create_app
from models import db, User, Project, Task


@pytest.fixture
def app_ctx(tmp_path):
    db_file = tmp_path / "test_live.db"
    app = create_app()
    app.config.update(
        TESTING=True,
        SQLALCHEMY_DATABASE_URI=f"sqlite:///{db_file}",
        WTF_CSRF_ENABLED=False,
    )
    with app.app_context():
        db.drop_all()
        db.create_all()

        u1 = User(username="alice", full_name="Алиса Смирнова", email="alice@test.local", role="manager")
        u1.set_password("pass123")
        u2 = User(username="bob", full_name="Боб Иванов", email="bob@test.local", role="employee")
        u2.set_password("pass123")
        db.session.add_all([u1, u2])
        db.session.flush()

        proj = Project(
            code="PRJ-1",
            title="Тестовый проект",
            start_date=date.today(),
            end_date=date.today() + timedelta(days=14),
            manager_id=u1.id,
            members=[u1, u2],
        )
        db.session.add(proj)
        db.session.commit()
        yield app, u1.id, u2.id, proj.id


def login_client(app, username, password):
    client = app.test_client()
    resp = client.post("/login", data={"username": username, "password": password}, follow_redirects=True)
    assert resp.status_code == 200
    return client


def test_multiuser_task_creation_and_progress_live_events(app_ctx):
    app, u1_id, u2_id, proj_id = app_ctx
    alice = login_client(app, "alice", "pass123")
    bob = login_client(app, "bob", "pass123")

    init_poll = bob.get("/api/live/poll").get_json()
    assert init_poll["ok"] is True
    cursor = init_poll["cursor"]

    resp_create = alice.post(
        "/tasks/create",
        data={
            "title": "Спроектировать API",
            "project_id": proj_id,
            "assignee_id": u2_id,
            "priority": "high",
            "status": "new",
            "progress": 0,
            "start_date": date.today().isoformat(),
            "due_date": (date.today() + timedelta(days=3)).isoformat(),
        },
        follow_redirects=False,
    )
    assert resp_create.status_code in (302, 200)

    poll_1 = bob.get(f"/api/live/poll?since={cursor}").get_json()
    assert len(poll_1["events"]) == 1
    ev1 = poll_1["events"][0]
    assert ev1["event_type"] == "task_created"
    assert ev1["actor_id"] == u1_id
    assert ev1["payload"]["task_gantt"]["raw_title"] == "Спроектировать API"
    assert ev1["payload"]["task_inline"]["assignee_id"] == u2_id
    task_id = ev1["entity_id"]
    cursor = poll_1["cursor"]

    resp_prog = bob.patch(f"/api/tasks/{task_id}", json={"progress": 65})
    assert resp_prog.status_code == 200
    assert resp_prog.get_json()["task"]["status"] == "in_progress"

    poll_2 = alice.get(f"/api/live/poll?since={cursor}").get_json()
    assert len(poll_2["events"]) == 1
    ev2 = poll_2["events"][0]
    assert ev2["event_type"] == "task_updated"
    assert ev2["payload"]["task_gantt"]["progress"] == 65
    assert ev2["payload"]["task_inline"]["status"] == "in_progress"


def test_gantt_cascade_and_dependency_live_broadcast(app_ctx):
    app, u1_id, u2_id, proj_id = app_ctx
    alice = login_client(app, "alice", "pass123")
    bob = login_client(app, "bob", "pass123")

    with app.app_context():
        t1 = Task(
            title="Этап 1",
            project_id=proj_id,
            assignee_id=u1_id,
            creator_id=u1_id,
            start_date=date(2026, 11, 24),
            due_date=date(2026, 11, 26),
        )
        t2 = Task(
            title="Этап 2",
            project_id=proj_id,
            assignee_id=u2_id,
            creator_id=u1_id,
            start_date=date(2026, 11, 25),
            due_date=date(2026, 11, 28),
        )
        db.session.add_all([t1, t2])
        db.session.commit()
        t1_id, t2_id = t1.id, t2.id

    cursor = bob.get("/api/live/poll").get_json()["cursor"]

    dep_resp = alice.post(
        "/api/tasks/dependencies",
        json={"predecessor_id": t1_id, "successor_id": t2_id, "auto_align": True},
    )
    assert dep_resp.status_code == 200

    poll = bob.get(f"/api/live/poll?since={cursor}").get_json()
    assert len(poll["events"]) == 1
    ev = poll["events"][0]
    assert ev["event_type"] == "dep_created"
    assert len(ev["payload"]["dependency_links"]) == 1
    updated_map = {t["id"]: t for t in ev["payload"]["updated_tasks"]}
    assert updated_map[str(t2_id)]["start"] == "2026-11-27"
    assert updated_map[str(t2_id)]["end"] == "2026-11-30"


def test_concurrent_updates_no_sqlite_lock(app_ctx):
    app, u1_id, u2_id, proj_id = app_ctx
    with app.app_context():
        t = Task(title="Нагрузочная задача", project_id=proj_id, assignee_id=u1_id, creator_id=u1_id)
        db.session.add(t)
        db.session.commit()
        tid = t.id

    errors = []

    def worker(username, prog_val):
        try:
            c = login_client(app, username, "pass123")
            r = c.patch(f"/api/tasks/{tid}", json={"progress": prog_val})
            if r.status_code != 200:
                errors.append((username, r.status_code, r.get_data(as_text=True)))
        except Exception as exc:
            errors.append((username, str(exc)))

    threads = [
        threading.Thread(target=worker, args=("alice", 40)),
        threading.Thread(target=worker, args=("bob", 85)),
    ]
    for th in threads:
        th.start()
    for th in threads:
        th.join()

    assert not errors, f"Обнаружены ошибки конкурентного доступа: {errors}"


def test_dashboard_live_summary_reflects_changes(app_ctx):
    app, u1_id, u2_id, proj_id = app_ctx
    alice = login_client(app, "alice", "pass123")
    bob = login_client(app, "bob", "pass123")

    s1 = bob.get("/api/dashboard/summary?scope=all").get_json()
    assert s1["ok"] is True
    assert s1["total_tasks"] == 0

    alice.post(
        "/tasks/create",
        data={
            "title": "Проверить отчётность",
            "project_id": proj_id,
            "assignee_id": u2_id,
            "priority": "medium",
            "status": "done",
            "progress": 100,
            "start_date": date.today().isoformat(),
            "due_date": date.today().isoformat(),
        },
        follow_redirects=False,
    )

    s2 = bob.get("/api/dashboard/summary?scope=all").get_json()
    assert s2["total_tasks"] == 1
    assert s2["done_count"] == 1
    assert s2["done_pct"] == 100


def test_task_collaboration_comments_checklists_and_views(app_ctx):
    app, u1_id, u2_id, proj_id = app_ctx
    alice = login_client(app, "alice", "pass123")
    bob = login_client(app, "bob", "pass123")

    with app.app_context():
        t = Task(
            title="Совместная задача",
            project_id=proj_id,
            assignee_id=u2_id,
            creator_id=u1_id,
            status="in_progress",
            progress=30,
        )
        db.session.add(t)
        db.session.commit()
        tid = t.id

    cursor = bob.get("/api/live/poll").get_json()["cursor"]

    # Add checklist item
    r_chk = alice.post(f"/api/tasks/{tid}/checklist", json={"title": "Проверить схему БД"})
    assert r_chk.status_code == 200
    chk_data = r_chk.get_json()
    assert chk_data["ok"] is True
    item_id = chk_data["item"]["id"]
    assert chk_data["task"]["checklist_total"] == 1
    assert chk_data["task"]["checklist_done"] == 0

    # Toggle checklist item
    r_tog = bob.patch(f"/api/tasks/checklist/{item_id}/toggle")
    assert r_tog.status_code == 200
    assert r_tog.get_json()["task"]["checklist_done"] == 1

    # Add comment
    r_cmt = alice.post(f"/api/tasks/{tid}/comments", json={"body": "Готово к ревью!"})
    assert r_cmt.status_code == 200
    assert r_cmt.get_json()["task"]["comments_count"] == 1

    # Bob polls live events and sees checklist & comment events
    poll = bob.get(f"/api/live/poll?since={cursor}").get_json()
    ev_types = [e["event_type"] for e in poll["events"]]
    assert "task_checklist_updated" in ev_types
    assert "task_comment_added" in ev_types

    # Details endpoint returns full state
    det = bob.get(f"/api/tasks/{tid}/details").get_json()
    assert det["ok"] is True
    assert len(det["comments"]) == 1
    assert len(det["checklist"]) == 1
    assert det["checklist"][0]["is_done"] is True

    # Presence and history endpoints
    pres = alice.post("/api/live/presence", json={"active_page": "Задачи (kanban)"}).get_json()
    assert pres["ok"] is True
    assert pres["online_count"] >= 1

    hist = bob.get("/api/live/history?limit=10").get_json()
    assert hist["ok"] is True
    assert len(hist["events"]) >= 3

    # CSV export endpoint
    csv_resp = alice.get("/api/tasks/export.csv")
    assert csv_resp.status_code == 200
    assert "Совместная задача" in csv_resp.get_data(as_text=True)

    # Render all main HTML templates to ensure zero Jinja errors
    for url in [
        "/",
        "/tasks?view=kanban",
        "/tasks?view=list",
        "/tasks?view=gantt",
        "/tasks?view=calendar",
        "/projects",
        f"/projects/{proj_id}",
    ]:
        page = alice.get(url)
        assert page.status_code == 200, f"Failed rendering {url}: {page.status_code}"


def test_unified_task_workspace_all_roles_and_logo_subtitle(app_ctx):
    app, u1_id, u2_id, proj_id = app_ctx
    alice = login_client(app, "alice", "pass123")
    bob = login_client(app, "bob", "pass123")

    with app.app_context():
        t = Task(
            title="Задача для рабочего",
            description="Подготовить детали",
            project_id=proj_id,
            assignee_id=u2_id,
            creator_id=u1_id,
            status="new",
            priority="high",
            start_date=date(2026, 11, 20),
            due_date=date(2026, 11, 28),
        )
        db.session.add(t)
        db.session.commit()
        tid = t.id

    # 1. Логотип с новой подписью и единое окно задачи присутствуют на страницах для всех ролей
    for client in (alice, bob):
        for url in ("/", "/tasks?view=kanban", "/tasks?view=list", "/tasks?view=gantt", f"/projects/{proj_id}"):
            html = client.get(url).get_data(as_text=True)
            assert "Кто сдох - тот лох!" in html
            assert "Live Sync Expanded" not in html
            assert 'id="taskCollabModal"' in html
            assert 'id="taskModalTitleInput"' in html
            assert 'id="collabChecklistContainer"' in html
            assert 'id="collabCommentsContainer"' in html
            assert f'id="editTaskModal{tid}"' not in html
            assert f'data-open-collab-task="{tid}"' not in html

    # На Канбане и в Списке ровно одна кнопка открытия карточки задачи
    kanban_html = bob.get("/tasks?view=kanban").get_data(as_text=True)
    assert kanban_html.count(f'data-open-task="{tid}"') == 1

    list_html = bob.get("/tasks?view=list").get_data(as_text=True)
    assert f'data-open-task="{tid}"' in list_html

    # 2. Рабочий (employee) получает полные данные задачи, может редактировать её, вести чек-лист и чат
    det_resp = bob.get(f"/api/tasks/{tid}/details")
    assert det_resp.status_code == 200
    det = det_resp.get_json()
    assert det["ok"] is True
    assert det["task"]["project_title"] == "Тестовый проект"
    assert det["task"]["project_code"] == "PRJ-1"
    assert det["task"]["start_date"] == "2026-11-20"
    assert det["task"]["due_date"] == "2026-11-28"
    assert det["can_delete"] is False
    assert len(det["projects"]) >= 1
    assert len(det["users"]) >= 2

    upd_resp = bob.patch(
        f"/api/tasks/{tid}",
        json={
            "title": "Обновлённая задача рабочего",
            "description": "Сделано наполовину",
            "status": "in_progress",
            "progress": 50,
            "due_date": "2026-11-30",
        },
    )
    assert upd_resp.status_code == 200
    upd = upd_resp.get_json()
    assert upd["ok"] is True
    assert upd["task"]["title"] == "Обновлённая задача рабочего"
    assert upd["task"]["due_date"] == "2026-11-30"
    assert upd["task"]["progress"] == 50

    chk_resp = bob.post(f"/api/tasks/{tid}/checklist", json={"title": "Проверить чертеж"})
    assert chk_resp.status_code == 200
    assert chk_resp.get_json()["task"]["checklist_total"] == 1

    cmt_resp = bob.post(f"/api/tasks/{tid}/comments", json={"body": "Взял в работу!"})
    assert cmt_resp.status_code == 200
    assert cmt_resp.get_json()["task"]["comments_count"] == 1

    # 3. Не-автор и не-руководитель не может удалить задачу через DELETE API, а руководитель может
    del_forbidden = bob.delete(f"/api/tasks/{tid}")
    assert del_forbidden.status_code == 403

    del_ok = alice.delete(f"/api/tasks/{tid}")
    assert del_ok.status_code == 200
    assert del_ok.get_json()["deleted_id"] == tid


def test_clients_and_deals_crm_workflow(app_ctx):
    app, u1_id, u2_id, proj_id = app_ctx
    alice = login_client(app, "alice", "pass123")

    # 1. Create a new architectural client
    r_client = alice.post(
        "/clients/create",
        data={
            "name": "ООО «АрхДевелопмент»",
            "client_type": "company",
            "inn": "7701234567",
            "contact_person": "Петров Пётр",
            "phone": "+7 (495) 111-22-33",
            "email": "petrov@archdev.ru",
            "status": "potential",
            "manager_id": u1_id,
        },
        follow_redirects=False,
    )
    assert r_client.status_code == 302

    from models import Client, Deal
    with app.app_context():
        client = Client.query.filter_by(name="ООО «АрхДевелопмент»").first()
        assert client is not None
        cid = client.id

    # 2. Create a deal for this client
    r_deal = alice.post(
        "/deals/create",
        data={
            "title": "Концепция бизнес-центра «Вектор»",
            "client_id": cid,
            "stage": "proposal",
            "amount": 3200000,
            "object_type": "Бизнес-центр",
            "area_sqm": 8500,
            "design_stage": "ЭП + АГР",
            "responsible_id": u1_id,
        },
        follow_redirects=False,
    )
    assert r_deal.status_code == 302

    with app.app_context():
        deal = Deal.query.filter_by(title="Концепция бизнес-центра «Вектор»").first()
        assert deal is not None
        did = deal.id

    # 3. Advance stage via API and convert to Project
    r_stage = alice.patch(f"/api/deals/{did}/stage", json={"stage": "negotiation"})
    assert r_stage.status_code == 200
    assert r_stage.get_json()["deal"]["stage"] == "negotiation"

    r_conv = alice.post(f"/deals/{did}/convert-to-project", follow_redirects=False)
    assert r_conv.status_code == 302

    with app.app_context():
        deal_after = db.session.get(Deal, did)
        assert deal_after.stage == "won"
        assert deal_after.project_id is not None
        assert deal_after.project.client_id == cid
        assert deal_after.client.status == "active"

    # 4. Verify rendering of new HTML templates
    for url in ("/clients", f"/clients/{cid}", "/deals", "/deals?view=list", f"/deals/{did}"):
        resp = alice.get(url)
        assert resp.status_code == 200, f"Failed rendering {url}: {resp.status_code}"
