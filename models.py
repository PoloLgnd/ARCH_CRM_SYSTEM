from __future__ import annotations

import json as _json
import secrets as _secrets
from typing import Dict, List, Optional, Set, Tuple
from datetime import datetime, date, timedelta
from collections import deque
from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash

db = SQLAlchemy()

# Таблица связи многие-ко-многим для участников проекта
project_members = db.Table(
    "project_members",
    db.Column("project_id", db.Integer, db.ForeignKey("projects.id"), primary_key=True),
    db.Column("user_id", db.Integer, db.ForeignKey("users.id"), primary_key=True),
)

# Гармоничные контрастные палитры для аватарок сотрудников (фон, текст)
AVATAR_PALETTES: List[Tuple[str, str]] = [
    ("#dbeafe", "#1e40af"),  # Синий
    ("#dcfce7", "#166534"),  # Изумрудный
    ("#ede9fe", "#5b21b6"),  # Фиолетовый
    ("#fef3c7", "#92400e"),  # Янтарный
    ("#cffafe", "#155e75"),  # Бирюзовый
    ("#ffe4e6", "#9f1239"),  # Розовый
    ("#e0e7ff", "#3730a3"),  # Индиго
    ("#ccfbf1", "#115e59"),  # Морской
]


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), unique=True, nullable=False, index=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    position = db.Column(db.String(100), default="Специалист")
    department = db.Column(db.String(100), default="Разработка")
    password_hash = db.Column(db.String(256), nullable=False)
    # Роли: 'admin', 'manager', 'employee'
    role = db.Column(db.String(20), nullable=False, default="employee")
    hourly_rate = db.Column(db.Float, default=2500.0)
    is_active_user = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Поля присутствия в реальном времени (Live Presence)
    last_seen_at = db.Column(db.DateTime, nullable=True, index=True)
    active_page = db.Column(db.String(120), default="Рабочий стол")

    assigned_tasks = db.relationship(
        "Task", foreign_keys="Task.assignee_id", backref="assignee", lazy="dynamic"
    )
    created_tasks = db.relationship(
        "Task", foreign_keys="Task.creator_id", backref="creator", lazy="dynamic"
    )
    managed_projects = db.relationship(
        "Project", foreign_keys="Project.manager_id", backref="manager", lazy="dynamic"
    )

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    @property
    def is_active(self) -> bool:
        return self.is_active_user

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def can_manage_projects(self) -> bool:
        return self.role in ("admin", "manager")

    @property
    def is_online(self) -> bool:
        if not self.last_seen_at:
            return False
        return (datetime.utcnow() - self.last_seen_at) <= timedelta(seconds=45)

    @property
    def role_label(self) -> str:
        mapping = {
            "admin": "Администратор",
            "manager": "Руководитель",
            "employee": "Сотрудник",
        }
        return mapping.get(self.role, self.role)

    @property
    def initials(self) -> str:
        parts = self.full_name.strip().split()
        if len(parts) >= 2:
            return (parts[0][0] + parts[1][0]).upper()
        return self.full_name[:2].upper()

    @property
    def avatar_palette(self) -> Tuple[str, str]:
        seed_str = self.username or self.full_name or "user"
        idx = sum(ord(ch) * (i + 1) for i, ch in enumerate(seed_str)) % len(AVATAR_PALETTES)
        return AVATAR_PALETTES[idx]

    @property
    def avatar_bg(self) -> str:
        return self.avatar_palette[0]

    @property
    def avatar_fg(self) -> str:
        return self.avatar_palette[1]

    @property
    def avatar_style(self) -> str:
        bg, fg = self.avatar_palette
        return f"background-color: {bg}; color: {fg};"


class Project(db.Model):
    __tablename__ = "projects"

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), unique=True, nullable=False)
    title = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text, default="")
    client_name = db.Column(db.String(120), default="Внутренний проект")
    client_id = db.Column(
        db.Integer, db.ForeignKey("clients.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # Статусы: 'planning', 'active', 'on_hold', 'completed'
    status = db.Column(db.String(30), nullable=False, default="active")
    priority = db.Column(db.String(20), nullable=False, default="medium")
    start_date = db.Column(db.Date, nullable=False, default=date.today)
    end_date = db.Column(db.Date, nullable=False, default=date.today)
    budget = db.Column(db.Float, default=0.0)
    manager_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    tasks = db.relationship(
        "Task", backref="project", lazy="dynamic", cascade="all, delete-orphan"
    )
    members = db.relationship(
        "User",
        secondary=project_members,
        lazy="subquery",
        backref=db.backref("projects", lazy=True),
    )

    @property
    def progress(self) -> int:
        all_tasks = self.tasks.all()
        if not all_tasks:
            return 0
        total_progress = sum(t.progress for t in all_tasks)
        return round(total_progress / len(all_tasks))

    @property
    def status_label(self) -> str:
        return {
            "planning": "Планирование",
            "active": "В работе",
            "on_hold": "На паузе",
            "completed": "Завершён",
        }.get(self.status, self.status)

    @property
    def status_badge(self) -> str:
        return {
            "planning": "info",
            "active": "primary",
            "on_hold": "warning",
            "completed": "success",
        }.get(self.status, "secondary")

    @property
    def finance_summary(self) -> Dict[str, float]:
        """Агрегированные финансовые показатели по проекту (счета, оплаты, расходы, маржа)."""
        invoices = self.invoices.all() if hasattr(self, "invoices") else []
        txs = self.transactions.all() if hasattr(self, "transactions") else []
        acts = self.acts.all() if hasattr(self, "acts") else []

        invoiced = sum(float(inv.amount or 0.0) for inv in invoices if inv.status != "cancelled")
        paid_income = sum(
            float(tx.amount or 0.0)
            for tx in txs
            if tx.tx_type == "income" and tx.status == "confirmed"
        )
        # Если по счетам оплачено больше (например, без транзакции), учитываем максимум как факт
        paid_by_invoices = sum(
            float(inv.paid_amount or 0.0) for inv in invoices if inv.status != "cancelled"
        )
        paid = max(paid_income, paid_by_invoices) if paid_income == 0 else paid_income

        expenses = sum(
            float(tx.amount or 0.0)
            for tx in txs
            if tx.tx_type == "expense" and tx.status == "confirmed"
        )
        acted_amount = sum(
            float(a.amount or 0.0) for a in acts if a.status in ("sent", "signed")
        )
        labor_cost = 0.0
        for t in self.tasks.all():
            rate = float(t.assignee.hourly_rate or 2500.0) if t.assignee else 2500.0
            labor_cost += float(t.estimated_hours or 0.0) * rate

        budget_val = float(self.budget or 0.0)
        receivable = max(0.0, invoiced - paid)
        net_cash_margin = paid - expenses
        margin_pct = round((net_cash_margin / paid) * 100, 1) if paid > 0 else 0.0
        projected_margin = budget_val - expenses - labor_cost
        return {
            "budget": round(budget_val, 2),
            "invoiced": round(invoiced, 2),
            "paid": round(paid, 2),
            "receivable": round(receivable, 2),
            "expenses": round(expenses, 2),
            "acted_amount": round(acted_amount, 2),
            "labor_cost": round(labor_cost, 2),
            "net_margin": round(net_cash_margin, 2),
            "margin_pct": margin_pct,
            "projected_margin": round(projected_margin, 2),
        }




class Client(db.Model):
    """Заказчик / контрагент архитектурного бюро."""
    __tablename__ = "clients"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(160), nullable=False, index=True)
    # Типы: 'company' (Юрлицо / девелопер), 'individual' (Частный заказчик), 'government' (Госзаказчик)
    client_type = db.Column(db.String(20), nullable=False, default="company")
    inn = db.Column(db.String(20), default="")
    kpp = db.Column(db.String(20), default="")
    ogrn = db.Column(db.String(20), default="")
    legal_address = db.Column(db.String(250), default="")
    bank_name = db.Column(db.String(160), default="")
    bik = db.Column(db.String(20), default="")
    bank_account = db.Column(db.String(30), default="")
    corr_account = db.Column(db.String(30), default="")
    tax_mode = db.Column(db.String(40), default="Без НДС (УСН)")
    contact_person = db.Column(db.String(120), default="")
    phone = db.Column(db.String(40), default="")
    email = db.Column(db.String(120), default="")
    city_address = db.Column(db.String(200), default="")
    source = db.Column(db.String(60), default="Рекомендация")
    # Статусы: 'potential' (Потенциальный), 'active' (Действующий), 'archive' (Архив)
    status = db.Column(db.String(20), nullable=False, default="active")
    notes = db.Column(db.Text, default="")
    manager_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    external_1c_guid = db.Column(db.String(64), nullable=True, index=True)
    external_1c_code = db.Column(db.String(40), default="")
    sync_status = db.Column(db.String(20), default="local")
    last_synced_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    manager = db.relationship("User", foreign_keys=[manager_id], backref="managed_clients")
    deals = db.relationship(
        "Deal", backref="client", lazy="dynamic", cascade="all, delete-orphan"
    )
    projects = db.relationship(
        "Project", backref="client_record", lazy="dynamic"
    )

    @property
    def type_label(self) -> str:
        return {
            "company": "Юрлицо / Девелопер",
            "individual": "Частный заказчик",
            "government": "Госзаказчик",
        }.get(self.client_type, self.client_type)

    @property
    def type_badge(self) -> str:
        return {
            "company": "primary",
            "individual": "info text-dark",
            "government": "dark",
        }.get(self.client_type, "secondary")

    @property
    def status_label(self) -> str:
        return {
            "potential": "Потенциальный",
            "active": "Действующий",
            "archive": "В архиве",
        }.get(self.status, self.status)

    @property
    def status_badge(self) -> str:
        return {
            "potential": "warning text-dark",
            "active": "success",
            "archive": "secondary",
        }.get(self.status, "secondary")

    @property
    def initials(self) -> str:
        cleaned = (
            self.name.replace("ООО", "")
            .replace("АО", "")
            .replace("ГК", "")
            .replace("«", "")
            .replace("»", "")
            .replace('"', "")
            .strip()
        )
        parts = cleaned.split()
        if len(parts) >= 2:
            return (parts[0][0] + parts[1][0]).upper()
        return (cleaned[:2] or "КЛ").upper()

    @property
    def total_deals_amount(self) -> float:
        return sum((d.amount or 0.0) for d in self.deals.all() if d.stage != "lost")

    @property
    def won_deals_amount(self) -> float:
        return sum((d.amount or 0.0) for d in self.deals.all() if d.stage == "won")

    @property
    def invoiced_amount(self) -> float:
        invs = self.invoices.all() if hasattr(self, "invoices") else []
        return sum(float(i.amount or 0.0) for i in invs if i.status != "cancelled")

    @property
    def paid_amount(self) -> float:
        invs = self.invoices.all() if hasattr(self, "invoices") else []
        return sum(float(i.paid_amount or 0.0) for i in invs if i.status != "cancelled")

    @property
    def debt_amount(self) -> float:
        return max(0.0, self.invoiced_amount - self.paid_amount)

    @property
    def sync_label(self) -> str:
        return sync_status_meta(self.sync_status)[0]

    @property
    def sync_badge(self) -> str:
        return sync_status_meta(self.sync_status)[1]


class Deal(db.Model):
    """Сделка / договор на проектирование в воронке продаж архитектурного бюро."""
    __tablename__ = "deals"

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), unique=True, nullable=False)
    title = db.Column(db.String(180), nullable=False)
    # Этапы воронки: 'lead', 'briefing', 'proposal', 'negotiation', 'won', 'lost'
    stage = db.Column(db.String(30), nullable=False, default="lead", index=True)
    amount = db.Column(db.Float, default=0.0)
    probability = db.Column(db.Integer, default=20)
    object_type = db.Column(db.String(80), default="Жилой объект")
    area_sqm = db.Column(db.Float, default=0.0)
    design_stage = db.Column(db.String(60), default="ЭП + П + РД")
    expected_close_date = db.Column(db.Date, nullable=False, default=date.today)
    description = db.Column(db.Text, default="")

    client_id = db.Column(
        db.Integer, db.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    responsible_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    project_id = db.Column(
        db.Integer, db.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True
    )
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    responsible = db.relationship("User", foreign_keys=[responsible_id], backref="deals")
    project = db.relationship("Project", foreign_keys=[project_id], backref="source_deals")

    @property
    def stage_label(self) -> str:
        return {
            "lead": "Новый лид",
            "briefing": "Брифинг и ТЗ",
            "proposal": "КП и расчёт",
            "negotiation": "Согласование договора",
            "won": "Договор подписан",
            "lost": "Отказ / Закрыта",
        }.get(self.stage, self.stage)

    @property
    def stage_badge(self) -> str:
        return {
            "lead": "secondary",
            "briefing": "info text-dark",
            "proposal": "primary",
            "negotiation": "warning text-dark",
            "won": "success",
            "lost": "danger",
        }.get(self.stage, "secondary")

    @property
    def is_closed(self) -> bool:
        return self.stage in ("won", "lost")

    @property
    def weighted_amount(self) -> float:
        return round((self.amount or 0.0) * (max(0, min(100, self.probability or 0)) / 100.0), 2)


class TaskDependency(db.Model):
    """Связь между задачами в диаграмме Ганта (из predecessor вытекает successor)."""
    __tablename__ = "task_dependencies"

    id = db.Column(db.Integer, primary_key=True)
    predecessor_id = db.Column(
        db.Integer, db.ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False
    )
    successor_id = db.Column(
        db.Integer, db.ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False
    )
    # FS = Finish-to-Start (Окончание — Начало)
    dependency_type = db.Column(db.String(10), nullable=False, default="FS")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint("predecessor_id", "successor_id", name="uq_task_dependency"),
    )

    predecessor = db.relationship(
        "Task", foreign_keys=[predecessor_id], back_populates="outgoing_links"
    )
    successor = db.relationship(
        "Task", foreign_keys=[successor_id], back_populates="incoming_links"
    )


class Task(db.Model):
    __tablename__ = "tasks"

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, default="")
    # Статусы задач в ARCH_CRM: 'new', 'in_progress', 'review', 'done'
    status = db.Column(db.String(30), nullable=False, default="new")
    # Приоритеты: 'low', 'medium', 'high', 'critical'
    priority = db.Column(db.String(20), nullable=False, default="medium")
    start_date = db.Column(db.Date, nullable=False, default=date.today)
    due_date = db.Column(db.Date, nullable=False, default=date.today)
    progress = db.Column(db.Integer, default=0)
    estimated_hours = db.Column(db.Float, default=8.0)

    project_id = db.Column(db.Integer, db.ForeignKey("projects.id"), nullable=True)
    assignee_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    creator_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Исходящие связи (текущая задача -> зависимые задачи)
    outgoing_links = db.relationship(
        "TaskDependency",
        foreign_keys="TaskDependency.predecessor_id",
        back_populates="predecessor",
        cascade="all, delete-orphan",
    )
    # Входящие связи (задачи-источники -> текущая задача)
    incoming_links = db.relationship(
        "TaskDependency",
        foreign_keys="TaskDependency.successor_id",
        back_populates="successor",
        cascade="all, delete-orphan",
    )

    # Комментарии и чек-лист подзадач с live-синхронизацией
    comments = db.relationship(
        "TaskComment",
        back_populates="task",
        order_by="TaskComment.created_at.asc()",
        cascade="all, delete-orphan",
    )
    checklist_items = db.relationship(
        "TaskChecklistItem",
        back_populates="task",
        order_by="TaskChecklistItem.position.asc(), TaskChecklistItem.id.asc()",
        cascade="all, delete-orphan",
    )

    @property
    def predecessors(self) -> list:
        return [link.predecessor for link in self.incoming_links]

    @property
    def successors(self) -> list:
        return [link.successor for link in self.outgoing_links]

    @property
    def gantt_dependencies(self) -> str:
        """Строка ID предшественников через запятую для Frappe Gantt."""
        return ", ".join(str(link.predecessor_id) for link in self.incoming_links)

    @property
    def is_blocked(self) -> bool:
        """Задача считается заблокированной, если не завершена и хотя бы один предшественник не завершён."""
        if self.status == "done":
            return False
        return any(p.status != "done" for p in self.predecessors)

    @property
    def is_overdue(self) -> bool:
        return self.status != "done" and self.due_date < date.today()

    @property
    def comments_count(self) -> int:
        return len(self.comments)

    @property
    def checklist_stats(self) -> Dict[str, int]:
        items = self.checklist_items
        total = len(items)
        done = sum(1 for item in items if item.is_done)
        return {"done": done, "total": total}

    @property
    def status_label(self) -> str:
        return {
            "new": "Новая",
            "in_progress": "В работе",
            "review": "На проверке",
            "done": "Завершена",
        }.get(self.status, self.status)

    @property
    def status_badge(self) -> str:
        return {
            "new": "secondary",
            "in_progress": "primary",
            "review": "warning",
            "done": "success",
        }.get(self.status, "secondary")

    @property
    def priority_label(self) -> str:
        return {
            "low": "Низкий",
            "medium": "Средний",
            "high": "Высокий",
            "critical": "Критический",
        }.get(self.priority, self.priority)

    @property
    def priority_badge(self) -> str:
        return {
            "low": "light text-dark border",
            "medium": "info text-dark",
            "high": "warning text-dark",
            "critical": "danger",
        }.get(self.priority, "secondary")


class TaskComment(db.Model):
    """Комментарии участников к задаче с live-доставкой."""
    __tablename__ = "task_comments"

    id = db.Column(db.Integer, primary_key=True)
    task_id = db.Column(
        db.Integer, db.ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    author_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    body = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    task = db.relationship("Task", back_populates="comments")
    author = db.relationship("User", backref="task_comments")


class TaskChecklistItem(db.Model):
    """Пункты чек-листа (подзадачи) внутри карточки задачи."""
    __tablename__ = "task_checklist_items"

    id = db.Column(db.Integer, primary_key=True)
    task_id = db.Column(
        db.Integer, db.ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title = db.Column(db.String(220), nullable=False)
    is_done = db.Column(db.Boolean, default=False, nullable=False)
    position = db.Column(db.Integer, default=0, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    task = db.relationship("Task", back_populates="checklist_items")


class CalendarEvent(db.Model):
    __tablename__ = "calendar_events"

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text, default="")
    event_type = db.Column(db.String(30), default="meeting")  # meeting, milestone, release, personal
    start_datetime = db.Column(db.DateTime, nullable=False)
    end_datetime = db.Column(db.DateTime, nullable=False)
    all_day = db.Column(db.Boolean, default=False)
    color = db.Column(db.String(20), default="#2563eb")

    creator_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id"), nullable=True)

    creator = db.relationship("User", backref="events")
    project = db.relationship("Project", backref="events")


def has_dependency_cycle(predecessor_id: int, successor_id: int) -> bool:
    """Проверяет методом BFS, не образует ли связь predecessor -> successor цикл в графе задач."""
    if predecessor_id == successor_id:
        return True

    visited = set()
    queue = deque([successor_id])

    while queue:
        current_id = queue.popleft()
        if current_id == predecessor_id:
            return True
        if current_id in visited:
            continue
        visited.add(current_id)

        outgoing = TaskDependency.query.filter_by(predecessor_id=current_id).all()
        for link in outgoing:
            if link.successor_id not in visited:
                queue.append(link.successor_id)

    return False


def cascade_task_dates(root_task: Task, visited: Optional[Set[int]] = None) -> List[int]:
    """
    Каскадно сдвигает даты всех зависимых задач (Finish-to-Start),
    если дата начала зависимой задачи раньше или равна дате окончания предшественника.
    Сохраняет исходную длительность каждой сдвигаемой задачи.
    """
    if visited is None:
        visited = set()
    if root_task.id in visited:
        return []
    visited.add(root_task.id)

    updated_ids = []
    for link in root_task.outgoing_links:
        succ = link.successor
        if succ.start_date <= root_task.due_date:
            duration_days = max(0, (succ.due_date - succ.start_date).days)
            succ.start_date = root_task.due_date + timedelta(days=1)
            succ.due_date = succ.start_date + timedelta(days=duration_days)
            if succ.id not in updated_ids:
                updated_ids.append(succ.id)
            nested = cascade_task_dates(succ, visited)
            for nid in nested:
                if nid not in updated_ids:
                    updated_ids.append(nid)

    return updated_ids


class ActivityEvent(db.Model):
    """Журнал событий для live-синхронизации между пользователями (SSE + Poll)."""
    __tablename__ = "activity_events"

    id = db.Column(db.Integer, primary_key=True)
    event_type = db.Column(db.String(40), nullable=False, index=True)
    entity_type = db.Column(db.String(30), nullable=False)
    entity_id = db.Column(db.Integer, nullable=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    actor_name = db.Column(db.String(120), default="Система")
    summary = db.Column(db.String(255), default="")
    payload_json = db.Column(db.Text, nullable=False, default="{}")
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    actor = db.relationship("User", foreign_keys=[actor_id])

    @property
    def payload(self) -> dict:
        try:
            return _json.loads(self.payload_json or "{}")
        except Exception:
            return {}


def emit_live_event(
    event_type: str,
    entity_type: str,
    entity_id: Optional[int],
    actor_id: Optional[int],
    actor_name: str,
    summary: str,
    payload: Optional[dict] = None,
) -> ActivityEvent:
    """Добавляет событие в текущую транзакцию SQLAlchemy (до db.session.commit())."""
    ev = ActivityEvent(
        event_type=event_type,
        entity_type=entity_type,
        entity_id=entity_id,
        actor_id=actor_id,
        actor_name=actor_name,
        summary=summary,
        payload_json=_json.dumps(payload or {}, ensure_ascii=False),
    )
    db.session.add(ev)
    return ev


def sync_status_meta(sync_status: Optional[str]) -> Tuple[str, str]:
    """Возвращает человекочитаемый статус и Bootstrap-класс для статуса синхронизации с 1С."""
    return {
        "synced": ("Синхронизирован с 1С", "success"),
        "pending": ("Ожидает выгрузки в 1С", "warning text-dark"),
        "error": ("Ошибка обмена 1С", "danger"),
        "local": ("Только в CRM", "secondary"),
    }.get(sync_status or "local", ("Только в CRM", "secondary"))


class Contract(db.Model):
    """Договор на проектирование / оказание услуг с заказчиком (синхронизируется с 1С)."""
    __tablename__ = "contracts"

    id = db.Column(db.Integer, primary_key=True)
    number = db.Column(db.String(40), unique=True, nullable=False, index=True)
    title = db.Column(db.String(200), nullable=False)
    contract_date = db.Column(db.Date, nullable=False, default=date.today)
    valid_until = db.Column(db.Date, nullable=True)

    client_id = db.Column(
        db.Integer, db.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    deal_id = db.Column(
        db.Integer, db.ForeignKey("deals.id", ondelete="SET NULL"), nullable=True, index=True
    )
    project_id = db.Column(
        db.Integer, db.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )

    total_amount = db.Column(db.Float, nullable=False, default=0.0)
    vat_rate = db.Column(db.Float, nullable=False, default=0.0)
    status = db.Column(db.String(20), nullable=False, default="active")  # draft, active, completed, terminated
    notes = db.Column(db.Text, default="")

    external_1c_guid = db.Column(db.String(64), nullable=True, index=True)
    external_1c_code = db.Column(db.String(40), default="")
    sync_status = db.Column(db.String(20), default="local")
    last_synced_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    client = db.relationship("Client", backref=db.backref("contracts", lazy="dynamic"))
    deal = db.relationship("Deal", backref=db.backref("contracts", lazy="dynamic"))
    project = db.relationship("Project", backref=db.backref("contracts", lazy="dynamic"))

    @property
    def status_label(self) -> str:
        return {
            "draft": "Черновик",
            "active": "Действующий",
            "completed": "Исполнен",
            "terminated": "Расторгнут",
        }.get(self.status, self.status)

    @property
    def status_badge(self) -> str:
        return {
            "draft": "secondary",
            "active": "primary",
            "completed": "success",
            "terminated": "danger",
        }.get(self.status, "secondary")

    @property
    def sync_label(self) -> str:
        return sync_status_meta(self.sync_status)[0]

    @property
    def sync_badge(self) -> str:
        return sync_status_meta(self.sync_status)[1]


class PaymentStage(db.Model):
    """Этап оплаты по договору / проекту (аванс, ЭП, АГР, П, РД, АН)."""
    __tablename__ = "payment_stages"

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(160), nullable=False)
    stage_code = db.Column(db.String(30), default="Этап")
    percent = db.Column(db.Float, default=0.0)
    planned_amount = db.Column(db.Float, nullable=False, default=0.0)
    planned_date = db.Column(db.Date, nullable=False, default=date.today)
    status = db.Column(db.String(20), nullable=False, default="planned")  # planned, invoiced, paid, overdue
    position = db.Column(db.Integer, default=0)

    contract_id = db.Column(
        db.Integer, db.ForeignKey("contracts.id", ondelete="CASCADE"), nullable=True, index=True
    )
    project_id = db.Column(
        db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True
    )
    deal_id = db.Column(
        db.Integer, db.ForeignKey("deals.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    contract = db.relationship(
        "Contract",
        backref=db.backref("payment_stages", lazy="dynamic", order_by="PaymentStage.position.asc()"),
    )
    project = db.relationship(
        "Project",
        backref=db.backref("payment_stages", lazy="dynamic", order_by="PaymentStage.planned_date.asc()"),
    )
    deal = db.relationship("Deal", backref=db.backref("payment_stages", lazy="dynamic"))

    @property
    def effective_status(self) -> str:
        if self.status == "planned" and self.planned_date < date.today():
            return "overdue"
        return self.status

    @property
    def status_label(self) -> str:
        return {
            "planned": "Запланирован",
            "invoiced": "Выставлен счёт",
            "paid": "Оплачен",
            "overdue": "Просрочен",
        }.get(self.effective_status, self.status)

    @property
    def status_badge(self) -> str:
        return {
            "planned": "secondary",
            "invoiced": "info text-dark",
            "paid": "success",
            "overdue": "danger",
        }.get(self.effective_status, "secondary")


class FinanceInvoice(db.Model):
    """Счёт на оплату покупателю (выставляется в CRM и/или синхронизируется с 1С)."""
    __tablename__ = "finance_invoices"

    id = db.Column(db.Integer, primary_key=True)
    number = db.Column(db.String(40), unique=True, nullable=False, index=True)
    issue_date = db.Column(db.Date, nullable=False, default=date.today)
    due_date = db.Column(db.Date, nullable=False, default=lambda: date.today() + timedelta(days=10))
    title = db.Column(db.String(220), nullable=False)

    client_id = db.Column(
        db.Integer, db.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id = db.Column(
        db.Integer, db.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    deal_id = db.Column(
        db.Integer, db.ForeignKey("deals.id", ondelete="SET NULL"), nullable=True, index=True
    )
    contract_id = db.Column(
        db.Integer, db.ForeignKey("contracts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    payment_stage_id = db.Column(
        db.Integer, db.ForeignKey("payment_stages.id", ondelete="SET NULL"), nullable=True
    )
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)

    amount = db.Column(db.Float, nullable=False, default=0.0)
    vat_rate = db.Column(db.Float, nullable=False, default=0.0)
    paid_amount = db.Column(db.Float, nullable=False, default=0.0)
    # draft, issued, partial, paid, overdue, cancelled
    status = db.Column(db.String(20), nullable=False, default="issued", index=True)
    notes = db.Column(db.Text, default="")

    external_1c_guid = db.Column(db.String(64), nullable=True, index=True)
    external_1c_number = db.Column(db.String(40), default="")
    sync_status = db.Column(db.String(20), default="local")
    last_synced_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    client = db.relationship("Client", backref=db.backref("invoices", lazy="dynamic"))
    project = db.relationship("Project", backref=db.backref("invoices", lazy="dynamic"))
    deal = db.relationship("Deal", backref=db.backref("invoices", lazy="dynamic"))
    contract = db.relationship("Contract", backref=db.backref("invoices", lazy="dynamic"))
    payment_stage = db.relationship("PaymentStage", backref=db.backref("invoices", lazy="dynamic"))
    created_by = db.relationship("User", foreign_keys=[created_by_id])

    @property
    def remaining_amount(self) -> float:
        return round(max(0.0, float(self.amount or 0.0) - float(self.paid_amount or 0.0)), 2)

    @property
    def vat_amount(self) -> float:
        rate = float(self.vat_rate or 0.0)
        if rate <= 0:
            return 0.0
        return round(float(self.amount or 0.0) * rate / (100.0 + rate), 2)

    @property
    def is_overdue(self) -> bool:
        return self.status not in ("paid", "cancelled", "draft") and self.due_date < date.today()

    @property
    def effective_status(self) -> str:
        if self.is_overdue:
            return "overdue"
        return self.status

    @property
    def status_label(self) -> str:
        return {
            "draft": "Черновик",
            "issued": "Выставлен",
            "partial": "Оплачен частично",
            "paid": "Оплачен",
            "overdue": "Просрочен",
            "cancelled": "Отменён",
        }.get(self.effective_status, self.status)

    @property
    def status_badge(self) -> str:
        return {
            "draft": "secondary",
            "issued": "primary",
            "partial": "warning text-dark",
            "paid": "success",
            "overdue": "danger",
            "cancelled": "dark",
        }.get(self.effective_status, "secondary")

    @property
    def sync_label(self) -> str:
        return sync_status_meta(self.sync_status)[0]

    @property
    def sync_badge(self) -> str:
        return sync_status_meta(self.sync_status)[1]

    def recalculate_payment_status(self) -> None:
        """Пересчитывает оплаченную сумму и статус счёта на основе подтверждённых транзакций."""
        if self.status == "cancelled":
            return
        txs = self.transactions.filter_by(tx_type="income", status="confirmed").all()
        if txs:
            self.paid_amount = round(sum(float(t.amount or 0.0) for t in txs), 2)
        amt = float(self.amount or 0.0)
        paid = float(self.paid_amount or 0.0)
        if amt > 0 and paid >= amt - 0.01:
            self.status = "paid"
            if self.payment_stage:
                self.payment_stage.status = "paid"
        elif paid > 0:
            self.status = "partial"
            if self.payment_stage and self.payment_stage.status == "planned":
                self.payment_stage.status = "invoiced"
        elif self.status in ("paid", "partial"):
            self.status = "issued"


class FinanceTransaction(db.Model):
    """Финансовая операция (поступление от заказчика или расход по проекту/бюро)."""
    __tablename__ = "finance_transactions"

    id = db.Column(db.Integer, primary_key=True)
    tx_number = db.Column(db.String(50), default="", index=True)
    tx_type = db.Column(db.String(20), nullable=False, default="income", index=True)  # income | expense
    tx_date = db.Column(db.Date, nullable=False, default=date.today, index=True)
    amount = db.Column(db.Float, nullable=False, default=0.0)
    category = db.Column(db.String(100), nullable=False, default="Оплата по договору")
    counterparty_name = db.Column(db.String(160), default="")
    counterparty_inn = db.Column(db.String(20), default="")

    client_id = db.Column(
        db.Integer, db.ForeignKey("clients.id", ondelete="SET NULL"), nullable=True, index=True
    )
    project_id = db.Column(
        db.Integer, db.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    invoice_id = db.Column(
        db.Integer, db.ForeignKey("finance_invoices.id", ondelete="SET NULL"), nullable=True, index=True
    )
    contract_id = db.Column(
        db.Integer, db.ForeignKey("contracts.id", ondelete="SET NULL"), nullable=True
    )
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)

    payment_method = db.Column(db.String(20), default="bank")  # bank | cash | card
    purpose = db.Column(db.Text, default="")
    status = db.Column(db.String(20), nullable=False, default="confirmed")  # planned | confirmed | cancelled

    external_1c_guid = db.Column(db.String(64), nullable=True, index=True)
    external_1c_doc_type = db.Column(db.String(80), default="")
    sync_status = db.Column(db.String(20), default="local")
    last_synced_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    client = db.relationship("Client", backref=db.backref("transactions", lazy="dynamic"))
    project = db.relationship("Project", backref=db.backref("transactions", lazy="dynamic"))
    invoice = db.relationship("FinanceInvoice", backref=db.backref("transactions", lazy="dynamic"))
    contract = db.relationship("Contract", backref=db.backref("transactions", lazy="dynamic"))
    created_by = db.relationship("User", foreign_keys=[created_by_id])

    @property
    def type_label(self) -> str:
        return "Поступление" if self.tx_type == "income" else "Расход"

    @property
    def type_badge(self) -> str:
        return "success" if self.tx_type == "income" else "danger"

    @property
    def method_label(self) -> str:
        return {"bank": "Расчётный счёт", "cash": "Касса", "card": "Бизнес-карта"}.get(
            self.payment_method, self.payment_method
        )

    @property
    def sync_label(self) -> str:
        return sync_status_meta(self.sync_status)[0]

    @property
    def sync_badge(self) -> str:
        return sync_status_meta(self.sync_status)[1]


class FinanceAct(db.Model):
    """Акт выполненных работ / УПД / КС-2 (двусторонний обмен с РеализацияТоваровУслуг в 1С)."""
    __tablename__ = "finance_acts"

    id = db.Column(db.Integer, primary_key=True)
    number = db.Column(db.String(40), unique=True, nullable=False, index=True)
    act_date = db.Column(db.Date, nullable=False, default=date.today)
    title = db.Column(db.String(220), nullable=False)

    client_id = db.Column(
        db.Integer, db.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id = db.Column(
        db.Integer, db.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    contract_id = db.Column(
        db.Integer, db.ForeignKey("contracts.id", ondelete="SET NULL"), nullable=True
    )
    invoice_id = db.Column(
        db.Integer, db.ForeignKey("finance_invoices.id", ondelete="SET NULL"), nullable=True
    )

    amount = db.Column(db.Float, nullable=False, default=0.0)
    vat_rate = db.Column(db.Float, nullable=False, default=0.0)
    status = db.Column(db.String(20), nullable=False, default="draft")  # draft, sent, signed, rejected
    notes = db.Column(db.Text, default="")

    external_1c_guid = db.Column(db.String(64), nullable=True, index=True)
    sync_status = db.Column(db.String(20), default="local")
    last_synced_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    client = db.relationship("Client", backref=db.backref("acts", lazy="dynamic"))
    project = db.relationship("Project", backref=db.backref("acts", lazy="dynamic"))
    contract = db.relationship("Contract", backref=db.backref("acts", lazy="dynamic"))
    invoice = db.relationship("FinanceInvoice", backref=db.backref("acts", lazy="dynamic"))

    @property
    def status_label(self) -> str:
        return {
            "draft": "Черновик",
            "sent": "Передан заказчику",
            "signed": "Подписан (ЭДО / Бумага)",
            "rejected": "Замечания / Отклонён",
        }.get(self.status, self.status)

    @property
    def status_badge(self) -> str:
        return {
            "draft": "secondary",
            "sent": "info text-dark",
            "signed": "success",
            "rejected": "danger",
        }.get(self.status, "secondary")

    @property
    def sync_label(self) -> str:
        return sync_status_meta(self.sync_status)[0]

    @property
    def sync_badge(self) -> str:
        return sync_status_meta(self.sync_status)[1]


class Integration1CConfig(db.Model):
    """Конфигурация подключения и маппинга метаданных 1С (OData / HTTP-сервис / Эмулятор)."""
    __tablename__ = "integration_1c_configs"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False, default="1С:Бухгалтерия 3.0 (Основная база)")
    # mock_1c | odata_buh30 | odata_unf | http_service
    adapter_type = db.Column(db.String(30), nullable=False, default="mock_1c")
    is_enabled = db.Column(db.Boolean, default=True, nullable=False)
    # bidirectional | crm_to_1c | 1c_to_crm
    sync_direction = db.Column(db.String(20), nullable=False, default="bidirectional")

    base_url = db.Column(db.String(255), default="https://1c.your-company.ru/buh/odata/standard.odata")
    username = db.Column(db.String(100), default="odata_sync")
    password_enc = db.Column(db.String(255), default="")
    api_token = db.Column(db.String(128), nullable=False, default=lambda: _secrets.token_urlsafe(24))

    organization_name = db.Column(db.String(180), default="ООО «АРХ-БЮРО ПРОЕКТ»")
    organization_inn = db.Column(db.String(20), default="7709123456")
    organization_kpp = db.Column(db.String(20), default="770901001")
    organization_bik = db.Column(db.String(20), default="044525225")
    organization_bank = db.Column(db.String(160), default="ПАО СБЕРБАНК г. Москва")
    organization_account = db.Column(db.String(30), default="40702810938000123456")
    organization_corr_account = db.Column(db.String(30), default="30101810400000000225")
    default_vat_rate = db.Column(db.Float, default=0.0)
    auto_sync_minutes = db.Column(db.Integer, default=15)

    entity_mapping_json = db.Column(db.Text, nullable=False, default="{}")

    last_sync_at = db.Column(db.DateTime, nullable=True)
    last_sync_status = db.Column(db.String(20), default="never")  # never | success | partial | error
    last_sync_message = db.Column(db.String(255), default="Синхронизация ещё не запускалась")
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    @property
    def entity_mapping(self) -> dict:
        try:
            return _json.loads(self.entity_mapping_json or "{}")
        except Exception:
            return {}

    @property
    def adapter_label(self) -> str:
        return {
            "mock_1c": "1С:Бухгалтерия 3.0 (Встроенный стенд-эмулятор)",
            "odata_buh30": "1С:Бухгалтерия 3.0 / 1С:Фреш (REST OData)",
            "odata_unf": "1С:Управление нашей фирмой (REST OData)",
            "http_service": "1С HTTP-сервис / Локальный агент",
        }.get(self.adapter_type, self.adapter_type)


class Integration1CLog(db.Model):
    """Журнал операций двустороннего обмена между ARCH_CRM и 1С."""
    __tablename__ = "integration_1c_logs"

    id = db.Column(db.Integer, primary_key=True)
    direction = db.Column(db.String(30), nullable=False, default="bidirectional")
    adapter_type = db.Column(db.String(30), nullable=False, default="mock_1c")
    status = db.Column(db.String(20), nullable=False, default="success")  # success | partial | error
    entity_type = db.Column(db.String(30), nullable=False, default="batch")
    entity_id = db.Column(db.Integer, nullable=True)
    external_1c_guid = db.Column(db.String(64), nullable=True)
    summary = db.Column(db.String(255), nullable=False, default="")
    details_json = db.Column(db.Text, nullable=False, default="{}")
    created_count = db.Column(db.Integer, default=0)
    updated_count = db.Column(db.Integer, default=0)
    error_count = db.Column(db.Integer, default=0)
    actor_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    actor = db.relationship("User", foreign_keys=[actor_id])

    @property
    def details(self) -> dict:
        try:
            return _json.loads(self.details_json or "{}")
        except Exception:
            return {}


class Mock1CObject(db.Model):
    """Локальная виртуальная база 1С (для тестирования двустороннего OData-обмена без реального сервера 1С)."""
    __tablename__ = "mock_1c_objects"

    id = db.Column(db.Integer, primary_key=True)
    entity_kind = db.Column(db.String(100), nullable=False, index=True)
    ref_key = db.Column(db.String(64), unique=True, nullable=False, index=True)
    code_or_number = db.Column(db.String(80), default="", index=True)
    payload_json = db.Column(db.Text, nullable=False, default="{}")
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    @property
    def payload(self) -> dict:
        try:
            return _json.loads(self.payload_json or "{}")
        except Exception:
            return {}
