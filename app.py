import csv
import io
import json as _json
import time as _time
from datetime import datetime, date, timedelta
from functools import wraps
from flask import (
    Flask,
    render_template,
    redirect,
    url_for,
    flash,
    request,
    jsonify,
    Response,
    stream_with_context,
)
from flask_login import (
    LoginManager,
    login_user,
    logout_user,
    login_required,
    current_user,
)
from sqlalchemy import event as _sa_event, inspect as _sa_inspect, text as _sa_text
from sqlalchemy.engine import Engine as _SAEngine
from config import Config
from models import (
    db,
    User,
    Project,
    Task,
    TaskDependency,
    TaskComment,
    TaskChecklistItem,
    CalendarEvent,
    Client,
    Deal,
    Contract,
    PaymentStage,
    FinanceInvoice,
    FinanceTransaction,
    FinanceAct,
    Integration1CConfig,
    Integration1CLog,
    Mock1CObject,
    ActivityEvent,
    emit_live_event,
    has_dependency_cycle,
    cascade_task_dates,
)
from seed import seed_database, seed_finance_demo_data
from finance_routes import register_finance_routes


@_sa_event.listens_for(_SAEngine, "connect")
def _set_sqlite_wal_pragma(dbapi_connection, connection_record):
    try:
        cur = dbapi_connection.cursor()
        cur.execute("PRAGMA journal_mode=WAL;")
        cur.execute("PRAGMA synchronous=NORMAL;")
        cur.execute("PRAGMA busy_timeout=5000;")
        cur.close()
    except Exception:
        pass


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    db.init_app(app)

    login_manager = LoginManager()
    login_manager.login_view = "login"
    login_manager.login_message = "Пожалуйста, войдите в систему для доступа к CRM."
    login_manager.login_message_category = "warning"
    login_manager.init_app(app)

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, int(user_id))

    def safe_redirect_target(fallback_endpoint="tasks_list", **fallback_kwargs):
        target = (
            request.form.get("return_to")
            or request.args.get("return_to")
            or request.referrer
            or ""
        ).strip()
        if target:
            if "://" in target:
                parts = target.split("://", 1)[1]
                slash_idx = parts.find("/")
                target = parts[slash_idx:] if slash_idx != -1 else ""
            if target.startswith("/") and not target.startswith("//"):
                return target
        return url_for(fallback_endpoint, **fallback_kwargs)

    def admin_required(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            if not current_user.is_authenticated or not current_user.is_admin:
                flash("Доступ разрешён только администратору системы.", "danger")
                return redirect(url_for("dashboard"))
            return f(*args, **kwargs)

        return decorated

    def manager_required(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            if not current_user.is_authenticated or not current_user.can_manage_projects:
                flash("Недостаточно прав для выполнения этого действия.", "danger")
                return redirect(url_for("dashboard"))
            return f(*args, **kwargs)

        return decorated

    def serialize_task_inline(t: Task) -> dict:
        chk = t.checklist_stats
        return {
            "id": t.id,
            "title": t.title,
            "description": t.description,
            "project_id": t.project_id or "",
            "project_code": t.project.code if t.project else "",
            "project_title": t.project.title if t.project else "Без проекта",
            "assignee_id": t.assignee_id,
            "assignee_name": t.assignee.full_name,
            "assignee_initials": t.assignee.initials,
            "assignee_avatar_bg": t.assignee.avatar_bg,
            "assignee_avatar_fg": t.assignee.avatar_fg,
            "creator_id": t.creator_id,
            "creator_name": t.creator.full_name if t.creator else "",
            "priority": t.priority,
            "priority_label": t.priority_label,
            "priority_badge": t.priority_badge,
            "status": t.status,
            "status_label": t.status_label,
            "status_badge": t.status_badge,
            "progress": t.progress,
            "estimated_hours": t.estimated_hours,
            "start_date": t.start_date.isoformat(),
            "due_date": t.due_date.isoformat(),
            "start_date_fmt": t.start_date.strftime("%d.%m.%Y"),
            "due_date_fmt": t.due_date.strftime("%d.%m.%Y"),
            "created_at_fmt": t.created_at.strftime("%d.%m.%Y %H:%M") if t.created_at else "",
            "days_left": (t.due_date - date.today()).days,
            "is_overdue": t.is_overdue,
            "is_blocked": t.is_blocked,
            "comments_count": t.comments_count,
            "checklist_done": chk["done"],
            "checklist_total": chk["total"],
            "incoming_links": [
                {
                    "id": link.id,
                    "predecessor_id": link.predecessor_id,
                    "predecessor_title": link.predecessor.title,
                    "predecessor_project_code": link.predecessor.project.code if link.predecessor.project else "БЕЗ-ПР",
                    "predecessor_status": link.predecessor.status,
                    "predecessor_status_label": link.predecessor.status_label,
                }
                for link in t.incoming_links
            ],
            "outgoing_links": [
                {
                    "id": link.id,
                    "successor_id": link.successor_id,
                    "successor_title": link.successor.title,
                    "successor_project_code": link.successor.project.code if link.successor.project else "БЕЗ-ПР",
                    "successor_status": link.successor.status,
                    "successor_status_label": link.successor.status_label,
                }
                for link in t.outgoing_links
            ],
        }

    def serialize_gantt_task(t: Task) -> dict:
        custom_class = f"gantt-{t.status}"
        if t.is_overdue:
            custom_class = "gantt-overdue"
        elif t.is_blocked:
            custom_class = "gantt-blocked"
        proj_code = t.project.code if t.project else "БЕЗ-ПР"
        proj_prefix = f"[{proj_code}] " if t.project else ""
        return {
            "id": str(t.id),
            "name": f"{proj_prefix}{t.title} ({t.assignee.full_name.split()[0]})",
            "raw_title": t.title,
            "start": t.start_date.isoformat(),
            "end": t.due_date.isoformat(),
            "progress": t.progress,
            "dependencies": t.gantt_dependencies,
            "custom_class": custom_class,
            "project_id": t.project_id or 0,
            "project_code": proj_code,
            "project_title": t.project.title if t.project else "Без проекта",
            "assignee_name": t.assignee.full_name,
            "status": t.status,
            "status_label": t.status_label,
            "is_blocked": t.is_blocked,
            "predecessors": [
                f"[{p.project.code if p.project else 'БЕЗ-ПР'}] #{p.id} {p.title}"
                for p in t.predecessors
            ],
            "successors": [
                f"[{s.project.code if s.project else 'БЕЗ-ПР'}] #{s.id} {s.title}"
                for s in t.successors
            ],
        }

    def serialize_dependency_link(link: TaskDependency) -> dict:
        pred = link.predecessor
        succ = link.successor
        return {
            "id": link.id,
            "predecessor_id": pred.id,
            "predecessor_title": pred.title,
            "predecessor_project_id": pred.project_id or 0,
            "predecessor_project_code": pred.project.code if pred.project else "БЕЗ-ПР",
            "predecessor_assignee": pred.assignee.full_name,
            "predecessor_due_date": pred.due_date.strftime("%d.%m.%Y"),
            "predecessor_status": pred.status,
            "predecessor_status_label": pred.status_label,
            "predecessor_status_badge": pred.status_badge,
            "successor_id": succ.id,
            "successor_title": succ.title,
            "successor_project_id": succ.project_id or 0,
            "successor_project_code": succ.project.code if succ.project else "БЕЗ-ПР",
            "successor_assignee": succ.assignee.full_name,
            "successor_start_date": succ.start_date.strftime("%d.%m.%Y"),
            "successor_status": succ.status,
            "successor_status_label": succ.status_label,
            "successor_status_badge": succ.status_badge,
            "is_cross_project": (pred.project_id or 0) != (succ.project_id or 0),
        }

    def serialize_project_card(p: Project) -> dict:
        return {
            "id": p.id,
            "code": p.code,
            "title": p.title,
            "description": p.description or "",
            "client_id": p.client_id,
            "client_name": p.client_name or "Внутренний проект",
            "status": p.status,
            "status_label": p.status_label,
            "status_badge": p.status_badge,
            "priority": p.priority,
            "start_date": p.start_date.isoformat(),
            "end_date": p.end_date.isoformat(),
            "start_date_fmt": p.start_date.strftime("%d.%m"),
            "end_date_fmt": p.end_date.strftime("%d.%m.%Y"),
            "budget": p.budget or 0,
            "progress": p.progress,
            "manager_id": p.manager_id,
            "manager_name": p.manager.full_name,
            "manager_initials": p.manager.initials,
            "manager_avatar_style": p.manager.avatar_style,
            "members_count": len(p.members),
            "tasks_count": p.tasks.count(),
        }


    def serialize_client_card(c: Client) -> dict:
        return {
            "id": c.id,
            "name": c.name,
            "client_type": c.client_type,
            "type_label": c.type_label,
            "inn": c.inn or "",
            "contact_person": c.contact_person or "",
            "phone": c.phone or "",
            "email": c.email or "",
            "city_address": c.city_address or "",
            "status": c.status,
            "status_label": c.status_label,
            "manager_id": c.manager_id,
            "manager_name": c.manager.full_name if c.manager else "Не назначен",
            "deals_count": c.deals.count(),
            "projects_count": c.projects.count(),
            "total_deals_amount": c.total_deals_amount,
        }

    def serialize_deal_card(d: Deal) -> dict:
        return {
            "id": d.id,
            "code": d.code,
            "title": d.title,
            "stage": d.stage,
            "stage_label": d.stage_label,
            "stage_badge": d.stage_badge,
            "amount": d.amount or 0,
            "probability": d.probability or 0,
            "object_type": d.object_type or "",
            "area_sqm": d.area_sqm or 0,
            "design_stage": d.design_stage or "",
            "expected_close_date": d.expected_close_date.isoformat(),
            "expected_close_fmt": d.expected_close_date.strftime("%d.%m.%Y"),
            "client_id": d.client_id,
            "client_name": d.client.name if d.client else "—",
            "responsible_id": d.responsible_id,
            "responsible_name": d.responsible.full_name if d.responsible else "—",
            "project_id": d.project_id,
            "project_code": d.project.code if d.project else "",
        }

    def serialize_comment(c: TaskComment) -> dict:
        return {
            "id": c.id,
            "task_id": c.task_id,
            "author_id": c.author_id,
            "author_name": c.author.full_name,
            "author_position": c.author.position or "",
            "author_initials": c.author.initials,
            "author_avatar_bg": c.author.avatar_bg,
            "author_avatar_fg": c.author.avatar_fg,
            "body": c.body,
            "created_at": c.created_at.strftime("%d.%m.%Y %H:%M"),
        }

    def serialize_checklist_item(item: TaskChecklistItem) -> dict:
        return {
            "id": item.id,
            "task_id": item.task_id,
            "title": item.title,
            "is_done": bool(item.is_done),
            "position": item.position,
        }

    def touch_user_presence(user_obj: User, active_page: str = None) -> None:
        if not user_obj or not getattr(user_obj, "is_authenticated", False):
            return
        user_obj.last_seen_at = datetime.utcnow()
        if active_page:
            user_obj.active_page = str(active_page)[:120]

    def get_online_users_payload() -> list:
        cutoff = datetime.utcnow() - timedelta(seconds=45)
        online_users = (
            User.query.filter(
                User.is_active_user == True,
                User.last_seen_at != None,
                User.last_seen_at >= cutoff,
            )
            .order_by(User.full_name.asc())
            .all()
        )
        cur_id = current_user.id if current_user.is_authenticated else 0
        return [
            {
                "id": u.id,
                "full_name": u.full_name,
                "initials": u.initials,
                "avatar_bg": u.avatar_bg,
                "avatar_fg": u.avatar_fg,
                "role_label": u.role_label,
                "position": u.position or "",
                "active_page": u.active_page or "Рабочий стол",
                "is_self": u.id == cur_id,
            }
            for u in online_users
        ]

    # ==================== AUTH ====================

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))

        if request.method == "POST":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            user = User.query.filter_by(username=username).first()

            if user and user.check_password(password):
                if not user.is_active_user:
                    flash("Ваша учётная запись деактивирована администратором.", "danger")
                    return render_template("auth/login.html")
                user.last_seen_at = datetime.utcnow()
                user.active_page = "Дэшборд"
                db.session.commit()
                login_user(user, remember=bool(request.form.get("remember")))
                flash(f"Добро пожаловать, {user.full_name}!", "success")
                next_page = request.args.get("next")
                if next_page and next_page.startswith("/") and not next_page.startswith("//"):
                    return redirect(next_page)
                return redirect(url_for("dashboard"))
            flash("Неверный логин или пароль.", "danger")

        return render_template("auth/login.html")

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))

        if request.method == "POST":
            username = request.form.get("username", "").strip()
            full_name = request.form.get("full_name", "").strip()
            email = request.form.get("email", "").strip()
            department = request.form.get("department", "Разработка").strip()
            position = request.form.get("position", "Специалист").strip()
            password = request.form.get("password", "")

            if not username or not full_name or not email or not password:
                flash("Заполните все обязательные поля.", "danger")
                return render_template("auth/register.html")

            if User.query.filter((User.username == username) | (User.email == email)).first():
                flash("Пользователь с таким логином или email уже существует.", "danger")
                return render_template("auth/register.html")

            role = "admin" if User.query.count() == 0 else "employee"
            user = User(
                username=username,
                full_name=full_name,
                email=email,
                department=department,
                position=position,
                role=role,
            )
            user.set_password(password)
            db.session.add(user)
            db.session.commit()

            flash("Регистрация прошла успешно! Теперь вы можете войти.", "success")
            return redirect(url_for("login"))

        return render_template("auth/register.html")

    @app.route("/logout")
    @login_required
    def logout():
        current_user.last_seen_at = None
        db.session.commit()
        logout_user()
        flash("Вы вышли из системы.", "info")
        return redirect(url_for("login"))

    @app.route("/profile", methods=["GET", "POST"])
    @login_required
    def profile():
        if request.method == "POST":
            action = request.form.get("action")
            if action == "update_info":
                current_user.full_name = request.form.get("full_name", current_user.full_name).strip()
                current_user.position = request.form.get("position", current_user.position).strip()
                current_user.department = request.form.get("department", current_user.department).strip()
                db.session.commit()
                flash("Данные профиля обновлены.", "success")
            elif action == "change_password":
                old_pwd = request.form.get("old_password", "")
                new_pwd = request.form.get("new_password", "")
                if not current_user.check_password(old_pwd):
                    flash("Текущий пароль указан неверно.", "danger")
                elif len(new_pwd) < 5:
                    flash("Новый пароль должен быть не менее 5 символов.", "warning")
                else:
                    current_user.set_password(new_pwd)
                    db.session.commit()
                    flash("Пароль успешно изменён.", "success")
            return redirect(url_for("profile"))

        return render_template("auth/profile.html")

    # ==================== DASHBOARD (ИНТЕРАКТИВНЫЙ АНАЛИТИЧЕСКИЙ ДАШБОРД) ====================

    def _parse_dashboard_filters(args):
        scope = args.get("scope", "all")
        if scope not in ("all", "my"):
            scope = "all"
        period = args.get("period", "all")
        if period not in ("all", "7d", "30d", "90d", "quarter", "year", "custom"):
            period = "all"
        project_id = args.get("project_id", type=int)
        department = (args.get("department") or "").strip()
        employee_id = args.get("employee_id", type=int)
        date_from_str = (args.get("date_from") or "").strip()
        date_to_str = (args.get("date_to") or "").strip()

        today = date.today()
        start_dt = None
        end_dt = None

        if period == "7d":
            start_dt = today - timedelta(days=7)
            end_dt = today + timedelta(days=30)
        elif period == "30d":
            start_dt = today - timedelta(days=30)
            end_dt = today + timedelta(days=60)
        elif period == "90d":
            start_dt = today - timedelta(days=90)
            end_dt = today + timedelta(days=90)
        elif period == "quarter":
            q_month = ((today.month - 1) // 3) * 3 + 1
            start_dt = date(today.year, q_month, 1)
            end_dt = today + timedelta(days=90)
        elif period == "year":
            start_dt = date(today.year, 1, 1)
            end_dt = date(today.year, 12, 31)
        elif period == "custom":
            if date_from_str:
                try:
                    start_dt = datetime.strptime(date_from_str, "%Y-%m-%d").date()
                except ValueError:
                    start_dt = None
            if date_to_str:
                try:
                    end_dt = datetime.strptime(date_to_str, "%Y-%m-%d").date()
                except ValueError:
                    end_dt = None

        return {
            "scope": scope,
            "period": period,
            "project_id": project_id,
            "department": department,
            "employee_id": employee_id,
            "date_from": date_from_str,
            "date_to": date_to_str,
            "start_dt": start_dt,
            "end_dt": end_dt,
        }

    def build_dashboard_context(filters: dict):
        today = date.today()
        scope = filters["scope"]
        project_id = filters["project_id"]
        department = filters["department"]
        employee_id = filters["employee_id"]
        start_dt = filters["start_dt"]
        end_dt = filters["end_dt"]

        # Фильтр сотрудников (по отделу и конкретному исполнителю)
        users_q = User.query.filter_by(is_active_user=True)
        if department:
            users_q = users_q.filter(User.department == department)
        if employee_id:
            users_q = users_q.filter(User.id == employee_id)
        filtered_users = users_q.order_by(User.full_name).all()
        filtered_user_ids = {u.id for u in filtered_users}

        # Запрос задач с учётом всех фильтров
        tasks_q = Task.query
        if scope == "my":
            tasks_q = tasks_q.filter(Task.assignee_id == current_user.id)
        elif employee_id or department:
            if filtered_user_ids:
                tasks_q = tasks_q.filter(Task.assignee_id.in_(filtered_user_ids))
            else:
                tasks_q = tasks_q.filter(Task.id == -1)

        if project_id:
            tasks_q = tasks_q.filter(Task.project_id == project_id)
        if start_dt:
            tasks_q = tasks_q.filter(Task.due_date >= start_dt)
        if end_dt:
            tasks_q = tasks_q.filter(Task.due_date <= end_dt)

        all_tasks = tasks_q.all()
        total_tasks = len(all_tasks)
        new_count = sum(1 for t in all_tasks if t.status == "new")
        in_progress_count = sum(1 for t in all_tasks if t.status == "in_progress")
        review_count = sum(1 for t in all_tasks if t.status == "review")
        done_count = sum(1 for t in all_tasks if t.status == "done")
        overdue_count = sum(1 for t in all_tasks if t.is_overdue)
        avg_task_progress = round(sum(t.progress for t in all_tasks) / total_tasks) if total_tasks > 0 else 0

        # Загрузка команды по отфильтрованным задачам
        tasks_by_user = {}
        for t in all_tasks:
            tasks_by_user.setdefault(t.assignee_id, []).append(t)

        workload_labels = []
        workload_active = []
        workload_done = []
        workload_overdue = []
        for u in filtered_users:
            u_tasks = tasks_by_user.get(u.id, [])
            if u_tasks:
                short_name = " ".join(u.full_name.split()[:2])
                workload_labels.append(short_name)
                workload_active.append(sum(1 for t in u_tasks if t.status != "done" and not t.is_overdue))
                workload_overdue.append(sum(1 for t in u_tasks if t.is_overdue))
                workload_done.append(sum(1 for t in u_tasks if t.status == "done"))

        # Динамика выполнения задач по месяцам (последние 6 месяцев)
        month_names_ru = [
            "Янв", "Фев", "Мар", "Апр", "Май", "Июн",
            "Июл", "Авг", "Сен", "Окт", "Ноя", "Дек"
        ]
        month_keys = []
        month_labels = []
        cur_y, cur_m = today.year, today.month
        for offset in range(5, -1, -1):
            m = cur_m - offset
            y = cur_y
            while m <= 0:
                m += 12
                y -= 1
            month_keys.append((y, m))
            month_labels.append(f"{month_names_ru[m - 1]} {str(y)[2:]}")

        monthly_planned = [0] * 6
        monthly_completed = [0] * 6
        for t in all_tasks:
            ym = (t.due_date.year, t.due_date.month)
            if ym in month_keys:
                idx = month_keys.index(ym)
                monthly_planned[idx] += 1
                if t.status == "done":
                    monthly_completed[idx] += 1

        # Фильтрация проектов
        projects_q = Project.query.filter(Project.status.in_(["active", "planning"]))
        if project_id:
            projects_q = projects_q.filter(Project.id == project_id)
        active_projects = projects_q.all()

        # Ближайшие дедлайны задач
        upcoming_tasks = sorted(
            [t for t in all_tasks if t.status != "done"],
            key=lambda x: x.due_date
        )[:8]

        # Коммерческая воронка сделок с учётом фильтров
        deals_q = Deal.query
        if scope == "my":
            deals_q = deals_q.filter(Deal.responsible_id == current_user.id)
        elif employee_id or department:
            if filtered_user_ids:
                deals_q = deals_q.filter(Deal.responsible_id.in_(filtered_user_ids))
            else:
                deals_q = deals_q.filter(Deal.id == -1)
        if project_id:
            deals_q = deals_q.filter(Deal.project_id == project_id)
        if start_dt:
            deals_q = deals_q.filter(Deal.expected_close_date >= start_dt)
        if end_dt:
            deals_q = deals_q.filter(Deal.expected_close_date <= end_dt)

        filtered_deals = deals_q.all()
        open_deals = [d for d in filtered_deals if d.stage not in ("won", "lost")]
        won_deals = [d for d in filtered_deals if d.stage == "won"]

        active_clients_count = Client.query.filter(Client.status != "archive").count()
        active_deals_count = len(open_deals)
        pipeline_amount = sum((d.amount or 0.0) for d in open_deals)
        weighted_pipeline_amount = sum(d.weighted_amount for d in open_deals)
        won_deals_amount = sum((d.amount or 0.0) for d in won_deals)

        # Данные для графика воронки сделок (этапы -> количество и сумма в млн ₽)
        stage_order = [
            ("lead", "Новый лид"),
            ("briefing", "Брифинг и ТЗ"),
            ("proposal", "КП и расчёт"),
            ("negotiation", "Согласование"),
            ("won", "Договор подписан"),
        ]
        funnel_labels = [label for _, label in stage_order]
        funnel_counts = [sum(1 for d in filtered_deals if d.stage == st) for st, _ in stage_order]
        funnel_amounts_mln = [
            round(sum((d.amount or 0.0) for d in filtered_deals if d.stage == st) / 1_000_000.0, 2)
            for st, _ in stage_order
        ]

        # Бюджеты и прогресс проектов
        project_budget_labels = [p.code for p in active_projects[:8]]
        project_budgets_mln = [round((p.budget or 0.0) / 1_000_000.0, 2) for p in active_projects[:8]]
        project_progress_vals = [p.progress for p in active_projects[:8]]

        recent_deals = sorted(open_deals, key=lambda d: d.expected_close_date)[:5]

        # Финансовые показатели бюро (с учётом выбранного проекта и периода)
        tx_income_q = FinanceTransaction.query.filter_by(tx_type="income", status="confirmed")
        tx_expense_q = FinanceTransaction.query.filter_by(tx_type="expense", status="confirmed")
        inv_open_q = FinanceInvoice.query.filter(
            FinanceInvoice.status.in_(["issued", "partial", "overdue"])
        )
        if project_id:
            tx_income_q = tx_income_q.filter(FinanceTransaction.project_id == project_id)
            tx_expense_q = tx_expense_q.filter(FinanceTransaction.project_id == project_id)
            inv_open_q = inv_open_q.filter(FinanceInvoice.project_id == project_id)
        if start_dt:
            tx_income_q = tx_income_q.filter(FinanceTransaction.tx_date >= start_dt)
            tx_expense_q = tx_expense_q.filter(FinanceTransaction.tx_date >= start_dt)
            inv_open_q = inv_open_q.filter(FinanceInvoice.due_date >= start_dt)
        if end_dt:
            tx_income_q = tx_income_q.filter(FinanceTransaction.tx_date <= end_dt)
            tx_expense_q = tx_expense_q.filter(FinanceTransaction.tx_date <= end_dt)
            inv_open_q = inv_open_q.filter(FinanceInvoice.due_date <= end_dt)

        fin_income = sum(float(t.amount or 0.0) for t in tx_income_q.all())
        fin_expenses = sum(float(t.amount or 0.0) for t in tx_expense_q.all())
        fin_open_invoices = inv_open_q.all()
        fin_receivables = sum(i.remaining_amount for i in fin_open_invoices)
        fin_overdue_count = sum(1 for i in fin_open_invoices if i.is_overdue)

        # Справочники для выпадающих списков фильтров
        all_projects_list = Project.query.order_by(Project.code.asc()).all()
        all_staff_list = User.query.filter_by(is_active_user=True).order_by(User.full_name.asc()).all()
        departments_list = sorted({u.department for u in all_staff_list if u.department})

        return {
            "today": today,
            "filters": filters,
            "scope": scope,
            "total_tasks": total_tasks,
            "avg_task_progress": avg_task_progress,
            "active_clients_count": active_clients_count,
            "active_deals_count": active_deals_count,
            "pipeline_amount": pipeline_amount,
            "weighted_pipeline_amount": weighted_pipeline_amount,
            "won_deals_amount": won_deals_amount,
            "recent_deals": recent_deals,
            "fin_income": fin_income,
            "fin_expenses": fin_expenses,
            "fin_receivables": fin_receivables,
            "fin_overdue_count": fin_overdue_count,
            "fin_net_margin": fin_income - fin_expenses,
            "new_count": new_count,
            "in_progress_count": in_progress_count,
            "review_count": review_count,
            "done_count": done_count,
            "overdue_count": overdue_count,
            "active_projects": active_projects,
            "upcoming_tasks": upcoming_tasks,
            "workload_labels": workload_labels,
            "workload_active": workload_active,
            "workload_overdue": workload_overdue,
            "workload_done": workload_done,
            "month_labels": month_labels,
            "monthly_planned": monthly_planned,
            "monthly_completed": monthly_completed,
            "funnel_labels": funnel_labels,
            "funnel_counts": funnel_counts,
            "funnel_amounts_mln": funnel_amounts_mln,
            "project_budget_labels": project_budget_labels,
            "project_budgets_mln": project_budgets_mln,
            "project_progress_vals": project_progress_vals,
            "staff_count": len(all_staff_list),
            "all_projects_list": all_projects_list,
            "all_staff_list": all_staff_list,
            "departments_list": departments_list,
        }

    @app.route("/")
    @login_required
    def dashboard():
        filters = _parse_dashboard_filters(request.args)
        ctx = build_dashboard_context(filters)
        return render_template("dashboard.html", **ctx)

    @app.route("/api/dashboard/summary")
    @login_required
    def api_dashboard_summary():
        filters = _parse_dashboard_filters(request.args)
        ctx = build_dashboard_context(filters)
        done_pct = round((ctx["done_count"] / ctx["total_tasks"]) * 100) if ctx["total_tasks"] > 0 else 0
        payload = {
            "ok": True,
            "scope": ctx["scope"],
            "period": filters["period"],
            "total_tasks": ctx["total_tasks"],
            "avg_task_progress": ctx["avg_task_progress"],
            "new_count": ctx["new_count"],
            "in_progress_count": ctx["in_progress_count"],
            "review_count": ctx["review_count"],
            "done_count": ctx["done_count"],
            "overdue_count": ctx["overdue_count"],
            "done_pct": done_pct,
            "staff_count": ctx["staff_count"],
            "active_clients_count": ctx["active_clients_count"],
            "active_deals_count": ctx["active_deals_count"],
            "pipeline_amount": ctx["pipeline_amount"],
            "weighted_pipeline_amount": ctx["weighted_pipeline_amount"],
            "won_deals_amount": ctx["won_deals_amount"],
            "workload_labels": ctx["workload_labels"],
            "workload_active": ctx["workload_active"],
            "workload_overdue": ctx["workload_overdue"],
            "workload_done": ctx["workload_done"],
            "month_labels": ctx["month_labels"],
            "monthly_planned": ctx["monthly_planned"],
            "monthly_completed": ctx["monthly_completed"],
            "funnel_labels": ctx["funnel_labels"],
            "funnel_counts": ctx["funnel_counts"],
            "funnel_amounts_mln": ctx["funnel_amounts_mln"],
            "project_budget_labels": ctx["project_budget_labels"],
            "project_budgets_mln": ctx["project_budgets_mln"],
            "project_progress_vals": ctx["project_progress_vals"],
            "upcoming_tasks": [
                {
                    "id": t.id,
                    "title": t.title,
                    "project_code": t.project.code if t.project else "",
                    "project_title": t.project.title if t.project else "",
                    "assignee_name": t.assignee.full_name,
                    "assignee_initials": t.assignee.initials,
                    "assignee_avatar_style": t.assignee.avatar_style,
                    "start_date_fmt": t.start_date.strftime("%d.%m.%Y"),
                    "due_date_fmt": t.due_date.strftime("%d.%m.%Y"),
                    "is_overdue": t.is_overdue,
                    "status_badge": t.status_badge,
                    "status_label": t.status_label,
                    "progress": t.progress,
                    "checklist_done": t.checklist_stats["done"],
                    "checklist_total": t.checklist_stats["total"],
                    "comments_count": t.comments_count,
                }
                for t in ctx["upcoming_tasks"]
            ],
            "active_projects": [
                {
                    "id": p.id,
                    "code": p.code,
                    "title": p.title,
                    "progress": p.progress,
                    "manager_name": p.manager.full_name,
                    "end_date_fmt": p.end_date.strftime("%d.%m.%Y"),
                }
                for p in ctx["active_projects"]
            ],
            "recent_deals": [
                {
                    "id": d.id,
                    "code": d.code,
                    "title": d.title,
                    "object_type": d.object_type,
                    "area_sqm": d.area_sqm or 0,
                    "client_id": d.client.id if d.client else None,
                    "client_name": d.client.name if d.client else "—",
                    "stage_badge": d.stage_badge,
                    "stage_label": d.stage_label,
                    "amount": d.amount or 0,
                }
                for d in ctx["recent_deals"]
            ],
        }
        if current_user.can_manage_projects:
            payload.update({
                "fin_income": ctx["fin_income"],
                "fin_expenses": ctx["fin_expenses"],
                "fin_receivables": ctx["fin_receivables"],
                "fin_overdue_count": ctx["fin_overdue_count"],
                "fin_net_margin": ctx["fin_net_margin"],
            })
        return jsonify(payload)

    # ==================== TASKS (ЕДИНЫЙ РАЗДЕЛ: КАНБАН, СПИСОК, ГАНТ, КАЛЕНДАРЬ) ====================

    def _filtered_tasks_query(args):
        project_id = args.get("project_id", type=int)
        assignee_id = args.get("assignee_id", type=int)
        status = args.get("status", "")
        priority = args.get("priority", "")
        q = args.get("q", "").strip()

        query = Task.query
        if project_id:
            query = query.filter_by(project_id=project_id)
        if assignee_id:
            query = query.filter_by(assignee_id=assignee_id)
        if status:
            query = query.filter_by(status=status)
        if priority:
            query = query.filter_by(priority=priority)
        if q:
            query = query.filter(Task.title.ilike(f"%{q}%"))
        return query, project_id, assignee_id, status, priority, q

    @app.route("/tasks")
    @login_required
    def tasks_list():
        view_mode = request.args.get("view", "kanban")
        if view_mode not in ("kanban", "list", "gantt", "calendar"):
            view_mode = "kanban"

        query, project_id, assignee_id, status, priority, q = _filtered_tasks_query(request.args)
        edit_task_id = request.args.get("edit_task", type=int)

        if view_mode == "gantt":
            tasks = query.order_by(Task.project_id.asc(), Task.start_date.asc(), Task.id.asc()).all()
        else:
            tasks = query.order_by(Task.due_date.asc(), Task.id.desc()).all()

        all_tasks_for_select = Task.query.order_by(Task.project_id.asc(), Task.id.asc()).all()
        projects = Project.query.order_by(Project.code.asc(), Project.title.asc()).all()
        users = User.query.filter_by(is_active_user=True).order_by(User.full_name).all()
        active_user_ids = {u.id for u in users}
        extra_users = [
            t.assignee for t in tasks
            if t.assignee and t.assignee.id not in active_user_ids
        ]
        seen_extra = set()
        for eu in extra_users:
            if eu.id not in seen_extra:
                seen_extra.add(eu.id)
                users.append(eu)

        kanban_columns = {
            "new": [t for t in tasks if t.status == "new"],
            "in_progress": [t for t in tasks if t.status == "in_progress"],
            "review": [t for t in tasks if t.status == "review"],
            "done": [t for t in tasks if t.status == "done"],
        }
        kanban_hours = {
            col_key: int(round(sum(t.estimated_hours or 0 for t in col_tasks)))
            for col_key, col_tasks in kanban_columns.items()
        }

        task_ids = {t.id for t in tasks}
        dependency_links = []
        if task_ids:
            dependency_links = (
                TaskDependency.query.filter(
                    TaskDependency.predecessor_id.in_(task_ids)
                    | TaskDependency.successor_id.in_(task_ids)
                )
                .order_by(TaskDependency.id.asc())
                .all()
            )

        gantt_tasks = [serialize_gantt_task(t) for t in tasks]
        dependency_links_json = [serialize_dependency_link(l) for l in dependency_links]

        active_filters_count = sum(
            1 for val in (project_id, assignee_id, status, priority) if val
        )

        return render_template(
            "tasks/index.html",
            tasks=tasks,
            all_tasks_for_select=all_tasks_for_select,
            kanban_columns=kanban_columns,
            kanban_hours=kanban_hours,
            gantt_tasks=gantt_tasks,
            dependency_links=dependency_links,
            dependency_links_json=dependency_links_json,
            projects=projects,
            users=users,
            view_mode=view_mode,
            selected_project=project_id,
            selected_assignee=assignee_id,
            selected_status=status,
            selected_priority=priority,
            search_q=q,
            edit_task_id=edit_task_id,
            active_filters_count=active_filters_count,
            today=date.today(),
        )

    @app.route("/api/tasks/export.csv")
    @login_required
    def api_tasks_export_csv():
        query, *_ = _filtered_tasks_query(request.args)
        tasks = query.order_by(Task.project_id.asc(), Task.due_date.asc(), Task.id.asc()).all()

        output = io.StringIO()
        writer = csv.writer(output, delimiter=";")
        writer.writerow([
            "ID",
            "Код проекта",
            "Проект",
            "Задача",
            "Исполнитель",
            "Приоритет",
            "Статус",
            "Прогресс (%)",
            "Начало",
            "Дедлайн",
            "Оценка (ч)",
        ])
        for t in tasks:
            writer.writerow([
                t.id,
                t.project.code if t.project else "",
                t.project.title if t.project else "Без проекта",
                t.title,
                t.assignee.full_name,
                t.priority_label,
                t.status_label,
                t.progress,
                t.start_date.isoformat(),
                t.due_date.isoformat(),
                int(round(t.estimated_hours or 0)),
            ])

        csv_bytes = ("﻿" + output.getvalue()).encode("utf-8")
        return Response(
            csv_bytes,
            mimetype="text/csv; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=arch_crm_tasks.csv"},
        )

    def _create_task_internal(
        title: str,
        description: str = "",
        raw_status: str = "new",
        priority: str = "medium",
        start_str: str = None,
        due_str: str = None,
        raw_prog: int = None,
        estimated_hours: float = 8.0,
        project_id: int = None,
        assignee_id: int = None,
        predecessor_id: int = None,
    ) -> Task:
        start_dt = datetime.strptime(start_str[:10], "%Y-%m-%d").date() if start_str else date.today()
        due_dt = datetime.strptime(due_str[:10], "%Y-%m-%d").date() if due_str else start_dt + timedelta(days=3)
        if due_dt < start_dt:
            due_dt = start_dt

        if raw_status not in ("new", "in_progress", "review", "done"):
            raw_status = "new"
        if priority not in ("low", "medium", "high", "critical"):
            priority = "medium"

        if raw_prog is None:
            raw_prog = 100 if raw_status == "done" else 0
        else:
            raw_prog = max(0, min(100, int(raw_prog)))

        if raw_status == "done":
            raw_prog = 100
        elif raw_prog == 100 and raw_status not in ("done", "review"):
            raw_status = "done"
        elif raw_prog > 0 and raw_status == "new":
            raw_status = "in_progress"

        task = Task(
            title=title,
            description=description,
            status=raw_status,
            priority=priority,
            start_date=start_dt,
            due_date=due_dt,
            progress=raw_prog,
            estimated_hours=float(estimated_hours or 8.0),
            project_id=project_id or None,
            assignee_id=assignee_id or current_user.id,
            creator_id=current_user.id,
        )
        db.session.add(task)
        db.session.flush()

        if predecessor_id and predecessor_id != task.id:
            pred = db.session.get(Task, predecessor_id)
            if pred:
                dep = TaskDependency(predecessor_id=pred.id, successor_id=task.id, dependency_type="FS")
                db.session.add(dep)
                if task.start_date <= pred.due_date:
                    dur = max(0, (task.due_date - task.start_date).days)
                    task.start_date = pred.due_date + timedelta(days=1)
                    task.due_date = task.start_date + timedelta(days=dur)

        all_links_now = [serialize_dependency_link(l) for l in TaskDependency.query.order_by(TaskDependency.id.asc()).all()]
        emit_live_event(
            "task_created",
            "task",
            task.id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} добавил(а) задачу #{task.id} «{task.title}» → {task.assignee.full_name}",
            {
                "task_inline": serialize_task_inline(task),
                "task_gantt": serialize_gantt_task(task),
                "dependency_links": all_links_now,
            },
        )
        db.session.commit()
        return task

    @app.route("/tasks/create", methods=["POST"])
    @login_required
    def task_create():
        title = request.form.get("title", "").strip()
        if not title:
            flash("Название задачи обязательно.", "danger")
            return redirect(safe_redirect_target("tasks_list"))

        _create_task_internal(
            title=title,
            description=request.form.get("description", "").strip(),
            raw_status=request.form.get("status", "new"),
            priority=request.form.get("priority", "medium"),
            start_str=request.form.get("start_date"),
            due_str=request.form.get("due_date"),
            raw_prog=request.form.get("progress", type=int),
            estimated_hours=float(request.form.get("estimated_hours", 8.0) or 8.0),
            project_id=request.form.get("project_id", type=int) or None,
            assignee_id=request.form.get("assignee_id", type=int) or current_user.id,
            predecessor_id=request.form.get("predecessor_id", type=int) or None,
        )
        flash("Задача успешно создана.", "success")
        return redirect(safe_redirect_target("tasks_list"))

    @app.route("/api/tasks/quick-create", methods=["POST"])
    @login_required
    def api_task_quick_create():
        data = request.get_json(silent=True) or {}
        title = str(data.get("title") or "").strip()
        if not title:
            return jsonify({"ok": False, "error": "Введите название задачи."}), 400

        raw_pid = data.get("project_id")
        project_id = int(raw_pid) if raw_pid not in (None, "", 0, "0") else None
        raw_aid = data.get("assignee_id")
        assignee_id = int(raw_aid) if raw_aid not in (None, "", 0, "0") else current_user.id

        try:
            task = _create_task_internal(
                title=title,
                description=str(data.get("description") or "").strip(),
                raw_status=str(data.get("status") or "new"),
                priority=str(data.get("priority") or "medium"),
                start_str=data.get("start_date"),
                due_str=data.get("due_date"),
                raw_prog=data.get("progress"),
                estimated_hours=float(data.get("estimated_hours") or 8.0),
                project_id=project_id,
                assignee_id=assignee_id,
            )
        except ValueError:
            return jsonify({"ok": False, "error": "Некорректный формат даты."}), 400

        return jsonify({
            "ok": True,
            "task": serialize_task_inline(task),
            "task_gantt": serialize_gantt_task(task),
        })

    @app.route("/tasks/<int:task_id>/edit", methods=["POST"])
    @login_required
    def task_edit(task_id):
        task = db.get_or_404(Task, task_id)
        old_status = task.status
        old_progress = task.progress

        task.title = request.form.get("title", task.title).strip() or task.title
        task.description = request.form.get("description", task.description).strip()
        task.priority = request.form.get("priority", task.priority)

        start_str = request.form.get("start_date")
        due_str = request.form.get("due_date")
        if start_str:
            task.start_date = datetime.strptime(start_str, "%Y-%m-%d").date()
        if due_str:
            task.due_date = datetime.strptime(due_str, "%Y-%m-%d").date()
        if task.due_date < task.start_date:
            task.due_date = task.start_date

        submitted_status = request.form.get("status", task.status)
        if submitted_status not in ("new", "in_progress", "review", "done"):
            submitted_status = task.status
        prog = request.form.get("progress", type=int)

        if submitted_status == "done" and old_status != "done":
            task.status = "done"
            task.progress = 100
        elif submitted_status == "new" and old_status != "new" and (prog is None or prog == old_progress):
            task.status = "new"
            task.progress = 0
        elif prog is not None:
            clamped_prog = max(0, min(100, prog))
            task.progress = clamped_prog
            if clamped_prog == 100:
                task.status = "review" if submitted_status == "review" else "done"
            elif clamped_prog == 0:
                task.status = "in_progress" if submitted_status in ("in_progress", "review") else "new"
            else:
                if submitted_status in ("done", "new"):
                    task.status = "in_progress"
                else:
                    task.status = submitted_status
        else:
            task.status = submitted_status
            if task.status == "done":
                task.progress = 100

        task.estimated_hours = float(request.form.get("estimated_hours", task.estimated_hours) or task.estimated_hours)
        if "project_id" in request.form:
            task.project_id = request.form.get("project_id", type=int) or None
        assignee_id = request.form.get("assignee_id", type=int)
        if assignee_id:
            task.assignee_id = assignee_id

        all_links_now = [serialize_dependency_link(l) for l in TaskDependency.query.order_by(TaskDependency.id.asc()).all()]
        emit_live_event(
            "task_updated",
            "task",
            task.id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} обновил(а) задачу #{task.id} «{task.title}» ({task.status_label}, {task.progress}%)",
            {
                "task_inline": serialize_task_inline(task),
                "task_gantt": serialize_gantt_task(task),
                "dependency_links": all_links_now,
            },
        )
        db.session.commit()
        flash(f"Задача #{task.id} обновлена ({task.status_label}, {task.progress}%).", "success")
        return redirect(safe_redirect_target("tasks_list"))

    @app.route("/tasks/<int:task_id>/delete", methods=["POST"])
    @login_required
    def task_delete(task_id):
        task = db.get_or_404(Task, task_id)
        if not current_user.can_manage_projects and task.creator_id != current_user.id:
            flash("Удалять задачу может только автор задачи или руководитель.", "danger")
            return redirect(safe_redirect_target("tasks_list"))
        deleted_id = task.id
        deleted_title = task.title
        db.session.delete(task)
        db.session.flush()
        rem_links = [serialize_dependency_link(l) for l in TaskDependency.query.order_by(TaskDependency.id.asc()).all()]
        emit_live_event(
            "task_deleted",
            "task",
            deleted_id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} удалил(а) задачу #{deleted_id} «{deleted_title}»",
            {"deleted_id": deleted_id, "dependency_links": rem_links},
        )
        db.session.commit()
        flash("Задача удалена.", "info")
        return redirect(safe_redirect_target("tasks_list"))

    @app.route("/api/tasks/<int:task_id>", methods=["DELETE"])
    @login_required
    def api_task_delete(task_id):
        task = db.get_or_404(Task, task_id)
        if not current_user.can_manage_projects and task.creator_id != current_user.id:
            return jsonify({
                "ok": False,
                "error": "Удалять задачу может только автор задачи или руководитель.",
            }), 403
        deleted_id = task.id
        deleted_title = task.title
        db.session.delete(task)
        db.session.flush()
        rem_links = [serialize_dependency_link(l) for l in TaskDependency.query.order_by(TaskDependency.id.asc()).all()]
        emit_live_event(
            "task_deleted",
            "task",
            deleted_id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} удалил(а) задачу #{deleted_id} «{deleted_title}»",
            {"deleted_id": deleted_id, "dependency_links": rem_links},
        )
        db.session.commit()
        return jsonify({
            "ok": True,
            "deleted_id": deleted_id,
            "dependency_links": rem_links,
        })

    # ==================== TASK DETAILS, COMMENTS & CHECKLISTS (LIVE COLLABORATION) ====================

    @app.route("/api/tasks/<int:task_id>/details")
    @login_required
    def api_task_details(task_id):
        task = db.get_or_404(Task, task_id)
        projects = Project.query.order_by(Project.code.asc(), Project.title.asc()).all()
        users = User.query.filter_by(is_active_user=True).order_by(User.full_name.asc()).all()
        active_ids = {u.id for u in users}
        if task.assignee and task.assignee.id not in active_ids:
            users.append(task.assignee)
        other_tasks = (
            Task.query.filter(Task.id != task.id)
            .order_by(Task.project_id.asc(), Task.id.asc())
            .all()
        )
        return jsonify({
            "ok": True,
            "task": serialize_task_inline(task),
            "can_delete": bool(current_user.can_manage_projects or task.creator_id == current_user.id),
            "comments": [serialize_comment(c) for c in task.comments],
            "checklist": [serialize_checklist_item(item) for item in task.checklist_items],
            "projects": [
                {"id": p.id, "code": p.code, "title": p.title}
                for p in projects
            ],
            "users": [
                {
                    "id": u.id,
                    "full_name": u.full_name,
                    "initials": u.initials,
                    "avatar_bg": u.avatar_bg,
                    "avatar_fg": u.avatar_fg,
                    "position": u.position or "",
                    "department": u.department or "",
                    "is_active_user": bool(u.is_active_user),
                }
                for u in users
            ],
            "available_predecessors": [
                {
                    "id": ot.id,
                    "title": ot.title,
                    "project_code": ot.project.code if ot.project else "БЕЗ-ПР",
                }
                for ot in other_tasks
            ],
        })

    @app.route("/api/tasks/<int:task_id>/comments", methods=["POST"])
    @login_required
    def api_task_comment_create(task_id):
        task = db.get_or_404(Task, task_id)
        data = request.get_json(silent=True) or {}
        body = str(data.get("body") or "").strip()
        if not body:
            return jsonify({"ok": False, "error": "Текст комментария не может быть пустым."}), 400

        comment = TaskComment(
            task_id=task.id,
            author_id=current_user.id,
            body=body,
        )
        db.session.add(comment)
        db.session.flush()
        db.session.expire(task, ["comments"])

        comment_data = serialize_comment(comment)
        task_data = serialize_task_inline(task)
        emit_live_event(
            "task_comment_added",
            "task",
            task.id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} прокомментировал(а) задачу #{task.id} «{task.title}»",
            {
                "task_id": task.id,
                "comment": comment_data,
                "task_inline": task_data,
            },
        )
        db.session.commit()
        return jsonify({
            "ok": True,
            "comment": comment_data,
            "task": task_data,
        })

    @app.route("/api/tasks/<int:task_id>/checklist", methods=["POST"])
    @login_required
    def api_task_checklist_add(task_id):
        task = db.get_or_404(Task, task_id)
        data = request.get_json(silent=True) or {}
        title = str(data.get("title") or "").strip()
        if not title:
            return jsonify({"ok": False, "error": "Укажите название пункта чек-листа."}), 400

        next_pos = len(task.checklist_items)
        item = TaskChecklistItem(
            task_id=task.id,
            title=title[:220],
            is_done=False,
            position=next_pos,
        )
        db.session.add(item)
        db.session.flush()
        db.session.expire(task, ["checklist_items"])

        checklist_all = [serialize_checklist_item(i) for i in task.checklist_items]
        task_data = serialize_task_inline(task)
        emit_live_event(
            "task_checklist_updated",
            "task",
            task.id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} обновил(а) чек-лист задачи #{task.id} «{task.title}»",
            {
                "task_id": task.id,
                "checklist": checklist_all,
                "task_inline": task_data,
            },
        )
        db.session.commit()
        return jsonify({
            "ok": True,
            "item": serialize_checklist_item(item),
            "checklist": checklist_all,
            "task": task_data,
        })

    @app.route("/api/tasks/checklist/<int:item_id>/toggle", methods=["PATCH", "POST"])
    @login_required
    def api_task_checklist_toggle(item_id):
        item = db.get_or_404(TaskChecklistItem, item_id)
        task = item.task
        item.is_done = not bool(item.is_done)
        db.session.flush()
        db.session.expire(task, ["checklist_items"])

        checklist_all = [serialize_checklist_item(i) for i in task.checklist_items]
        task_data = serialize_task_inline(task)
        emit_live_event(
            "task_checklist_updated",
            "task",
            task.id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} обновил(а) чек-лист задачи #{task.id} ({task_data['checklist_done']}/{task_data['checklist_total']})",
            {
                "task_id": task.id,
                "checklist": checklist_all,
                "task_inline": task_data,
            },
        )
        db.session.commit()
        return jsonify({
            "ok": True,
            "item": serialize_checklist_item(item),
            "checklist": checklist_all,
            "task": task_data,
        })

    @app.route("/api/tasks/checklist/<int:item_id>", methods=["DELETE"])
    @login_required
    def api_task_checklist_delete(item_id):
        item = db.get_or_404(TaskChecklistItem, item_id)
        task = item.task
        db.session.delete(item)
        db.session.flush()
        db.session.expire(task, ["checklist_items"])

        checklist_all = [serialize_checklist_item(i) for i in task.checklist_items]
        task_data = serialize_task_inline(task)
        emit_live_event(
            "task_checklist_updated",
            "task",
            task.id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} удалил(а) пункт чек-листа задачи #{task.id}",
            {
                "task_id": task.id,
                "checklist": checklist_all,
                "task_inline": task_data,
            },
        )
        db.session.commit()
        return jsonify({
            "ok": True,
            "checklist": checklist_all,
            "task": task_data,
        })

    # ==================== INLINE TASK API ====================

    @app.route("/api/tasks/<int:task_id>", methods=["PATCH", "POST"])
    @login_required
    def api_task_inline_update(task_id):
        task = db.get_or_404(Task, task_id)
        data = request.get_json(silent=True) or {}

        if "title" in data:
            new_title = str(data.get("title") or "").strip()
            if not new_title:
                return jsonify({"ok": False, "error": "Название задачи не может быть пустым."}), 400
            task.title = new_title

        if "description" in data:
            task.description = str(data.get("description") or "").strip()

        if "project_id" in data:
            raw_pid = data.get("project_id")
            if raw_pid in (None, "", 0, "0"):
                task.project_id = None
            else:
                try:
                    pid = int(raw_pid)
                except (TypeError, ValueError):
                    return jsonify({"ok": False, "error": "Некорректный ID проекта."}), 400
                proj = db.session.get(Project, pid)
                if not proj:
                    return jsonify({"ok": False, "error": "Выбранный проект не найден."}), 404
                task.project_id = proj.id

        if "assignee_id" in data:
            try:
                aid = int(data.get("assignee_id"))
            except (TypeError, ValueError):
                return jsonify({"ok": False, "error": "Некорректный ID исполнителя."}), 400
            user_obj = db.session.get(User, aid)
            if not user_obj or not user_obj.is_active_user:
                return jsonify({"ok": False, "error": "Выбранный сотрудник не найден или деактивирован."}), 404
            task.assignee_id = user_obj.id

        if "priority" in data:
            new_prio = str(data.get("priority") or "").strip()
            if new_prio not in ("low", "medium", "high", "critical"):
                return jsonify({"ok": False, "error": "Некорректный приоритет."}), 400
            task.priority = new_prio

        if "status" in data:
            new_status = str(data.get("status") or "").strip()
            if new_status not in ("new", "in_progress", "review", "done"):
                return jsonify({"ok": False, "error": "Некорректный статус."}), 400
            old_status = task.status
            task.status = new_status
            if new_status == "done":
                task.progress = 100
            elif new_status == "new":
                if task.progress == 100 or old_status == "done":
                    task.progress = 0
            elif new_status == "in_progress":
                if task.progress == 0:
                    task.progress = 15
                elif task.progress == 100:
                    task.progress = 75
            elif new_status == "review":
                if task.progress == 100:
                    task.progress = 90
                elif task.progress == 0:
                    task.progress = 80

        if "progress" in data:
            try:
                raw_prog = int(data.get("progress"))
            except (TypeError, ValueError):
                return jsonify({"ok": False, "error": "Некорректное значение прогресса."}), 400
            old_prog = task.progress
            clamped_prog = max(0, min(100, raw_prog))
            task.progress = clamped_prog
            if "status" not in data or clamped_prog != old_prog:
                if clamped_prog == 100:
                    if task.status != "review":
                        task.status = "done"
                elif clamped_prog == 0:
                    if task.status == "done":
                        task.status = "new"
                else:
                    if task.status in ("new", "done"):
                        task.status = "in_progress"

        dates_changed = False
        new_start_dt = None
        new_due_dt = None

        if "start_date" in data and data["start_date"]:
            try:
                new_start_dt = datetime.strptime(str(data["start_date"])[:10], "%Y-%m-%d").date()
            except ValueError:
                return jsonify({"ok": False, "error": "Некорректный формат даты начала проекта."}), 400

        if "due_date" in data and data["due_date"]:
            try:
                new_due_dt = datetime.strptime(str(data["due_date"])[:10], "%Y-%m-%d").date()
            except ValueError:
                return jsonify({"ok": False, "error": "Некорректный формат даты конца проекта."}), 400

        if new_start_dt is not None and new_due_dt is not None:
            if new_due_dt < new_start_dt:
                return jsonify({"ok": False, "error": "Конец проекта не может быть раньше начала проекта."}), 400
            if task.start_date != new_start_dt or task.due_date != new_due_dt:
                task.start_date = new_start_dt
                task.due_date = new_due_dt
                dates_changed = True
        elif new_start_dt is not None:
            if task.start_date != new_start_dt:
                task.start_date = new_start_dt
                if task.due_date < task.start_date:
                    task.due_date = task.start_date
                dates_changed = True
        elif new_due_dt is not None:
            if new_due_dt < task.start_date:
                return jsonify({"ok": False, "error": "Конец проекта не может быть раньше начала проекта."}), 400
            if task.due_date != new_due_dt:
                task.due_date = new_due_dt
                dates_changed = True

        if "estimated_hours" in data:
            try:
                hrs = float(data["estimated_hours"])
                if hrs > 0:
                    task.estimated_hours = hrs
            except (TypeError, ValueError):
                return jsonify({"ok": False, "error": "Некорректная трудоёмкость."}), 400

        cascaded_ids = []
        if dates_changed and data.get("auto_cascade", True):
            cascaded_ids = cascade_task_dates(task)

        related_ids = set(cascaded_ids)
        for link in task.outgoing_links:
            related_ids.add(link.successor_id)
        related_ids.discard(task.id)

        related_tasks = Task.query.filter(Task.id.in_(related_ids)).all() if related_ids else []
        all_links_now = [serialize_dependency_link(l) for l in TaskDependency.query.order_by(TaskDependency.id.asc()).all()]
        emit_live_event(
            "task_updated",
            "task",
            task.id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} обновил(а) задачу #{task.id} «{task.title}» ({task.status_label}, {task.progress}%)",
            {
                "task_inline": serialize_task_inline(task),
                "task_gantt": serialize_gantt_task(task),
                "related_inline": [serialize_task_inline(rt) for rt in related_tasks],
                "related_gantt": [serialize_gantt_task(rt) for rt in related_tasks],
                "dependency_links": all_links_now,
            },
        )
        db.session.commit()
        return jsonify({
            "ok": True,
            "task": serialize_task_inline(task),
            "task_gantt": serialize_gantt_task(task),
            "cascaded_ids": cascaded_ids,
            "related_tasks": [serialize_task_inline(rt) for rt in related_tasks],
            "updated_tasks": [serialize_gantt_task(t) for t in [task, *related_tasks]],
            "dependency_links": all_links_now,
        })

    @app.route("/api/tasks/<int:task_id>/status", methods=["POST"])
    @login_required
    def api_task_status(task_id):
        task = db.get_or_404(Task, task_id)
        data = request.get_json(silent=True) or {}
        new_status = data.get("status")
        if new_status in ("new", "in_progress", "review", "done"):
            old_status = task.status
            task.status = new_status
            if new_status == "done":
                task.progress = 100
            elif new_status == "new":
                if task.progress == 100 or old_status == "done":
                    task.progress = 0
            elif new_status == "in_progress":
                if task.progress == 0:
                    task.progress = 10
                elif task.progress == 100:
                    task.progress = 75
            elif new_status == "review":
                if task.progress == 100:
                    task.progress = 90
                elif task.progress == 0:
                    task.progress = 80
            all_links_now = [serialize_dependency_link(l) for l in TaskDependency.query.order_by(TaskDependency.id.asc()).all()]
            emit_live_event(
                "task_updated",
                "task",
                task.id,
                current_user.id,
                current_user.full_name,
                f"{current_user.full_name} перевёл задачу #{task.id} в «{task.status_label}» ({task.progress}%)",
                {
                    "task_inline": serialize_task_inline(task),
                    "task_gantt": serialize_gantt_task(task),
                    "dependency_links": all_links_now,
                },
            )
            db.session.commit()
            return jsonify({
                "ok": True,
                "status": task.status,
                "status_label": task.status_label,
                "status_badge": task.status_badge,
                "progress": task.progress,
                "is_blocked": task.is_blocked,
            })
        return jsonify({"ok": False, "error": "Invalid status"}), 400

    @app.route("/api/tasks/<int:task_id>/dates", methods=["POST"])
    @login_required
    def api_task_dates(task_id):
        task = db.get_or_404(Task, task_id)
        data = request.get_json(silent=True) or {}
        if data.get("start_date"):
            task.start_date = datetime.strptime(data["start_date"][:10], "%Y-%m-%d").date()
        if data.get("due_date"):
            task.due_date = datetime.strptime(data["due_date"][:10], "%Y-%m-%d").date()
        if task.due_date < task.start_date:
            task.due_date = task.start_date

        if "progress" in data:
            new_prog = max(0, min(100, int(data["progress"])))
            task.progress = new_prog
            if new_prog == 100:
                task.status = "done"
            elif new_prog == 0 and task.status == "done":
                task.status = "new"
            elif 0 < new_prog < 100 and task.status in ("new", "done"):
                task.status = "in_progress"

        cascaded_ids = []
        if data.get("auto_cascade", True) and (data.get("start_date") or data.get("due_date")):
            cascaded_ids = cascade_task_dates(task)

        affected_ids = [task.id] + [cid for cid in cascaded_ids if cid != task.id]
        affected_tasks = Task.query.filter(Task.id.in_(affected_ids)).all()
        all_links = [serialize_dependency_link(l) for l in TaskDependency.query.order_by(TaskDependency.id.asc()).all()]
        emit_live_event(
            "task_updated",
            "task",
            task.id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} сдвинул сроки/прогресс задачи #{task.id} ({task.progress}%)",
            {
                "task_inline": serialize_task_inline(task),
                "task_gantt": serialize_gantt_task(task),
                "updated_tasks": [serialize_gantt_task(t) for t in affected_tasks],
                "related_inline": [serialize_task_inline(t) for t in affected_tasks if t.id != task.id],
                "dependency_links": all_links,
            },
        )
        db.session.commit()
        return jsonify({
            "ok": True,
            "cascaded_ids": cascaded_ids,
            "updated_tasks": [serialize_gantt_task(t) for t in affected_tasks],
            "dependency_links": all_links,
        })

    # ==================== TASK DEPENDENCIES (СВЯЗИ ЗАДАЧ) ====================

    @app.route("/tasks/dependencies/create", methods=["POST"])
    @login_required
    def task_dependency_create_form():
        pred_id = request.form.get("predecessor_id", type=int)
        succ_id = request.form.get("successor_id", type=int)
        auto_align = bool(request.form.get("auto_align"))

        if not pred_id or not succ_id:
            flash("Выберите обе задачи для создания связи.", "danger")
            return redirect(safe_redirect_target("tasks_list", view="gantt"))

        if pred_id == succ_id:
            flash("Задача не может зависеть сама от себя.", "warning")
            return redirect(safe_redirect_target("tasks_list", view="gantt"))

        if has_dependency_cycle(pred_id, succ_id):
            flash("Невозможно создать связь: обнаружена циклическая зависимость между задачами.", "danger")
            return redirect(safe_redirect_target("tasks_list", view="gantt"))

        existing = TaskDependency.query.filter_by(predecessor_id=pred_id, successor_id=succ_id).first()
        if existing:
            flash("Такая связь между задачами уже существует.", "info")
            return redirect(safe_redirect_target("tasks_list", view="gantt"))

        pred = db.get_or_404(Task, pred_id)
        succ = db.get_or_404(Task, succ_id)
        dep = TaskDependency(predecessor_id=pred.id, successor_id=succ.id, dependency_type="FS")
        db.session.add(dep)
        db.session.flush()

        cascaded_ids = []
        if auto_align:
            cascaded_ids = cascade_task_dates(pred)

        affected_ids = list({pred.id, succ.id, *cascaded_ids})
        affected_tasks = Task.query.filter(Task.id.in_(affected_ids)).all()
        all_links = [serialize_dependency_link(l) for l in TaskDependency.query.order_by(TaskDependency.id.asc()).all()]
        emit_live_event(
            "dep_created",
            "dependency",
            dep.id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} связал задачу #{pred.id} → #{succ.id}",
            {
                "updated_tasks": [serialize_gantt_task(t) for t in affected_tasks],
                "related_inline": [serialize_task_inline(t) for t in affected_tasks],
                "dependency_links": all_links,
            },
        )
        db.session.commit()
        flash(f"Связь создана: из «{pred.title}» теперь вытекает «{succ.title}».", "success")
        return redirect(safe_redirect_target("tasks_list", view="gantt"))

    @app.route("/tasks/dependencies/<int:dep_id>/delete", methods=["POST"])
    @login_required
    def task_dependency_delete_form(dep_id):
        dep = db.get_or_404(TaskDependency, dep_id)
        pred_id = dep.predecessor_id
        succ_id = dep.successor_id
        db.session.delete(dep)
        db.session.flush()
        rem_tasks = Task.query.filter(Task.id.in_([pred_id, succ_id])).all()
        rem_links = [serialize_dependency_link(l) for l in TaskDependency.query.order_by(TaskDependency.id.asc()).all()]
        emit_live_event(
            "dep_deleted",
            "dependency",
            dep_id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} удалил связь #{dep_id}",
            {
                "deleted_id": dep_id,
                "updated_tasks": [serialize_gantt_task(t) for t in rem_tasks],
                "related_inline": [serialize_task_inline(t) for t in rem_tasks],
                "dependency_links": rem_links,
            },
        )
        db.session.commit()
        flash("Связь между задачами удалена.", "info")
        return redirect(safe_redirect_target("tasks_list", view="gantt"))

    @app.route("/api/tasks/dependencies", methods=["POST"])
    @login_required
    def api_task_dependency_create():
        data = request.get_json(silent=True) or {}
        try:
            pred_id = int(data.get("predecessor_id", 0))
            succ_id = int(data.get("successor_id", 0))
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "Некорректные ID задач."}), 400

        auto_align = bool(data.get("auto_align", True))

        if not pred_id or not succ_id:
            return jsonify({"ok": False, "error": "Необходимо указать задачу-источник и зависимую задачу."}), 400

        if pred_id == succ_id:
            return jsonify({"ok": False, "error": "Задача не может ссылаться сама на себя."}), 400

        pred = db.session.get(Task, pred_id)
        succ = db.session.get(Task, succ_id)
        if not pred or not succ:
            return jsonify({"ok": False, "error": "Одна из выбранных задач не найдена."}), 404

        if has_dependency_cycle(pred_id, succ_id):
            return jsonify({
                "ok": False,
                "error": "Невозможно создать связь: образуется циклическая зависимость (A → B → ... → A)."
            }), 400

        existing = TaskDependency.query.filter_by(predecessor_id=pred_id, successor_id=succ_id).first()
        if existing:
            return jsonify({"ok": False, "error": "Эта связь уже существует."}), 409

        dep = TaskDependency(predecessor_id=pred.id, successor_id=succ.id, dependency_type="FS")
        db.session.add(dep)
        db.session.flush()

        cascaded_ids = []
        if auto_align:
            cascaded_ids = cascade_task_dates(pred)

        affected_ids = list({pred.id, succ.id, *cascaded_ids})
        affected_tasks = Task.query.filter(Task.id.in_(affected_ids)).all()
        all_links = [serialize_dependency_link(l) for l in TaskDependency.query.order_by(TaskDependency.id.asc()).all()]
        emit_live_event(
            "dep_created",
            "dependency",
            dep.id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} связал задачу #{pred.id} → #{succ.id}",
            {
                "updated_tasks": [serialize_gantt_task(t) for t in affected_tasks],
                "related_inline": [serialize_task_inline(t) for t in affected_tasks],
                "dependency_links": all_links,
            },
        )
        db.session.commit()
        return jsonify({
            "ok": True,
            "dependency": serialize_dependency_link(dep),
            "cascaded_ids": cascaded_ids,
            "updated_tasks": [serialize_gantt_task(t) for t in affected_tasks],
            "dependency_links": all_links,
        })

    @app.route("/api/tasks/dependencies/<int:dep_id>", methods=["DELETE"])
    @login_required
    def api_task_dependency_delete(dep_id):
        dep = db.get_or_404(TaskDependency, dep_id)
        pred_id = dep.predecessor_id
        succ_id = dep.successor_id
        db.session.delete(dep)
        db.session.flush()
        affected_tasks = Task.query.filter(Task.id.in_([pred_id, succ_id])).all()
        all_links = [serialize_dependency_link(l) for l in TaskDependency.query.order_by(TaskDependency.id.asc()).all()]
        emit_live_event(
            "dep_deleted",
            "dependency",
            dep_id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} разорвал связь #{dep_id} (#{pred_id} ↛ #{succ_id})",
            {
                "deleted_id": dep_id,
                "updated_tasks": [serialize_gantt_task(t) for t in affected_tasks],
                "related_inline": [serialize_task_inline(t) for t in affected_tasks],
                "dependency_links": all_links,
            },
        )
        db.session.commit()
        return jsonify({
            "ok": True,
            "deleted_id": dep_id,
            "updated_tasks": [serialize_gantt_task(t) for t in affected_tasks],
            "dependency_links": all_links,
        })

    @app.route("/tasks/gantt")
    @login_required
    def tasks_gantt():
        return redirect(
            url_for(
                "tasks_list",
                view="gantt",
                project_id=request.args.get("project_id", type=int),
                assignee_id=request.args.get("assignee_id", type=int),
                q=request.args.get("q", ""),
            )
        )

    # ==================== PROJECTS (ПРОЕКТЫ) ====================

    @app.route("/projects")
    @login_required
    def projects_list():
        status_filter = request.args.get("status", "")
        query = Project.query
        if status_filter:
            query = query.filter_by(status=status_filter)
        projects = query.order_by(Project.created_at.desc()).all()
        users = User.query.filter_by(is_active_user=True).order_by(User.full_name).all()
        clients = Client.query.filter(Client.status != "archive").order_by(Client.name.asc()).all()
        return render_template(
            "projects/index.html",
            projects=projects,
            users=users,
            clients=clients,
            status_filter=status_filter,
            today=date.today(),
        )

    @app.route("/projects/create", methods=["POST"])
    @login_required
    @manager_required
    def project_create():
        title = request.form.get("title", "").strip()
        if not title:
            flash("Введите название проекта.", "danger")
            return redirect(url_for("projects_list"))

        code = request.form.get("code", "").strip()
        if not code:
            code = f"PRJ-{100 + Project.query.count() + 1}"

        if Project.query.filter_by(code=code).first():
            code = f"{code}-{Project.query.count() + 1}"

        start_str = request.form.get("start_date")
        end_str = request.form.get("end_date")
        start_dt = datetime.strptime(start_str, "%Y-%m-%d").date() if start_str else date.today()
        end_dt = datetime.strptime(end_str, "%Y-%m-%d").date() if end_str else start_dt + timedelta(days=30)
        if end_dt < start_dt:
            end_dt = start_dt

        manager_id = request.form.get("manager_id", type=int) or current_user.id
        member_ids = request.form.getlist("member_ids", type=int)
        if manager_id not in member_ids:
            member_ids.append(manager_id)
        members = User.query.filter(User.id.in_(member_ids)).all()

        client_id = request.form.get("client_id", type=int)
        client_obj = db.session.get(Client, client_id) if client_id else None
        raw_client_name = request.form.get("client_name", "").strip()
        if client_obj:
            resolved_client_name = client_obj.name
        else:
            resolved_client_name = raw_client_name or "Внутренний проект"

        project = Project(
            code=code,
            title=title,
            description=request.form.get("description", "").strip(),
            client_name=resolved_client_name,
            client_id=client_obj.id if client_obj else None,
            status=request.form.get("status", "active"),
            priority=request.form.get("priority", "medium"),
            start_date=start_dt,
            end_date=end_dt,
            budget=float(request.form.get("budget", 0) or 0),
            manager_id=manager_id,
            members=members,
        )
        db.session.add(project)
        db.session.flush()
        emit_live_event(
            "project_created",
            "project",
            project.id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} создал(а) проект {project.code} «{project.title}»",
            {"project": serialize_project_card(project)},
        )
        db.session.commit()
        flash(f"Проект «{project.title}» создан.", "success")
        return redirect(url_for("project_detail", project_id=project.id))

    @app.route("/projects/<int:project_id>")
    @login_required
    def project_detail(project_id):
        project = db.get_or_404(Project, project_id)
        tasks = project.tasks.order_by(Task.due_date.asc()).all()
        users = User.query.filter_by(is_active_user=True).order_by(User.full_name).all()
        active_user_ids = {u.id for u in users}
        seen_extra = set()
        for t in tasks:
            if t.assignee and t.assignee.id not in active_user_ids and t.assignee.id not in seen_extra:
                seen_extra.add(t.assignee.id)
                users.append(t.assignee)
        projects = Project.query.order_by(Project.code.asc(), Project.title.asc()).all()
        clients = Client.query.order_by(Client.name.asc()).all()
        project_invoices = project.invoices.order_by(FinanceInvoice.issue_date.desc()).all()
        project_transactions = project.transactions.order_by(FinanceTransaction.tx_date.desc()).all()
        project_stages = project.payment_stages.order_by(PaymentStage.planned_date.asc()).all()
        project_contracts = project.contracts.order_by(Contract.contract_date.desc()).all()
        return render_template(
            "projects/detail.html",
            project=project,
            tasks=tasks,
            users=users,
            projects=projects,
            clients=clients,
            project_invoices=project_invoices,
            project_transactions=project_transactions,
            project_stages=project_stages,
            project_contracts=project_contracts,
            today=date.today(),
        )

    @app.route("/projects/<int:project_id>/edit", methods=["POST"])
    @login_required
    @manager_required
    def project_edit(project_id):
        project = db.get_or_404(Project, project_id)
        project.title = request.form.get("title", project.title).strip()
        project.description = request.form.get("description", project.description).strip()
        if "client_id" in request.form:
            cid = request.form.get("client_id", type=int)
            client_obj = db.session.get(Client, cid) if cid else None
            if client_obj:
                project.client_id = client_obj.id
                project.client_name = client_obj.name
            else:
                project.client_id = None
                custom_cname = request.form.get("client_name", "").strip()
                if custom_cname:
                    project.client_name = custom_cname
        else:
            project.client_name = request.form.get("client_name", project.client_name).strip()
        project.status = request.form.get("status", project.status)
        project.priority = request.form.get("priority", project.priority)
        project.budget = float(request.form.get("budget", project.budget) or 0)

        if request.form.get("start_date"):
            project.start_date = datetime.strptime(request.form["start_date"], "%Y-%m-%d").date()
        if request.form.get("end_date"):
            project.end_date = datetime.strptime(request.form["end_date"], "%Y-%m-%d").date()
        if project.end_date < project.start_date:
            project.end_date = project.start_date

        manager_id = request.form.get("manager_id", type=int)
        if manager_id:
            project.manager_id = manager_id

        member_ids = request.form.getlist("member_ids", type=int)
        if project.manager_id not in member_ids:
            member_ids.append(project.manager_id)
        project.members = User.query.filter(User.id.in_(member_ids)).all()

        emit_live_event(
            "project_updated",
            "project",
            project.id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} обновил(а) проект {project.code} «{project.title}»",
            {"project": serialize_project_card(project)},
        )
        db.session.commit()
        flash("Параметры проекта обновлены.", "success")
        return redirect(url_for("project_detail", project_id=project.id))

    @app.route("/projects/<int:project_id>/delete", methods=["POST"])
    @login_required
    @manager_required
    def project_delete(project_id):
        project = db.get_or_404(Project, project_id)
        del_id = project.id
        del_code = project.code
        del_title = project.title
        db.session.delete(project)
        emit_live_event(
            "project_deleted",
            "project",
            del_id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} удалил(а) проект {del_code} «{del_title}»",
            {"deleted_id": del_id},
        )
        db.session.commit()
        flash("Проект удалён.", "info")
        return redirect(url_for("projects_list"))

    # ==================== CALENDAR (ВКЛАДКА КАЛЕНДАРЬ В ЗАДАЧАХ) ====================

    @app.route("/calendar")
    @login_required
    def calendar_view():
        return redirect(
            url_for(
                "tasks_list",
                view="calendar",
                project_id=request.args.get("project_id", type=int),
                assignee_id=request.args.get("assignee_id", type=int),
                q=request.args.get("q", ""),
            )
        )

    @app.route("/api/calendar/events")
    @login_required
    def api_calendar_events():
        project_id = request.args.get("project_id", type=int)
        assignee_id = request.args.get("assignee_id", type=int)
        status = request.args.get("status", "")
        priority = request.args.get("priority", "")
        q = request.args.get("q", "").strip()
        only_my = request.args.get("only_my") == "1"

        items = []

        ev_query = CalendarEvent.query
        if project_id:
            ev_query = ev_query.filter_by(project_id=project_id)
        if q:
            ev_query = ev_query.filter(CalendarEvent.title.ilike(f"%{q}%"))
        for ev in ev_query.all():
            items.append(
                {
                    "id": f"event-{ev.id}",
                    "title": f"📅 {ev.title}",
                    "start": ev.start_datetime.isoformat(),
                    "end": ev.end_datetime.isoformat(),
                    "color": ev.color,
                    "extendedProps": {
                        "kind": "event",
                        "db_id": ev.id,
                        "description": ev.description,
                        "event_type": ev.event_type,
                        "project": ev.project.title if ev.project else "Общее событие",
                        "creator": ev.creator.full_name,
                    },
                }
            )

        t_query = Task.query
        if project_id:
            t_query = t_query.filter_by(project_id=project_id)
        if assignee_id:
            t_query = t_query.filter_by(assignee_id=assignee_id)
        if status:
            t_query = t_query.filter_by(status=status)
        if priority:
            t_query = t_query.filter_by(priority=priority)
        if q:
            t_query = t_query.filter(Task.title.ilike(f"%{q}%"))
        if only_my:
            t_query = t_query.filter_by(assignee_id=current_user.id)

        status_colors = {
            "new": "#64748b",
            "in_progress": "#2563eb",
            "review": "#f59e0b",
            "done": "#16a34a",
        }
        for t in t_query.all():
            color = "#dc2626" if t.is_overdue else status_colors.get(t.status, "#2563eb")
            end_exclusive = (t.due_date + timedelta(days=1)).isoformat()
            items.append(
                {
                    "id": f"task-{t.id}",
                    "title": f"✓ {t.title} ({t.assignee.full_name.split()[0]})",
                    "start": t.start_date.isoformat(),
                    "end": end_exclusive,
                    "allDay": True,
                    "color": color,
                    "extendedProps": {
                        "kind": "task",
                        "db_id": t.id,
                        "description": t.description,
                        "status": t.status_label,
                        "priority": t.priority_label,
                        "assignee": t.assignee.full_name,
                        "project": t.project.title if t.project else "Без проекта",
                        "progress": t.progress,
                    },
                }
            )

        return jsonify(items)

    @app.route("/calendar/events/create", methods=["POST"])
    @login_required
    def calendar_event_create():
        title = request.form.get("title", "").strip()
        if not title:
            flash("Укажите название события.", "danger")
            return redirect(safe_redirect_target("tasks_list", view="calendar"))

        start_str = request.form.get("start_datetime")
        end_str = request.form.get("end_datetime")
        start_dt = datetime.strptime(start_str, "%Y-%m-%dT%H:%M") if start_str else datetime.now()
        end_dt = datetime.strptime(end_str, "%Y-%m-%dT%H:%M") if end_str else start_dt + timedelta(hours=1)
        if end_dt < start_dt:
            end_dt = start_dt + timedelta(hours=1)

        ev = CalendarEvent(
            title=title,
            description=request.form.get("description", "").strip(),
            event_type=request.form.get("event_type", "meeting"),
            start_datetime=start_dt,
            end_datetime=end_dt,
            color=request.form.get("color", "#2563eb"),
            project_id=request.form.get("project_id", type=int) or None,
            creator_id=current_user.id,
        )
        db.session.add(ev)
        db.session.flush()
        emit_live_event(
            "event_created",
            "calendar_event",
            ev.id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} добавил(а) событие «{ev.title}» ({ev.start_datetime.strftime('%d.%m %H:%M')})",
            {"event_id": ev.id, "title": ev.title},
        )
        db.session.commit()
        flash("Событие добавлено в календарь.", "success")
        return redirect(safe_redirect_target("tasks_list", view="calendar"))

    @app.route("/calendar/events/<int:event_id>/delete", methods=["POST"])
    @login_required
    def calendar_event_delete(event_id):
        ev = db.get_or_404(CalendarEvent, event_id)
        if not current_user.can_manage_projects and ev.creator_id != current_user.id:
            flash("Вы не можете удалить это событие.", "danger")
            return redirect(url_for("tasks_list", view="calendar"))
        ev_id = ev.id
        ev_title = ev.title
        db.session.delete(ev)
        emit_live_event(
            "event_deleted",
            "calendar_event",
            ev_id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} удалил(а) событие «{ev_title}»",
            {"deleted_id": ev_id},
        )
        db.session.commit()
        flash("Событие удалено.", "info")
        return redirect(url_for("tasks_list", view="calendar"))


    # ==================== CLIENTS (БАЗА ЗАКАЗЧИКОВ БЮРО) ====================

    @app.route("/clients")
    @login_required
    def clients_list():
        q = request.args.get("q", "").strip()
        client_type = request.args.get("client_type", "").strip()
        status_filter = request.args.get("status", "").strip()

        query = Client.query
        if q:
            like_q = f"%{q}%"
            query = query.filter(
                (Client.name.ilike(like_q))
                | (Client.inn.ilike(like_q))
                | (Client.contact_person.ilike(like_q))
                | (Client.city_address.ilike(like_q))
            )
        if client_type:
            query = query.filter_by(client_type=client_type)
        if status_filter:
            query = query.filter_by(status=status_filter)

        clients = query.order_by(Client.created_at.desc()).all()
        users = User.query.filter_by(is_active_user=True).order_by(User.full_name).all()

        all_clients = Client.query.all()
        total_clients = len(all_clients)
        active_clients = sum(1 for c in all_clients if c.status == "active")
        potential_clients = sum(1 for c in all_clients if c.status == "potential")
        total_portfolio_budget = sum(c.total_deals_amount for c in all_clients)

        return render_template(
            "clients/index.html",
            clients=clients,
            users=users,
            q=q,
            client_type=client_type,
            status_filter=status_filter,
            total_clients=total_clients,
            active_clients=active_clients,
            potential_clients=potential_clients,
            total_portfolio_budget=total_portfolio_budget,
        )

    @app.route("/clients/create", methods=["POST"])
    @login_required
    def client_create():
        name = request.form.get("name", "").strip()
        if not name:
            flash("Укажите наименование заказчика или ФИО.", "danger")
            return redirect(url_for("clients_list"))

        manager_id = request.form.get("manager_id", type=int) or current_user.id
        client = Client(
            name=name,
            client_type=request.form.get("client_type", "company"),
            inn=request.form.get("inn", "").strip(),
            kpp=request.form.get("kpp", "").strip(),
            ogrn=request.form.get("ogrn", "").strip(),
            legal_address=request.form.get("legal_address", "").strip(),
            bank_name=request.form.get("bank_name", "").strip(),
            bik=request.form.get("bik", "").strip(),
            bank_account=request.form.get("bank_account", "").strip(),
            corr_account=request.form.get("corr_account", "").strip(),
            tax_mode=request.form.get("tax_mode", "Без НДС (УСН)").strip(),
            contact_person=request.form.get("contact_person", "").strip(),
            phone=request.form.get("phone", "").strip(),
            email=request.form.get("email", "").strip(),
            city_address=request.form.get("city_address", "").strip(),
            source=request.form.get("source", "Рекомендация").strip(),
            status=request.form.get("status", "active"),
            notes=request.form.get("notes", "").strip(),
            manager_id=manager_id,
            sync_status="pending",
        )
        db.session.add(client)
        db.session.flush()
        emit_live_event(
            "client_created",
            "client",
            client.id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} добавил(а) заказчика «{client.name}»",
            {"client": serialize_client_card(client)},
        )
        db.session.commit()
        flash(f"Заказчик «{client.name}» добавлен в базу.", "success")
        return redirect(url_for("client_detail", client_id=client.id))

    @app.route("/clients/<int:client_id>")
    @login_required
    def client_detail(client_id):
        client = db.get_or_404(Client, client_id)
        deals = client.deals.order_by(Deal.created_at.desc()).all()
        projects = client.projects.order_by(Project.created_at.desc()).all()
        invoices = client.invoices.order_by(FinanceInvoice.issue_date.desc()).all()
        contracts = client.contracts.order_by(Contract.contract_date.desc()).all()
        users = User.query.filter_by(is_active_user=True).order_by(User.full_name).all()
        return render_template(
            "clients/detail.html",
            client=client,
            deals=deals,
            projects=projects,
            invoices=invoices,
            contracts=contracts,
            users=users,
            today=date.today(),
        )

    @app.route("/clients/<int:client_id>/edit", methods=["POST"])
    @login_required
    def client_edit(client_id):
        client = db.get_or_404(Client, client_id)
        name = request.form.get("name", "").strip()
        if name:
            client.name = name
        client.client_type = request.form.get("client_type", client.client_type)
        client.inn = request.form.get("inn", "").strip()
        if "kpp" in request.form:
            client.kpp = request.form.get("kpp", "").strip()
        if "ogrn" in request.form:
            client.ogrn = request.form.get("ogrn", "").strip()
        if "legal_address" in request.form:
            client.legal_address = request.form.get("legal_address", "").strip()
        if "bank_name" in request.form:
            client.bank_name = request.form.get("bank_name", "").strip()
        if "bik" in request.form:
            client.bik = request.form.get("bik", "").strip()
        if "bank_account" in request.form:
            client.bank_account = request.form.get("bank_account", "").strip()
        if "corr_account" in request.form:
            client.corr_account = request.form.get("corr_account", "").strip()
        if "tax_mode" in request.form:
            client.tax_mode = request.form.get("tax_mode", client.tax_mode).strip()
        client.contact_person = request.form.get("contact_person", "").strip()
        client.phone = request.form.get("phone", "").strip()
        client.email = request.form.get("email", "").strip()
        client.city_address = request.form.get("city_address", "").strip()
        client.source = request.form.get("source", client.source).strip()
        client.status = request.form.get("status", client.status)
        client.notes = request.form.get("notes", "").strip()
        manager_id = request.form.get("manager_id", type=int)
        if manager_id:
            client.manager_id = manager_id
        if client.sync_status == "synced":
            client.sync_status = "pending"

        for p in client.projects.all():
            p.client_name = client.name

        emit_live_event(
            "client_updated",
            "client",
            client.id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} обновил(а) карточку клиента «{client.name}»",
            {"client": serialize_client_card(client)},
        )
        db.session.commit()
        flash("Данные заказчика обновлены.", "success")
        return redirect(url_for("client_detail", client_id=client.id))

    @app.route("/clients/<int:client_id>/delete", methods=["POST"])
    @login_required
    @manager_required
    def client_delete(client_id):
        client = db.get_or_404(Client, client_id)
        del_id = client.id
        del_name = client.name
        db.session.delete(client)
        emit_live_event(
            "client_deleted",
            "client",
            del_id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} удалил(а) клиента «{del_name}»",
            {"deleted_id": del_id},
        )
        db.session.commit()
        flash(f"Заказчик «{del_name}» удалён.", "info")
        return redirect(url_for("clients_list"))

    # ==================== DEALS (ВОРОНКА СДЕЛОК И ДОГОВОРОВ) ====================

    DEAL_STAGES = [
        ("lead", "Новый лид", "secondary", 20),
        ("briefing", "Брифинг и ТЗ", "info", 35),
        ("proposal", "КП и расчёт", "primary", 55),
        ("negotiation", "Согласование договора", "warning", 80),
        ("won", "Договор подписан", "success", 100),
        ("lost", "Отказ / Закрыта", "danger", 0),
    ]

    @app.route("/deals")
    @login_required
    def deals_list():
        view_mode = request.args.get("view", "kanban")
        stage_filter = request.args.get("stage", "").strip()
        client_filter = request.args.get("client_id", type=int)
        responsible_filter = request.args.get("responsible_id", type=int)
        q = request.args.get("q", "").strip()

        query = Deal.query
        if stage_filter:
            query = query.filter_by(stage=stage_filter)
        if client_filter:
            query = query.filter_by(client_id=client_filter)
        if responsible_filter:
            query = query.filter_by(responsible_id=responsible_filter)
        if q:
            like_q = f"%{q}%"
            query = query.filter(
                (Deal.title.ilike(like_q))
                | (Deal.code.ilike(like_q))
                | (Deal.object_type.ilike(like_q))
            )

        deals = query.order_by(Deal.created_at.desc()).all()
        deals_by_stage = {st[0]: [] for st in DEAL_STAGES}
        stage_totals = {st[0]: 0.0 for st in DEAL_STAGES}
        for d in deals:
            if d.stage in deals_by_stage:
                deals_by_stage[d.stage].append(d)
                stage_totals[d.stage] += float(d.amount or 0.0)

        open_deals = [d for d in deals if d.stage not in ("won", "lost")]
        won_deals = [d for d in deals if d.stage == "won"]
        total_pipeline = sum(float(d.amount or 0.0) for d in open_deals)
        weighted_pipeline = sum(d.weighted_amount for d in open_deals)
        total_won = sum(float(d.amount or 0.0) for d in won_deals)

        clients = Client.query.order_by(Client.name.asc()).all()
        users = User.query.filter_by(is_active_user=True).order_by(User.full_name).all()

        return render_template(
            "deals/index.html",
            deals=deals,
            deals_by_stage=deals_by_stage,
            stage_totals=stage_totals,
            deal_stages=DEAL_STAGES,
            view_mode=view_mode,
            stage_filter=stage_filter,
            client_filter=client_filter,
            responsible_filter=responsible_filter,
            q=q,
            total_pipeline=total_pipeline,
            weighted_pipeline=weighted_pipeline,
            total_won=total_won,
            clients=clients,
            users=users,
            today=date.today(),
        )

    @app.route("/deals/create", methods=["POST"])
    @login_required
    def deal_create():
        title = request.form.get("title", "").strip()
        if not title:
            flash("Укажите название сделки / объекта.", "danger")
            return redirect(url_for("deals_list"))

        client_id = request.form.get("client_id", type=int)
        new_client_name = request.form.get("new_client_name", "").strip()
        if not client_id and new_client_name:
            new_client = Client(
                name=new_client_name,
                client_type=request.form.get("new_client_type", "company"),
                contact_person=request.form.get("new_client_contact", "").strip(),
                phone=request.form.get("new_client_phone", "").strip(),
                status="potential",
                manager_id=current_user.id,
            )
            db.session.add(new_client)
            db.session.flush()
            client_id = new_client.id

        if not client_id or not db.session.get(Client, client_id):
            flash("Выберите существующего заказчика или введите название нового.", "danger")
            return redirect(url_for("deals_list"))

        code = request.form.get("code", "").strip()
        if not code:
            code = f"DEAL-{100 + Deal.query.count() + 1}"
        if Deal.query.filter_by(code=code).first():
            code = f"{code}-{Deal.query.count() + 1}"

        stage = request.form.get("stage", "lead")
        default_prob = dict((s[0], s[3]) for s in DEAL_STAGES).get(stage, 20)
        prob_raw = request.form.get("probability", type=int)
        probability = max(0, min(100, prob_raw if prob_raw is not None else default_prob))

        close_str = request.form.get("expected_close_date")
        close_dt = (
            datetime.strptime(close_str, "%Y-%m-%d").date()
            if close_str
            else date.today() + timedelta(days=14)
        )

        responsible_id = request.form.get("responsible_id", type=int) or current_user.id
        deal = Deal(
            code=code,
            title=title,
            stage=stage,
            amount=float(request.form.get("amount", 0) or 0),
            probability=probability,
            object_type=request.form.get("object_type", "Жилой объект").strip(),
            area_sqm=float(request.form.get("area_sqm", 0) or 0),
            design_stage=request.form.get("design_stage", "ЭП + П + РД").strip(),
            expected_close_date=close_dt,
            description=request.form.get("description", "").strip(),
            client_id=client_id,
            responsible_id=responsible_id,
        )
        db.session.add(deal)
        db.session.flush()
        emit_live_event(
            "deal_created",
            "deal",
            deal.id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} создал(а) сделку {deal.code} «{deal.title}»",
            {"deal": serialize_deal_card(deal)},
        )
        db.session.commit()
        flash(f"Сделка {deal.code} «{deal.title}» создана.", "success")
        return redirect(safe_redirect_target("deal_detail", deal_id=deal.id))

    @app.route("/deals/<int:deal_id>")
    @login_required
    def deal_detail(deal_id):
        deal = db.get_or_404(Deal, deal_id)
        clients = Client.query.order_by(Client.name.asc()).all()
        users = User.query.filter_by(is_active_user=True).order_by(User.full_name).all()
        projects = Project.query.order_by(Project.code.asc()).all()
        deal_contracts = deal.contracts.order_by(Contract.contract_date.desc()).all()
        deal_invoices = deal.invoices.order_by(FinanceInvoice.issue_date.desc()).all()
        return render_template(
            "deals/detail.html",
            deal=deal,
            deal_stages=DEAL_STAGES,
            clients=clients,
            users=users,
            projects=projects,
            deal_contracts=deal_contracts,
            deal_invoices=deal_invoices,
            today=date.today(),
        )

    @app.route("/deals/<int:deal_id>/edit", methods=["POST"])
    @login_required
    def deal_edit(deal_id):
        deal = db.get_or_404(Deal, deal_id)
        title = request.form.get("title", "").strip()
        if title:
            deal.title = title
        deal.stage = request.form.get("stage", deal.stage)
        deal.amount = float(request.form.get("amount", deal.amount) or 0)
        prob_raw = request.form.get("probability", type=int)
        if prob_raw is not None:
            deal.probability = max(0, min(100, prob_raw))
        deal.object_type = request.form.get("object_type", deal.object_type).strip()
        deal.area_sqm = float(request.form.get("area_sqm", deal.area_sqm) or 0)
        deal.design_stage = request.form.get("design_stage", deal.design_stage).strip()
        deal.description = request.form.get("description", "").strip()

        if request.form.get("expected_close_date"):
            deal.expected_close_date = datetime.strptime(
                request.form["expected_close_date"], "%Y-%m-%d"
            ).date()

        cid = request.form.get("client_id", type=int)
        if cid and db.session.get(Client, cid):
            deal.client_id = cid

        rid = request.form.get("responsible_id", type=int)
        if rid:
            deal.responsible_id = rid

        pid = request.form.get("project_id", type=int)
        if "project_id" in request.form:
            deal.project_id = pid if pid else None

        emit_live_event(
            "deal_updated",
            "deal",
            deal.id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} обновил(а) сделку {deal.code} «{deal.title}»",
            {"deal": serialize_deal_card(deal)},
        )
        db.session.commit()
        flash("Параметры сделки обновлены.", "success")
        return redirect(url_for("deal_detail", deal_id=deal.id))

    @app.route("/deals/<int:deal_id>/delete", methods=["POST"])
    @login_required
    @manager_required
    def deal_delete(deal_id):
        deal = db.get_or_404(Deal, deal_id)
        del_id = deal.id
        del_code = deal.code
        del_title = deal.title
        db.session.delete(deal)
        emit_live_event(
            "deal_deleted",
            "deal",
            del_id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} удалил(а) сделку {del_code} «{del_title}»",
            {"deleted_id": del_id},
        )
        db.session.commit()
        flash(f"Сделка {del_code} удалена.", "info")
        return redirect(url_for("deals_list"))

    @app.route("/api/deals/<int:deal_id>/stage", methods=["PATCH", "POST"])
    @login_required
    def api_deal_stage(deal_id):
        deal = db.get_or_404(Deal, deal_id)
        data = request.get_json(silent=True) or request.form or {}
        new_stage = (data.get("stage") or "").strip()
        valid_stages = {s[0]: s[3] for s in DEAL_STAGES}
        if new_stage not in valid_stages:
            return jsonify({"ok": False, "error": "Некорректный этап сделки"}), 400

        deal.stage = new_stage
        if "probability" in data and data["probability"] is not None:
            deal.probability = max(0, min(100, int(data["probability"])))
        else:
            deal.probability = valid_stages[new_stage]

        if new_stage == "won" and deal.client and deal.client.status == "potential":
            deal.client.status = "active"

        emit_live_event(
            "deal_stage_changed",
            "deal",
            deal.id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} перевёл(а) сделку {deal.code} на этап «{deal.stage_label}»",
            {"deal": serialize_deal_card(deal)},
        )
        db.session.commit()
        return jsonify({"ok": True, "deal": serialize_deal_card(deal)})

    @app.route("/deals/<int:deal_id>/convert-to-project", methods=["POST"])
    @login_required
    def deal_convert_to_project(deal_id):
        deal = db.get_or_404(Deal, deal_id)
        if deal.project_id and deal.project:
            flash(f"Сделка уже связана с проектом {deal.project.code}.", "info")
            return redirect(url_for("project_detail", project_id=deal.project.id))

        code = f"PRJ-{100 + Project.query.count() + 1}"
        if Project.query.filter_by(code=code).first():
            code = f"{code}-{Project.query.count() + 1}"

        manager_id = request.form.get("manager_id", type=int) or deal.responsible_id or current_user.id
        manager_user = db.session.get(User, manager_id) or current_user
        members = [manager_user]
        if current_user.id != manager_user.id:
            members.append(current_user)

        start_dt = date.today()
        end_dt = start_dt + timedelta(days=45)
        desc_parts = [
            f"Создано из сделки {deal.code}.",
            f"Тип объекта: {deal.object_type}, площадь: {deal.area_sqm:g} м², стадии: {deal.design_stage}."
            if deal.area_sqm
            else f"Тип объекта: {deal.object_type}, стадии: {deal.design_stage}.",
        ]
        if deal.description:
            desc_parts.append(deal.description)

        project = Project(
            code=code,
            title=deal.title,
            description=" ".join(desc_parts),
            client_name=deal.client.name if deal.client else "Заказчик",
            client_id=deal.client_id,
            status="active",
            priority="high",
            start_date=start_dt,
            end_date=end_dt,
            budget=deal.amount or 0.0,
            manager_id=manager_user.id,
            members=members,
        )
        db.session.add(project)
        db.session.flush()

        deal.stage = "won"
        deal.probability = 100
        deal.project_id = project.id
        if deal.client and deal.client.status == "potential":
            deal.client.status = "active"

        for ct in deal.contracts.all():
            if not ct.project_id:
                ct.project_id = project.id
        for inv in deal.invoices.all():
            if not inv.project_id:
                inv.project_id = project.id
        for st in deal.payment_stages.all():
            if not st.project_id:
                st.project_id = project.id

        emit_live_event(
            "deal_converted",
            "deal",
            deal.id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} перевёл(а) сделку {deal.code} в проект {project.code} «{project.title}»",
            {"deal": serialize_deal_card(deal), "project": serialize_project_card(project)},
        )
        db.session.commit()
        flash(f"Сделка {deal.code} успешно конвертирована в проект {project.code}!", "success")
        return redirect(url_for("project_detail", project_id=project.id))

    # ==================== ADMIN: USERS & ROLES ====================

    @app.route("/admin/users")
    @login_required
    @admin_required
    def admin_users():
        dept_filter = request.args.get("department", "")
        role_filter = request.args.get("role", "")
        q = request.args.get("q", "").strip()

        query = User.query
        if dept_filter:
            query = query.filter_by(department=dept_filter)
        if role_filter:
            query = query.filter_by(role=role_filter)
        if q:
            query = query.filter(
                (User.full_name.ilike(f"%{q}%"))
                | (User.username.ilike(f"%{q}%"))
                | (User.email.ilike(f"%{q}%"))
            )

        users = query.order_by(User.role.asc(), User.full_name.asc()).all()
        departments = [r[0] for r in db.session.query(User.department).distinct().all() if r[0]]
        return render_template(
            "admin/users.html",
            users=users,
            departments=departments,
            dept_filter=dept_filter,
            role_filter=role_filter,
            search_q=q,
        )

    @app.route("/admin/users/create", methods=["POST"])
    @login_required
    @admin_required
    def admin_user_create():
        username = request.form.get("username", "").strip()
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "").strip()
        role = request.form.get("role", "employee")
        department = request.form.get("department", "Разработка").strip()
        position = request.form.get("position", "Специалист").strip()

        if not username or not full_name or not email or not password:
            flash("Заполните все обязательные поля нового сотрудника.", "danger")
            return redirect(url_for("admin_users"))

        if User.query.filter((User.username == username) | (User.email == email)).first():
            flash("Логин или email уже заняты.", "danger")
            return redirect(url_for("admin_users"))

        if role not in ("admin", "manager", "employee"):
            role = "employee"

        u = User(
            username=username,
            full_name=full_name,
            email=email,
            role=role,
            department=department,
            position=position,
            is_active_user=True,
        )
        u.set_password(password)
        db.session.add(u)
        db.session.commit()
        flash(f"Сотрудник {full_name} ({u.role_label}) добавлен в систему.", "success")
        return redirect(url_for("admin_users"))

    @app.route("/admin/users/<int:user_id>/role", methods=["POST"])
    @login_required
    @admin_required
    def admin_user_role(user_id):
        user = db.get_or_404(User, user_id)
        new_role = request.form.get("role")
        if new_role not in ("admin", "manager", "employee"):
            flash("Некорректная роль.", "danger")
            return redirect(url_for("admin_users"))

        if user.id == current_user.id and new_role != "admin":
            other_admins = User.query.filter(
                User.id != current_user.id, User.role == "admin", User.is_active_user == True
            ).count()
            if other_admins == 0:
                flash("Нельзя снять права администратора с единственного активного администратора.", "warning")
                return redirect(url_for("admin_users"))

        user.role = new_role
        user.department = request.form.get("department", user.department).strip()
        user.position = request.form.get("position", user.position).strip()
        if "hourly_rate" in request.form:
            try:
                user.hourly_rate = max(0.0, float(request.form.get("hourly_rate") or 2500.0))
            except ValueError:
                pass

        new_password = request.form.get("new_password", "").strip()
        if new_password:
            user.set_password(new_password)

        db.session.commit()
        flash(f"Права и данные пользователя {user.full_name} обновлены ({user.role_label}).", "success")
        return redirect(url_for("admin_users"))

    @app.route("/admin/users/<int:user_id>/toggle", methods=["POST"])
    @login_required
    @admin_required
    def admin_user_toggle(user_id):
        user = db.get_or_404(User, user_id)
        if user.id == current_user.id:
            flash("Нельзя заблокировать собственную учётную запись.", "warning")
            return redirect(url_for("admin_users"))
        user.is_active_user = not user.is_active_user
        db.session.commit()
        state = "активирован" if user.is_active_user else "деактивирован"
        flash(f"Аккаунт {user.full_name} {state}.", "info")
        return redirect(url_for("admin_users"))

    register_finance_routes(app, manager_required, safe_redirect_target)

    with app.app_context():
        schema_upgrades = {
            "projects": [("client_id", "INTEGER")],
            "users": [("hourly_rate", "FLOAT DEFAULT 2500.0")],
            "clients": [
                ("kpp", "VARCHAR(20) DEFAULT ''"),
                ("ogrn", "VARCHAR(20) DEFAULT ''"),
                ("legal_address", "VARCHAR(250) DEFAULT ''"),
                ("bank_name", "VARCHAR(160) DEFAULT ''"),
                ("bik", "VARCHAR(20) DEFAULT ''"),
                ("bank_account", "VARCHAR(30) DEFAULT ''"),
                ("corr_account", "VARCHAR(30) DEFAULT ''"),
                ("tax_mode", "VARCHAR(40) DEFAULT 'Без НДС (УСН)'"),
                ("external_1c_guid", "VARCHAR(64)"),
                ("external_1c_code", "VARCHAR(40) DEFAULT ''"),
                ("sync_status", "VARCHAR(20) DEFAULT 'local'"),
                ("last_synced_at", "DATETIME"),
                ("updated_at", "DATETIME"),
            ],
        }
        try:
            insp = _sa_inspect(db.engine)
            existing_tables = set(insp.get_table_names())
            for tbl_name, cols_spec in schema_upgrades.items():
                if tbl_name not in existing_tables:
                    continue
                existing_cols = {col["name"] for col in insp.get_columns(tbl_name)}
                for col_name, col_ddl in cols_spec:
                    if col_name not in existing_cols:
                        db.session.execute(
                            _sa_text(f"ALTER TABLE {tbl_name} ADD COLUMN {col_name} {col_ddl}")
                        )
            db.session.commit()
        except Exception:
            db.session.rollback()
        db.create_all()
        seed_database()
        seed_finance_demo_data()

    # ==================== LIVE SYNC, PRESENCE & ACTIVITY FEED ====================

    @app.context_processor
    def inject_live_cursor():
        try:
            last_id = db.session.query(db.func.max(ActivityEvent.id)).scalar() or 0
        except Exception:
            last_id = 0
        return {"live_cursor": int(last_id)}

    def serialize_live_event(ev: ActivityEvent) -> dict:
        actor = ev.actor
        if actor:
            initials = actor.initials
            bg = actor.avatar_bg
            fg = actor.avatar_fg
        else:
            parts = (ev.actor_name or "С").strip().split()
            initials = (parts[0][0] + (parts[1][0] if len(parts) > 1 else "")).upper()
            bg = "#e2e8f0"
            fg = "#334155"

        return {
            "id": ev.id,
            "event_type": ev.event_type,
            "entity_type": ev.entity_type,
            "entity_id": ev.entity_id,
            "actor_id": ev.actor_id,
            "actor_name": ev.actor_name,
            "actor_initials": initials,
            "actor_avatar_bg": bg,
            "actor_avatar_fg": fg,
            "summary": ev.summary,
            "payload": ev.payload,
            "created_at": ev.created_at.isoformat() + "Z",
            "time_fmt": ev.created_at.strftime("%H:%M:%S"),
        }

    @app.route("/api/live/presence", methods=["GET", "POST"])
    @login_required
    def api_live_presence():
        if request.method == "POST":
            data = request.get_json(silent=True) or {}
            page_label = data.get("active_page")
            touch_user_presence(current_user, page_label)
            db.session.commit()
        else:
            touch_user_presence(current_user)
            db.session.commit()

        online = get_online_users_payload()
        return jsonify({
            "ok": True,
            "online_count": len(online),
            "users": online,
        })

    @app.route("/api/live/history")
    @login_required
    def api_live_history():
        limit = min(80, max(5, request.args.get("limit", 40, type=int)))
        evs = (
            ActivityEvent.query.order_by(ActivityEvent.id.desc())
            .limit(limit)
            .all()
        )
        return jsonify({
            "ok": True,
            "events": [serialize_live_event(e) for e in evs],
        })

    @app.route("/api/live/poll")
    @login_required
    def api_live_poll():
        touch_user_presence(current_user)
        db.session.commit()

        since = request.args.get("since", type=int)
        if since is None:
            last_id = db.session.query(db.func.max(ActivityEvent.id)).scalar() or 0
            return jsonify({"ok": True, "cursor": int(last_id), "events": []})
        evs = (
            ActivityEvent.query.filter(ActivityEvent.id > since)
            .order_by(ActivityEvent.id.asc())
            .limit(100)
            .all()
        )
        new_cursor = evs[-1].id if evs else since
        return jsonify({
            "ok": True,
            "cursor": int(new_cursor),
            "events": [serialize_live_event(e) for e in evs],
        })

    @app.route("/api/live/stream")
    @login_required
    def api_live_stream():
        start_cursor = request.args.get("since", type=int)
        if start_cursor is None:
            start_cursor = db.session.query(db.func.max(ActivityEvent.id)).scalar() or 0

        touch_user_presence(current_user)
        db.session.commit()

        def generate():
            cur_id = int(start_cursor)
            yield f"retry: 2000\nevent: hello\ndata: {_json.dumps({'cursor': cur_id})}\n\n"
            hb = 0
            while True:
                db.session.remove()
                evs = (
                    ActivityEvent.query.filter(ActivityEvent.id > cur_id)
                    .order_by(ActivityEvent.id.asc())
                    .limit(50)
                    .all()
                )
                if evs:
                    for e in evs:
                        cur_id = e.id
                        yield f"id: {cur_id}\nevent: crm_update\ndata: {_json.dumps(serialize_live_event(e), ensure_ascii=False)}\n\n"
                    hb = 0
                else:
                    hb += 1
                    if hb >= 15:
                        yield ": keepalive\n\n"
                        hb = 0
                _time.sleep(0.5)

        return Response(
            stream_with_context(generate()),
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    return app


if __name__ == "__main__":
    application = create_app()
    application.run(debug=True, host="127.0.0.1", port=5000)
