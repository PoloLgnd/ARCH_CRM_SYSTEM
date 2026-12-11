from __future__ import annotations

import csv
import hmac
import io
import json as _json
import secrets
from collections import defaultdict
from datetime import date, datetime, timedelta
from functools import wraps
from typing import Any, Dict, List, Optional

from flask import (
    Response,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required

from integrations import (
    DEFAULT_ONEC_MAPPINGS,
    OneCSyncEngine,
    export_1c_clientbank_file,
    generate_sync_agent_script,
    get_adapter,
    get_or_create_1c_config,
    import_1c_clientbank_file,
)
from integrations.onec_adapters import Mock1CAdapter, OneCAdapterError
from models import (
    Client,
    Contract,
    Deal,
    FinanceAct,
    FinanceInvoice,
    FinanceTransaction,
    Integration1CConfig,
    Integration1CLog,
    Mock1CObject,
    PaymentStage,
    Project,
    db,
    emit_live_event,
)


def _parse_date(raw: Optional[str], fallback: Optional[date] = None) -> date:
    val = (raw or "").strip()
    if val:
        try:
            return datetime.strptime(val[:10], "%Y-%m-%d").date()
        except ValueError:
            pass
    return fallback or date.today()


def _safe_float(raw: Any, default: float = 0.0) -> float:
    try:
        if raw is None or raw == "":
            return default
        return float(str(raw).replace(" ", "").replace(",", "."))
    except (ValueError, TypeError):
        return default


def _next_doc_number(model_cls, prefix: str, col_name: str = "number") -> str:
    year = date.today().year
    base = f"{prefix}-{year}-"
    count = model_cls.query.count() + 1
    candidate = f"{base}{count:03d}"
    while model_cls.query.filter(getattr(model_cls, col_name) == candidate).first():
        count += 1
        candidate = f"{base}{count:03d}"
    return candidate


def _mark_pending(obj: Any) -> None:
    if getattr(obj, "sync_status", None) == "synced":
        obj.sync_status = "pending"


def _build_finance_dashboard_data(
    period: str = "all",
    project_id: Optional[int] = None,
    client_id: Optional[int] = None,
) -> Dict[str, Any]:
    today = date.today()
    start_date_bound: Optional[date] = None
    if period == "month":
        start_date_bound = today.replace(day=1)
    elif period == "quarter":
        q_month = ((today.month - 1) // 3) * 3 + 1
        start_date_bound = today.replace(month=q_month, day=1)
    elif period == "year":
        start_date_bound = today.replace(month=1, day=1)

    inv_q = FinanceInvoice.query.filter(FinanceInvoice.status != "cancelled")
    tx_q = FinanceTransaction.query.filter(FinanceTransaction.status == "confirmed")
    act_q = FinanceAct.query
    ct_q = Contract.query.filter(Contract.status != "terminated")

    if project_id:
        inv_q = inv_q.filter_by(project_id=project_id)
        tx_q = tx_q.filter_by(project_id=project_id)
        act_q = act_q.filter_by(project_id=project_id)
        ct_q = ct_q.filter_by(project_id=project_id)
    if client_id:
        inv_q = inv_q.filter_by(client_id=client_id)
        tx_q = tx_q.filter_by(client_id=client_id)
        act_q = act_q.filter_by(client_id=client_id)
        ct_q = ct_q.filter_by(client_id=client_id)

    if start_date_bound:
        inv_q = inv_q.filter(FinanceInvoice.issue_date >= start_date_bound)
        tx_q = tx_q.filter(FinanceTransaction.tx_date >= start_date_bound)
        act_q = act_q.filter(FinanceAct.act_date >= start_date_bound)

    invoices = inv_q.order_by(FinanceInvoice.issue_date.desc()).all()
    transactions = tx_q.order_by(FinanceTransaction.tx_date.desc(), FinanceTransaction.id.desc()).all()
    acts = act_q.order_by(FinanceAct.act_date.desc()).all()
    contracts = ct_q.order_by(Contract.contract_date.desc()).all()

    total_contracted = round(sum(float(c.total_amount or 0.0) for c in contracts), 2)
    total_invoiced = round(sum(float(i.amount or 0.0) for i in invoices), 2)
    total_income = round(
        sum(float(t.amount or 0.0) for t in transactions if t.tx_type == "income"), 2
    )
    total_expenses = round(
        sum(float(t.amount or 0.0) for t in transactions if t.tx_type == "expense"), 2
    )
    total_acted = round(
        sum(float(a.amount or 0.0) for a in acts if a.status in ("sent", "signed")), 2
    )

    open_invoices = [i for i in invoices if i.status not in ("paid", "cancelled", "draft")]
    receivables_total = round(sum(i.remaining_amount for i in open_invoices), 2)
    overdue_invoices = [i for i in open_invoices if i.is_overdue]
    overdue_amount = round(sum(i.remaining_amount for i in overdue_invoices), 2)

    net_margin = round(total_income - total_expenses, 2)
    margin_pct = round((net_margin / total_income) * 100.0, 1) if total_income > 0 else 0.0

    # Помесячная агрегация ДДС (последние 4 месяца + текущий + следующий)
    month_keys: List[str] = []
    cur_m = today.replace(day=1)
    for offset in range(-4, 2):
        total_m = (cur_m.year * 12 + (cur_m.month - 1)) + offset
        y, m0 = divmod(total_m, 12)
        month_keys.append(f"{y:04d}-{m0 + 1:02d}")

    income_by_m: Dict[str, float] = defaultdict(float)
    expense_by_m: Dict[str, float] = defaultdict(float)
    planned_by_m: Dict[str, float] = defaultdict(float)

    for tx in transactions:
        mk = tx.tx_date.strftime("%Y-%m")
        if tx.tx_type == "income":
            income_by_m[mk] += float(tx.amount or 0.0)
        elif tx.tx_type == "expense":
            expense_by_m[mk] += float(tx.amount or 0.0)

    stages_q = PaymentStage.query
    if project_id:
        stages_q = stages_q.filter_by(project_id=project_id)
    all_stages = stages_q.order_by(PaymentStage.planned_date.asc()).all()
    for st in all_stages:
        if st.status != "paid":
            planned_by_m[st.planned_date.strftime("%Y-%m")] += float(st.planned_amount or 0.0)

    ru_months = {
        "01": "Янв", "02": "Фев", "03": "Мар", "04": "Апр",
        "05": "Май", "06": "Июн", "07": "Июл", "08": "Авг",
        "09": "Сен", "10": "Окт", "11": "Ноя", "12": "Дек",
    }
    monthly_labels = [f"{ru_months.get(k[5:], k[5:])} {k[:4]}" for k in month_keys]
    monthly_income = [round(income_by_m[k], 2) for k in month_keys]
    monthly_expense = [round(expense_by_m[k], 2) for k in month_keys]
    monthly_planned = [round(planned_by_m[k], 2) for k in month_keys]

    # Экономика проектов
    proj_q = Project.query.order_by(Project.created_at.desc())
    if project_id:
        proj_q = proj_q.filter_by(id=project_id)
    elif client_id:
        proj_q = proj_q.filter_by(client_id=client_id)
    projects = proj_q.all()

    project_economics = []
    for p in projects:
        fs = p.finance_summary
        p_stages = p.payment_stages.all()
        project_economics.append(
            {
                "project": p,
                "summary": fs,
                "stages_total": len(p_stages),
                "stages_paid": sum(1 for s in p_stages if s.status == "paid"),
            }
        )

    upcoming_stages = [s for s in all_stages if s.status != "paid"][:8]

    return {
        "today": today,
        "period": period,
        "project_filter": project_id,
        "client_filter": client_id,
        "total_contracted": total_contracted,
        "total_invoiced": total_invoiced,
        "total_income": total_income,
        "total_expenses": total_expenses,
        "total_acted": total_acted,
        "receivables_total": receivables_total,
        "overdue_invoices": overdue_invoices,
        "overdue_count": len(overdue_invoices),
        "overdue_amount": overdue_amount,
        "net_margin": net_margin,
        "margin_pct": margin_pct,
        "monthly_labels": monthly_labels,
        "monthly_income": monthly_income,
        "monthly_expense": monthly_expense,
        "monthly_planned": monthly_planned,
        "project_economics": project_economics,
        "upcoming_stages": upcoming_stages,
        "recent_transactions": transactions[:10],
        "open_invoices": open_invoices[:8],
        "contracts_count": len(contracts),
        "acts_count": len(acts),
    }


def register_finance_routes(app, manager_required, safe_redirect_target) -> None:
    """Регистрирует все маршруты финансового раздела и двустороннего обмена с 1С."""

    def api_1c_auth_required(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            cfg = get_or_create_1c_config()
            auth_hdr = request.headers.get("Authorization", "").strip()
            token_hdr = request.headers.get("X-1C-Token", "").strip()
            provided = ""
            if auth_hdr.lower().startswith("bearer "):
                provided = auth_hdr[7:].strip()
            elif token_hdr:
                provided = token_hdr

            if provided and cfg.api_token and hmac.compare_digest(provided, cfg.api_token):
                return f(*args, **kwargs)

            if current_user.is_authenticated and current_user.can_manage_projects:
                return f(*args, **kwargs)

            return jsonify({"ok": False, "error": "Unauthorized: invalid 1C API token"}), 401

        return decorated

    # -------------------- ГЛАВНАЯ СТРАНИЦА ФИНАНСОВ --------------------

    @app.route("/finance")
    @login_required
    @manager_required
    def finance_overview():
        period = request.args.get("period", "all").strip()
        project_id = request.args.get("project_id", type=int)
        client_id = request.args.get("client_id", type=int)

        ctx = _build_finance_dashboard_data(period=period, project_id=project_id, client_id=client_id)
        cfg = get_or_create_1c_config()
        all_projects = Project.query.order_by(Project.code.asc()).all()
        all_clients = Client.query.order_by(Client.name.asc()).all()
        contracts = Contract.query.order_by(Contract.contract_date.desc()).all()

        return render_template(
            "finance/index.html",
            **ctx,
            sync_config=cfg,
            all_projects=all_projects,
            all_clients=all_clients,
            contracts=contracts,
        )

    @app.route("/api/finance/summary")
    @login_required
    @manager_required
    def api_finance_summary():
        period = request.args.get("period", "all").strip()
        project_id = request.args.get("project_id", type=int)
        client_id = request.args.get("client_id", type=int)
        ctx = _build_finance_dashboard_data(period=period, project_id=project_id, client_id=client_id)
        return jsonify(
            {
                "ok": True,
                "total_contracted": ctx["total_contracted"],
                "total_invoiced": ctx["total_invoiced"],
                "total_income": ctx["total_income"],
                "total_expenses": ctx["total_expenses"],
                "receivables_total": ctx["receivables_total"],
                "overdue_count": ctx["overdue_count"],
                "overdue_amount": ctx["overdue_amount"],
                "net_margin": ctx["net_margin"],
                "margin_pct": ctx["margin_pct"],
                "monthly_labels": ctx["monthly_labels"],
                "monthly_income": ctx["monthly_income"],
                "monthly_expense": ctx["monthly_expense"],
                "monthly_planned": ctx["monthly_planned"],
            }
        )

    @app.route("/api/finance/export.csv")
    @login_required
    @manager_required
    def api_finance_export_csv():
        txs = FinanceTransaction.query.order_by(FinanceTransaction.tx_date.desc()).all()
        out = io.StringIO()
        writer = csv.writer(out, delimiter=";")
        writer.writerow(
            [
                "ID",
                "Дата",
                "Номер",
                "Тип",
                "Категория",
                "Сумма",
                "Контрагент",
                "ИНН",
                "Проект",
                "Счёт",
                "Назначение платежа",
                "Статус 1С",
            ]
        )
        for t in txs:
            writer.writerow(
                [
                    t.id,
                    t.tx_date.strftime("%d.%m.%Y"),
                    t.tx_number,
                    t.type_label,
                    t.category,
                    f"{t.amount:.2f}",
                    t.counterparty_name or (t.client.name if t.client else ""),
                    t.counterparty_inn or (t.client.inn if t.client else ""),
                    t.project.code if t.project else "",
                    t.invoice.number if t.invoice else "",
                    t.purpose,
                    t.sync_label,
                ]
            )
        csv_bytes = ("\ufeff" + out.getvalue()).encode("utf-8")
        return Response(
            csv_bytes,
            mimetype="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="arch_crm_finance.csv"'},
        )

    # -------------------- СЧЕТА, ДОГОВОРЫ И АКТЫ --------------------

    @app.route("/finance/invoices")
    @login_required
    @manager_required
    def finance_invoices():
        tab = request.args.get("tab", "invoices").strip()
        status_filter = request.args.get("status", "").strip()
        client_id = request.args.get("client_id", type=int)
        project_id = request.args.get("project_id", type=int)
        q = request.args.get("q", "").strip()

        inv_q = FinanceInvoice.query
        if client_id:
            inv_q = inv_q.filter_by(client_id=client_id)
        if project_id:
            inv_q = inv_q.filter_by(project_id=project_id)
        if q:
            like_q = f"%{q}%"
            inv_q = inv_q.filter(
                (FinanceInvoice.number.ilike(like_q)) | (FinanceInvoice.title.ilike(like_q))
            )
        all_invoices = inv_q.order_by(FinanceInvoice.issue_date.desc(), FinanceInvoice.id.desc()).all()
        if status_filter:
            invoices = [i for i in all_invoices if i.effective_status == status_filter]
        else:
            invoices = all_invoices

        contracts = Contract.query.order_by(Contract.contract_date.desc()).all()
        acts = FinanceAct.query.order_by(FinanceAct.act_date.desc()).all()
        clients = Client.query.order_by(Client.name.asc()).all()
        projects = Project.query.order_by(Project.code.asc()).all()
        deals = Deal.query.filter(Deal.stage != "lost").order_by(Deal.created_at.desc()).all()
        stages = PaymentStage.query.filter(PaymentStage.status != "paid").order_by(PaymentStage.planned_date.asc()).all()
        cfg = get_or_create_1c_config()

        return render_template(
            "finance/invoices.html",
            tab=tab,
            status_filter=status_filter,
            client_filter=client_id,
            project_filter=project_id,
            q=q,
            invoices=invoices,
            contracts=contracts,
            acts=acts,
            clients=clients,
            projects=projects,
            deals=deals,
            stages=stages,
            sync_config=cfg,
            today=date.today(),
            next_invoice_num=_next_doc_number(FinanceInvoice, "СЧ"),
            next_contract_num=_next_doc_number(Contract, "ДОГ"),
            next_act_num=_next_doc_number(FinanceAct, "АКТ"),
        )

    @app.route("/finance/invoices/<int:invoice_id>/print")
    @login_required
    @manager_required
    def finance_invoice_print(invoice_id):
        invoice = db.get_or_404(FinanceInvoice, invoice_id)
        cfg = get_or_create_1c_config()
        return render_template("finance/invoice_print.html", invoice=invoice, org=cfg)

    @app.route("/finance/contracts/create", methods=["POST"])
    @login_required
    @manager_required
    def contract_create():
        client_id = request.form.get("client_id", type=int)
        title = request.form.get("title", "").strip()
        if not client_id or not title or not db.session.get(Client, client_id):
            flash("Выберите заказчика и укажите предмет договора.", "danger")
            return redirect(safe_redirect_target("finance_invoices", tab="contracts"))

        number = request.form.get("number", "").strip() or _next_doc_number(Contract, "ДОГ")
        if Contract.query.filter_by(number=number).first():
            number = _next_doc_number(Contract, "ДОГ")

        ct = Contract(
            number=number,
            title=title,
            contract_date=_parse_date(request.form.get("contract_date")),
            valid_until=_parse_date(request.form.get("valid_until"), date.today() + timedelta(days=90))
            if request.form.get("valid_until")
            else None,
            client_id=client_id,
            deal_id=request.form.get("deal_id", type=int) or None,
            project_id=request.form.get("project_id", type=int) or None,
            total_amount=_safe_float(request.form.get("total_amount"), 0.0),
            vat_rate=_safe_float(request.form.get("vat_rate"), 0.0),
            status=request.form.get("status", "active"),
            notes=request.form.get("notes", "").strip(),
            sync_status="pending",
        )
        db.session.add(ct)
        db.session.flush()
        emit_live_event(
            "contract_created",
            "finance",
            ct.id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} оформил(а) договор {ct.number} на {ct.total_amount:,.0f} ₽",
            {"contract_id": ct.id},
        )
        db.session.commit()
        flash(f"Договор {ct.number} создан.", "success")
        return redirect(safe_redirect_target("finance_invoices", tab="contracts"))

    @app.route("/finance/contracts/<int:contract_id>/delete", methods=["POST"])
    @login_required
    @manager_required
    def contract_delete(contract_id):
        ct = db.get_or_404(Contract, contract_id)
        num = ct.number
        db.session.delete(ct)
        db.session.commit()
        flash(f"Договор {num} удалён.", "info")
        return redirect(safe_redirect_target("finance_invoices", tab="contracts"))

    @app.route("/finance/stages/create", methods=["POST"])
    @login_required
    @manager_required
    def payment_stage_create():
        title = request.form.get("title", "").strip()
        if not title:
            flash("Укажите название этапа оплаты.", "danger")
            return redirect(safe_redirect_target("finance_transactions", tab="stages"))

        st = PaymentStage(
            title=title,
            stage_code=request.form.get("stage_code", "Этап").strip(),
            percent=_safe_float(request.form.get("percent"), 0.0),
            planned_amount=_safe_float(request.form.get("planned_amount"), 0.0),
            planned_date=_parse_date(request.form.get("planned_date")),
            contract_id=request.form.get("contract_id", type=int) or None,
            project_id=request.form.get("project_id", type=int) or None,
            deal_id=request.form.get("deal_id", type=int) or None,
            status="planned",
        )
        db.session.add(st)
        db.session.commit()
        flash(f"Этап оплаты «{st.title}» добавлен в график.", "success")
        return redirect(safe_redirect_target("finance_transactions", tab="stages"))

    @app.route("/finance/stages/<int:stage_id>/delete", methods=["POST"])
    @login_required
    @manager_required
    def payment_stage_delete(stage_id):
        st = db.get_or_404(PaymentStage, stage_id)
        db.session.delete(st)
        db.session.commit()
        flash("Этап оплаты удалён.", "info")
        return redirect(safe_redirect_target("finance_transactions", tab="stages"))

    @app.route("/finance/invoices/create", methods=["POST"])
    @login_required
    @manager_required
    def invoice_create():
        client_id = request.form.get("client_id", type=int)
        title = request.form.get("title", "").strip()
        amount = _safe_float(request.form.get("amount"), 0.0)
        if not client_id or not title or amount <= 0 or not db.session.get(Client, client_id):
            flash("Укажите заказчика, назначение платежа и корректную сумму счёта.", "danger")
            return redirect(safe_redirect_target("finance_invoices"))

        number = request.form.get("number", "").strip() or _next_doc_number(FinanceInvoice, "СЧ")
        if FinanceInvoice.query.filter_by(number=number).first():
            number = _next_doc_number(FinanceInvoice, "СЧ")

        issue_dt = _parse_date(request.form.get("issue_date"))
        due_dt = _parse_date(request.form.get("due_date"), issue_dt + timedelta(days=10))
        stage_id = request.form.get("payment_stage_id", type=int) or None
        status = request.form.get("status", "issued")
        if status not in ("draft", "issued"):
            status = "issued"

        inv = FinanceInvoice(
            number=number,
            issue_date=issue_dt,
            due_date=due_dt,
            title=title,
            client_id=client_id,
            project_id=request.form.get("project_id", type=int) or None,
            deal_id=request.form.get("deal_id", type=int) or None,
            contract_id=request.form.get("contract_id", type=int) or None,
            payment_stage_id=stage_id,
            created_by_id=current_user.id,
            amount=amount,
            vat_rate=_safe_float(request.form.get("vat_rate"), 0.0),
            status=status,
            notes=request.form.get("notes", "").strip(),
            sync_status="pending" if status != "draft" else "local",
        )
        db.session.add(inv)
        if stage_id:
            st = db.session.get(PaymentStage, stage_id)
            if st and st.status == "planned":
                st.status = "invoiced"

        db.session.flush()
        emit_live_event(
            "invoice_created",
            "finance",
            inv.id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} выставил(а) счёт {inv.number} на {inv.amount:,.0f} ₽",
            {"invoice_id": inv.id, "number": inv.number},
        )
        db.session.commit()
        flash(f"Счёт {inv.number} создан и поставлен в очередь выгрузки 1С.", "success")
        return redirect(safe_redirect_target("finance_invoices"))

    @app.route("/finance/invoices/<int:invoice_id>/pay", methods=["POST"])
    @login_required
    @manager_required
    def invoice_register_payment(invoice_id):
        inv = db.get_or_404(FinanceInvoice, invoice_id)
        pay_amt = _safe_float(request.form.get("amount"), inv.remaining_amount)
        if pay_amt <= 0:
            flash("Сумма оплаты должна быть больше нуля.", "danger")
            return redirect(safe_redirect_target("finance_invoices"))

        tx_num = request.form.get("tx_number", "").strip() or _next_doc_number(
            FinanceTransaction, "ПП", "tx_number"
        )
        tx_date = _parse_date(request.form.get("tx_date"))
        tx = FinanceTransaction(
            tx_number=tx_num,
            tx_type="income",
            tx_date=tx_date,
            amount=pay_amt,
            category="Оплата по договору",
            counterparty_name=inv.client.name if inv.client else "",
            counterparty_inn=inv.client.inn if inv.client else "",
            client_id=inv.client_id,
            project_id=inv.project_id,
            invoice_id=inv.id,
            contract_id=inv.contract_id,
            created_by_id=current_user.id,
            payment_method=request.form.get("payment_method", "bank"),
            purpose=f"Оплата по счёту {inv.number} ({inv.title})",
            status="confirmed",
            sync_status="pending",
        )
        db.session.add(tx)
        db.session.flush()
        inv.recalculate_payment_status()
        _mark_pending(inv)

        emit_live_event(
            "invoice_paid",
            "finance",
            inv.id,
            current_user.id,
            current_user.full_name,
            f"Зафиксирована оплата {pay_amt:,.0f} ₽ по счёту {inv.number}",
            {"invoice_id": inv.id, "status": inv.status},
        )
        db.session.commit()
        flash(f"Оплата {pay_amt:,.0f} ₽ по счёту {inv.number} проведена.", "success")
        return redirect(safe_redirect_target("finance_invoices"))

    @app.route("/finance/invoices/<int:invoice_id>/status", methods=["POST"])
    @login_required
    @manager_required
    def invoice_update_status(invoice_id):
        inv = db.get_or_404(FinanceInvoice, invoice_id)
        new_status = request.form.get("status", "").strip()
        if new_status in ("draft", "issued", "cancelled"):
            inv.status = new_status
            _mark_pending(inv)
            db.session.commit()
            flash(f"Статус счёта {inv.number} обновлён.", "info")
        return redirect(safe_redirect_target("finance_invoices"))

    @app.route("/finance/invoices/<int:invoice_id>/delete", methods=["POST"])
    @login_required
    @manager_required
    def invoice_delete(invoice_id):
        inv = db.get_or_404(FinanceInvoice, invoice_id)
        num = inv.number
        db.session.delete(inv)
        db.session.commit()
        flash(f"Счёт {num} удалён.", "info")
        return redirect(safe_redirect_target("finance_invoices"))

    @app.route("/finance/acts/create", methods=["POST"])
    @login_required
    @manager_required
    def act_create():
        client_id = request.form.get("client_id", type=int)
        title = request.form.get("title", "").strip()
        amount = _safe_float(request.form.get("amount"), 0.0)
        if not client_id or not title or amount <= 0 or not db.session.get(Client, client_id):
            flash("Заполните заказчика, наименование работ и сумму акта.", "danger")
            return redirect(safe_redirect_target("finance_invoices", tab="acts"))

        number = request.form.get("number", "").strip() or _next_doc_number(FinanceAct, "АКТ")
        if FinanceAct.query.filter_by(number=number).first():
            number = _next_doc_number(FinanceAct, "АКТ")

        status = request.form.get("status", "sent")
        if status not in ("draft", "sent", "signed", "rejected"):
            status = "sent"

        act = FinanceAct(
            number=number,
            act_date=_parse_date(request.form.get("act_date")),
            title=title,
            client_id=client_id,
            project_id=request.form.get("project_id", type=int) or None,
            contract_id=request.form.get("contract_id", type=int) or None,
            invoice_id=request.form.get("invoice_id", type=int) or None,
            amount=amount,
            vat_rate=_safe_float(request.form.get("vat_rate"), 0.0),
            status=status,
            notes=request.form.get("notes", "").strip(),
            sync_status="pending" if status != "draft" else "local",
        )
        db.session.add(act)
        db.session.flush()
        emit_live_event(
            "act_created",
            "finance",
            act.id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} оформил(а) акт {act.number} на {act.amount:,.0f} ₽",
            {"act_id": act.id},
        )
        db.session.commit()
        flash(f"Акт {act.number} создан.", "success")
        return redirect(safe_redirect_target("finance_invoices", tab="acts"))

    @app.route("/finance/acts/<int:act_id>/status", methods=["POST"])
    @login_required
    @manager_required
    def act_update_status(act_id):
        act = db.get_or_404(FinanceAct, act_id)
        new_status = request.form.get("status", "").strip()
        if new_status in ("draft", "sent", "signed", "rejected"):
            act.status = new_status
            _mark_pending(act)
            db.session.commit()
            flash(f"Статус акта {act.number} обновлён.", "success")
        return redirect(safe_redirect_target("finance_invoices", tab="acts"))

    @app.route("/finance/acts/<int:act_id>/delete", methods=["POST"])
    @login_required
    @manager_required
    def act_delete(act_id):
        act = db.get_or_404(FinanceAct, act_id)
        num = act.number
        db.session.delete(act)
        db.session.commit()
        flash(f"Акт {num} удалён.", "info")
        return redirect(safe_redirect_target("finance_invoices", tab="acts"))

    # -------------------- ДВИЖЕНИЕ ДЕНЕЖНЫХ СРЕДСТВ И ЭТАПЫ --------------------

    @app.route("/finance/transactions")
    @login_required
    @manager_required
    def finance_transactions():
        tab = request.args.get("tab", "transactions").strip()
        tx_type = request.args.get("tx_type", "").strip()
        project_id = request.args.get("project_id", type=int)
        client_id = request.args.get("client_id", type=int)
        q = request.args.get("q", "").strip()

        tx_q = FinanceTransaction.query
        if tx_type in ("income", "expense"):
            tx_q = tx_q.filter_by(tx_type=tx_type)
        if project_id:
            tx_q = tx_q.filter_by(project_id=project_id)
        if client_id:
            tx_q = tx_q.filter_by(client_id=client_id)
        if q:
            like_q = f"%{q}%"
            tx_q = tx_q.filter(
                (FinanceTransaction.purpose.ilike(like_q))
                | (FinanceTransaction.counterparty_name.ilike(like_q))
                | (FinanceTransaction.tx_number.ilike(like_q))
                | (FinanceTransaction.category.ilike(like_q))
            )

        transactions = tx_q.order_by(
            FinanceTransaction.tx_date.desc(), FinanceTransaction.id.desc()
        ).all()
        total_in = sum(t.amount for t in transactions if t.tx_type == "income" and t.status == "confirmed")
        total_out = sum(t.amount for t in transactions if t.tx_type == "expense" and t.status == "confirmed")

        stages = PaymentStage.query.order_by(PaymentStage.planned_date.asc()).all()
        projects = Project.query.order_by(Project.code.asc()).all()
        clients = Client.query.order_by(Client.name.asc()).all()
        contracts = Contract.query.order_by(Contract.contract_date.desc()).all()
        open_invoices = FinanceInvoice.query.filter(
            FinanceInvoice.status.in_(["issued", "partial", "overdue"])
        ).all()

        return render_template(
            "finance/transactions.html",
            tab=tab,
            tx_type=tx_type,
            project_filter=project_id,
            client_filter=client_id,
            q=q,
            transactions=transactions,
            total_in=total_in,
            total_out=total_out,
            stages=stages,
            projects=projects,
            clients=clients,
            contracts=contracts,
            open_invoices=open_invoices,
            today=date.today(),
        )

    @app.route("/finance/transactions/create", methods=["POST"])
    @login_required
    @manager_required
    def transaction_create():
        tx_type = request.form.get("tx_type", "expense")
        if tx_type not in ("income", "expense"):
            tx_type = "expense"
        amount = _safe_float(request.form.get("amount"), 0.0)
        if amount <= 0:
            flash("Укажите корректную сумму операции.", "danger")
            return redirect(safe_redirect_target("finance_transactions"))

        client_id = request.form.get("client_id", type=int) or None
        invoice_id = request.form.get("invoice_id", type=int) or None
        project_id = request.form.get("project_id", type=int) or None
        contract_id = request.form.get("contract_id", type=int) or None

        client_obj = db.session.get(Client, client_id) if client_id else None
        inv_obj = db.session.get(FinanceInvoice, invoice_id) if invoice_id else None
        if inv_obj:
            if not client_obj:
                client_id = inv_obj.client_id
                client_obj = inv_obj.client
            if not project_id:
                project_id = inv_obj.project_id
            if not contract_id:
                contract_id = inv_obj.contract_id

        cp_name = request.form.get("counterparty_name", "").strip()
        if not cp_name and client_obj:
            cp_name = client_obj.name
        cp_inn = request.form.get("counterparty_inn", "").strip()
        if not cp_inn and client_obj:
            cp_inn = client_obj.inn or ""

        tx = FinanceTransaction(
            tx_number=request.form.get("tx_number", "").strip()
            or _next_doc_number(FinanceTransaction, "ПП" if tx_type == "income" else "РС", "tx_number"),
            tx_type=tx_type,
            tx_date=_parse_date(request.form.get("tx_date")),
            amount=amount,
            category=request.form.get("category", "Оплата по договору" if tx_type == "income" else "Субподряд (инженерия/визуализация)").strip(),
            counterparty_name=cp_name,
            counterparty_inn=cp_inn,
            client_id=client_id,
            project_id=project_id,
            invoice_id=invoice_id,
            contract_id=contract_id,
            created_by_id=current_user.id,
            payment_method=request.form.get("payment_method", "bank"),
            purpose=request.form.get("purpose", "").strip(),
            status="confirmed",
            sync_status="pending",
        )
        db.session.add(tx)
        db.session.flush()
        if inv_obj:
            inv_obj.recalculate_payment_status()
            _mark_pending(inv_obj)

        ev_type = "payment_received" if tx_type == "income" else "expense_created"
        ev_word = "поступление" if tx_type == "income" else "расход"
        emit_live_event(
            ev_type,
            "finance",
            tx.id,
            current_user.id,
            current_user.full_name,
            f"{current_user.full_name} добавил(а) {ev_word}: {amount:,.0f} ₽ ({tx.category})",
            {"tx_id": tx.id, "tx_type": tx_type},
        )
        db.session.commit()
        flash("Финансовая операция сохранена.", "success")
        return redirect(safe_redirect_target("finance_transactions"))

    @app.route("/finance/transactions/<int:tx_id>/delete", methods=["POST"])
    @login_required
    @manager_required
    def transaction_delete(tx_id):
        tx = db.get_or_404(FinanceTransaction, tx_id)
        inv = tx.invoice
        db.session.delete(tx)
        db.session.flush()
        if inv:
            inv.recalculate_payment_status()
        db.session.commit()
        flash("Финансовая операция удалена.", "info")
        return redirect(safe_redirect_target("finance_transactions"))

    # -------------------- ЦЕНТР СИНХРОНИЗАЦИИ С 1С --------------------

    @app.route("/finance/sync-1c")
    @login_required
    @manager_required
    def finance_sync_1c():
        cfg = get_or_create_1c_config()
        logs = (
            Integration1CLog.query.order_by(Integration1CLog.created_at.desc(), Integration1CLog.id.desc())
            .limit(25)
            .all()
        )
        mock_count = Mock1CObject.query.count()

        sync_stats = {
            "clients_total": Client.query.count(),
            "clients_synced": Client.query.filter_by(sync_status="synced").count(),
            "contracts_total": Contract.query.count(),
            "contracts_synced": Contract.query.filter_by(sync_status="synced").count(),
            "invoices_total": FinanceInvoice.query.count(),
            "invoices_synced": FinanceInvoice.query.filter_by(sync_status="synced").count(),
            "tx_total": FinanceTransaction.query.count(),
            "tx_synced": FinanceTransaction.query.filter_by(sync_status="synced").count(),
            "acts_total": FinanceAct.query.count(),
            "acts_synced": FinanceAct.query.filter_by(sync_status="synced").count(),
        }
        return render_template(
            "finance/sync_1c.html",
            cfg=cfg,
            logs=logs,
            mock_count=mock_count,
            sync_stats=sync_stats,
            presets_json=_json.dumps(DEFAULT_ONEC_MAPPINGS, ensure_ascii=False),
            crm_base_url=request.host_url.rstrip("/"),
        )

    @app.route("/finance/sync-1c/config", methods=["POST"])
    @login_required
    @manager_required
    def sync_1c_save_config():
        cfg = get_or_create_1c_config()
        cfg.name = request.form.get("name", cfg.name).strip() or cfg.name
        adapter_type = request.form.get("adapter_type", cfg.adapter_type)
        if adapter_type in ("mock_1c", "odata_buh30", "odata_unf", "http_service"):
            cfg.adapter_type = adapter_type

        sync_dir = request.form.get("sync_direction", cfg.sync_direction)
        if sync_dir in ("bidirectional", "crm_to_1c", "1c_to_crm"):
            cfg.sync_direction = sync_dir

        cfg.is_enabled = request.form.get("is_enabled") == "on"
        cfg.base_url = request.form.get("base_url", cfg.base_url).strip()
        cfg.username = request.form.get("username", cfg.username).strip()
        new_pwd = request.form.get("password_enc", "")
        if new_pwd:
            cfg.password_enc = new_pwd

        if request.form.get("regenerate_token") == "1":
            cfg.api_token = secrets.token_urlsafe(24)

        cfg.organization_name = request.form.get("organization_name", cfg.organization_name).strip()
        cfg.organization_inn = request.form.get("organization_inn", cfg.organization_inn).strip()
        cfg.organization_kpp = request.form.get("organization_kpp", cfg.organization_kpp).strip()
        cfg.organization_bik = request.form.get("organization_bik", cfg.organization_bik).strip()
        cfg.organization_bank = request.form.get("organization_bank", cfg.organization_bank).strip()
        cfg.organization_account = request.form.get("organization_account", cfg.organization_account).strip()
        cfg.organization_corr_account = request.form.get("organization_corr_account", cfg.organization_corr_account).strip()
        cfg.default_vat_rate = _safe_float(request.form.get("default_vat_rate"), cfg.default_vat_rate)
        cfg.auto_sync_minutes = max(1, request.form.get("auto_sync_minutes", type=int) or 15)

        raw_map = request.form.get("entity_mapping_json", "").strip()
        if raw_map:
            try:
                parsed = _json.loads(raw_map)
                if isinstance(parsed, dict):
                    cfg.entity_mapping_json = _json.dumps(parsed, ensure_ascii=False, indent=2)
            except ValueError:
                flash("JSON-маппинг метаданных 1С содержит синтаксическую ошибку и не был изменён.", "warning")

        db.session.commit()
        flash("Настройки интеграции и маппинга 1С сохранены.", "success")
        return redirect(url_for("finance_sync_1c"))

    @app.route("/finance/sync-1c/test", methods=["POST"])
    @login_required
    @manager_required
    def sync_1c_test_connection():
        cfg = get_or_create_1c_config()
        try:
            res = get_adapter(cfg).test_connection()
            flash(res.get("message", "Соединение с 1С установлено."), "success")
        except OneCAdapterError as exc:
            flash(f"Ошибка проверки подключения 1С: {exc}", "danger")
        return redirect(url_for("finance_sync_1c"))

    @app.route("/finance/sync-1c/run", methods=["POST"])
    @login_required
    @manager_required
    def sync_1c_run():
        cfg = get_or_create_1c_config()
        direction = request.form.get("direction") or None
        res = OneCSyncEngine(cfg).run_full_sync(direction=direction, actor=current_user)
        category = "success" if res["status"] == "success" else ("warning" if res["status"] == "partial" else "danger")
        flash(res["summary"], category)
        return redirect(safe_redirect_target("finance_sync_1c"))

    @app.route("/finance/sync-1c/simulate", methods=["POST"])
    @login_required
    @manager_required
    def sync_1c_simulate():
        cfg = get_or_create_1c_config()
        if cfg.adapter_type != "mock_1c":
            flash("Симуляция доступна только в режиме эмулятора 1С (mock_1c).", "warning")
            return redirect(url_for("finance_sync_1c"))

        sim_res = Mock1CAdapter(cfg).simulate_accounting_updates()
        flash(
            f"На стороне виртуальной 1С создано: поступлений — {sim_res['created_payments']}, "
            f"контрагентов — {sim_res['created_clients']}. Нажмите «Запустить двустороннюю синхронизацию», чтобы забрать их в CRM.",
            "info",
        )
        return redirect(url_for("finance_sync_1c"))

    @app.route("/finance/sync-1c/import-clientbank", methods=["POST"])
    @login_required
    @manager_required
    def sync_1c_import_clientbank():
        file_obj = request.files.get("bank_file")
        if not file_obj or not file_obj.filename:
            flash("Выберите текстовый файл выписки 1CClientBankExchange (.txt).", "danger")
            return redirect(url_for("finance_sync_1c"))

        raw_bytes = file_obj.read()
        res = import_1c_clientbank_file(raw_bytes, actor=current_user)
        flash(res["summary"], "success" if res["ok"] else "warning")
        return redirect(url_for("finance_sync_1c"))

    @app.route("/finance/sync-1c/export-clientbank.txt")
    @login_required
    @manager_required
    def finance_export_clientbank():
        cfg = get_or_create_1c_config()
        txs = FinanceTransaction.query.filter_by(status="confirmed").order_by(FinanceTransaction.tx_date.asc()).all()
        txt = export_1c_clientbank_file(cfg, txs)
        return Response(
            txt.encode("utf-8"),
            mimetype="text/plain; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="1c_to_kl.txt"'},
        )

    @app.route("/finance/sync-1c/export.json")
    @login_required
    @manager_required
    def finance_export_1c_json():
        cfg = get_or_create_1c_config()
        only_pending = request.args.get("only_pending") == "1"
        bundle = OneCSyncEngine(cfg).export_changes_for_1c(only_pending=only_pending)
        return Response(
            _json.dumps(bundle, ensure_ascii=False, indent=2).encode("utf-8"),
            mimetype="application/json; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="arch_crm_1c_export.json"'},
        )

    @app.route("/finance/sync-1c/agent.py")
    @login_required
    @manager_required
    def finance_download_agent():
        cfg = get_or_create_1c_config()
        script = generate_sync_agent_script(request.host_url.rstrip("/"), cfg)
        return Response(
            script.encode("utf-8"),
            mimetype="text/x-python; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="sync_1c_agent.py"'},
        )

    # -------------------- ВНЕШНЕЕ API ДЛЯ 1С И ЛОКАЛЬНОГО АГЕНТА --------------------

    @app.route("/api/1c/health")
    @api_1c_auth_required
    def api_1c_health():
        cfg = get_or_create_1c_config()
        return jsonify(
            {
                "ok": True,
                "service": "ARCH_CRM 1C Integration API",
                "adapter_type": cfg.adapter_type,
                "sync_direction": cfg.sync_direction,
                "last_sync_status": cfg.last_sync_status,
            }
        )

    @app.route("/api/1c/export")
    @api_1c_auth_required
    def api_1c_export():
        cfg = get_or_create_1c_config()
        only_pending = request.args.get("only_pending") == "1"
        return jsonify(OneCSyncEngine(cfg).export_changes_for_1c(only_pending=only_pending))

    @app.route("/api/1c/inbound", methods=["POST"])
    @app.route("/api/1c/webhook", methods=["POST"])
    @api_1c_auth_required
    def api_1c_inbound():
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict) or not payload:
            return jsonify({"ok": False, "error": "Ожидается непустой JSON-пакет данных 1С."}), 400
        cfg = get_or_create_1c_config()
        actor = current_user if current_user.is_authenticated else None
        res = OneCSyncEngine(cfg).process_inbound_payload(payload, actor=actor)
        return jsonify(res), (200 if res["ok"] else 400)
