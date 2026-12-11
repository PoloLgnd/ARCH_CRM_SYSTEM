from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from integrations.onec_adapters import (
    DEFAULT_ONEC_MAPPINGS,
    Mock1CAdapter,
    OneCAdapterError,
    get_adapter,
)
from models import (
    Client,
    Contract,
    FinanceAct,
    FinanceInvoice,
    FinanceTransaction,
    Integration1CConfig,
    Integration1CLog,
    User,
    db,
    emit_live_event,
)


def get_or_create_1c_config() -> Integration1CConfig:
    """Возвращает активную конфигурацию 1С или создаёт стартовую для 1С:Бухгалтерия 3.0."""
    cfg = Integration1CConfig.query.order_by(Integration1CConfig.id.asc()).first()
    if cfg is None:
        cfg = Integration1CConfig(
            name="1С:Бухгалтерия 3.0 (Основная база)",
            adapter_type="mock_1c",
            is_enabled=True,
            sync_direction="bidirectional",
            base_url="https://1c.your-company.ru/buh/odata/standard.odata",
            username="odata_sync",
            entity_mapping_json=json.dumps(
                DEFAULT_ONEC_MAPPINGS["mock_1c"], ensure_ascii=False, indent=2
            ),
        )
        db.session.add(cfg)
        db.session.commit()
    return cfg


def _parse_1c_date(raw: Any, fallback: Optional[date] = None) -> date:
    if isinstance(raw, date) and not isinstance(raw, datetime):
        return raw
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, str):
        val = raw.strip()
        if not val:
            return fallback or date.today()
        for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
            try:
                return datetime.strptime(val[:10], fmt).date()
            except ValueError:
                pass
        try:
            return datetime.fromisoformat(val.replace("Z", "")).date()
        except ValueError:
            pass
    return fallback or date.today()


def _safe_float(raw: Any, default: float = 0.0) -> float:
    try:
        if raw is None or raw == "":
            return default
        return float(str(raw).replace(",", ".").replace(" ", ""))
    except (ValueError, TypeError):
        return default


def _normalize_inn(raw: Any) -> str:
    return re.sub(r"\D", "", str(raw or ""))


def _find_client_by_1c(
    guid: Optional[str], inn: Optional[str], name: Optional[str]
) -> Optional[Client]:
    if guid:
        found = Client.query.filter_by(external_1c_guid=guid).first()
        if found:
            return found
    clean_inn = _normalize_inn(inn)
    if clean_inn:
        found = Client.query.filter_by(inn=clean_inn).first()
        if found:
            return found
    if name:
        found = Client.query.filter(Client.name.ilike(name.strip())).first()
        if found:
            return found
    return None


def _find_invoice_for_payment(
    inv_guid: Optional[str], inv_number: Optional[str], purpose: str
) -> Optional[FinanceInvoice]:
    if inv_guid:
        inv = FinanceInvoice.query.filter_by(external_1c_guid=inv_guid).first()
        if inv:
            return inv
    if inv_number:
        num = inv_number.strip()
        inv = FinanceInvoice.query.filter(
            (FinanceInvoice.number == num) | (FinanceInvoice.external_1c_number == num)
        ).first()
        if inv:
            return inv
    if purpose:
        for inv in FinanceInvoice.query.filter(FinanceInvoice.status != "cancelled").all():
            if inv.number and inv.number.lower() in purpose.lower():
                return inv
            if inv.external_1c_number and inv.external_1c_number.lower() in purpose.lower():
                return inv
    return None


def _unique_number(model_cls, col_name: str, base_number: str) -> str:
    candidate = (base_number or "").strip() or f"DOC-{datetime.utcnow().strftime('%Y%m%d%H%M%S')}"
    if not model_cls.query.filter(getattr(model_cls, col_name) == candidate).first():
        return candidate
    idx = 2
    while model_cls.query.filter(getattr(model_cls, col_name) == f"{candidate}-{idx}").first():
        idx += 1
    return f"{candidate}-{idx}"


class OneCSyncEngine:
    """
    Двусторонний оркестратор синхронизации ARCH_CRM <-> 1С.
    Работает поверх абстрактного Base1CAdapter, благодаря чему переключение между
    эмулятором, 1С OData и HTTP-сервисом 1С не требует изменения логики CRM.
    """

    def __init__(self, config: Optional[Integration1CConfig] = None) -> None:
        self.config = config or get_or_create_1c_config()
        self.adapter = get_adapter(self.config)

    # -------------------- SERIALIZATION: CRM -> 1C --------------------

    @staticmethod
    def client_to_1c_payload(client: Client) -> Dict[str, Any]:
        kind_1c = "Физическое лицо" if client.client_type == "individual" else "Юридическое лицо"
        return {
            "Code": client.external_1c_code or f"CRM-{client.id:04d}",
            "Description": client.name[:150],
            "НаименованиеПолное": client.name,
            "ЮрЛицоФизЛицо": kind_1c,
            "ИНН": client.inn or "",
            "КПП": client.kpp or "",
            "ОГРН": client.ogrn or "",
            "ЮридическийАдрес": client.legal_address or client.city_address or "",
            "ФактическийАдрес": client.city_address or "",
            "Телефон": client.phone or "",
            "Email": client.email or "",
            "КонтактноеЛицо": client.contact_person or "",
            "Банк": client.bank_name or "",
            "БИК": client.bik or "",
            "РасчетныйСчет": client.bank_account or "",
            "КоррСчет": client.corr_account or "",
            "СистемаНалогообложения": client.tax_mode or "",
            "CRM_ID": client.id,
        }

    @staticmethod
    def contract_to_1c_payload(contract: Contract) -> Dict[str, Any]:
        return {
            "Code": contract.external_1c_code or contract.number,
            "Number": contract.number,
            "Description": contract.title[:150],
            "Дата": contract.contract_date.strftime("%Y-%m-%dT00:00:00"),
            "СрокДействия": contract.valid_until.strftime("%Y-%m-%dT00:00:00")
            if contract.valid_until
            else None,
            "Контрагент_Key": contract.client.external_1c_guid if contract.client else None,
            "КонтрагентИНН": contract.client.inn if contract.client else "",
            "Сумма": float(contract.total_amount or 0.0),
            "СтавкаНДС": float(contract.vat_rate or 0.0),
            "Статус": contract.status,
            "Комментарий": contract.notes or "",
            "CRM_ID": contract.id,
        }

    @staticmethod
    def invoice_to_1c_payload(inv: FinanceInvoice) -> Dict[str, Any]:
        return {
            "Number": inv.external_1c_number or inv.number,
            "Date": inv.issue_date.strftime("%Y-%m-%dT12:00:00"),
            "ДатаОплаты": inv.due_date.strftime("%Y-%m-%dT00:00:00"),
            "Контрагент_Key": inv.client.external_1c_guid if inv.client else None,
            "КонтрагентИНН": inv.client.inn if inv.client else "",
            "КонтрагентНаименование": inv.client.name if inv.client else "",
            "ДоговорКонтрагента_Key": inv.contract.external_1c_guid if inv.contract else None,
            "ДоговорНомер": inv.contract.number if inv.contract else "",
            "СуммаДокумента": float(inv.amount or 0.0),
            "СтавкаНДС": float(inv.vat_rate or 0.0),
            "Оплачено": float(inv.paid_amount or 0.0),
            "СтатусОплаты": inv.effective_status,
            "Комментарий": inv.title,
            "Проведен": inv.status not in ("draft", "cancelled"),
            "CRM_ID": inv.id,
        }

    @staticmethod
    def tx_to_1c_payload(tx: FinanceTransaction) -> Dict[str, Any]:
        return {
            "Number": tx.tx_number or f"CRM-TX-{tx.id:05d}",
            "Date": tx.tx_date.strftime("%Y-%m-%dT12:00:00"),
            "СуммаДокумента": float(tx.amount or 0.0),
            "Контрагент_Key": tx.client.external_1c_guid if tx.client else None,
            "КонтрагентИНН": tx.counterparty_inn or (tx.client.inn if tx.client else ""),
            "КонтрагентНаименование": tx.counterparty_name or (tx.client.name if tx.client else ""),
            "ДоговорКонтрагента_Key": tx.contract.external_1c_guid if tx.contract else None,
            "СчетНаОплату_Key": tx.invoice.external_1c_guid if tx.invoice else None,
            "СчетНаОплатуНомер": tx.invoice.number if tx.invoice else "",
            "НазначениеПлатежа": tx.purpose or tx.category,
            "Категория": tx.category,
            "Проведен": tx.status == "confirmed",
            "CRM_ID": tx.id,
        }

    @staticmethod
    def act_to_1c_payload(act: FinanceAct) -> Dict[str, Any]:
        return {
            "Number": act.number,
            "Date": act.act_date.strftime("%Y-%m-%dT12:00:00"),
            "Контрагент_Key": act.client.external_1c_guid if act.client else None,
            "КонтрагентИНН": act.client.inn if act.client else "",
            "ДоговорКонтрагента_Key": act.contract.external_1c_guid if act.contract else None,
            "СуммаДокумента": float(act.amount or 0.0),
            "СтавкаНДС": float(act.vat_rate or 0.0),
            "Комментарий": act.title,
            "Статус": act.status,
            "Проведен": act.status in ("sent", "signed"),
            "CRM_ID": act.id,
        }

    # -------------------- PUSH: CRM -> 1C --------------------

    def _push_collection(
        self,
        items: List[Any],
        logical_key: str,
        serializer,
        stats: Dict[str, int],
        errors: List[str],
    ) -> None:
        now = datetime.utcnow()
        for item in items:
            try:
                had_guid = bool(item.external_1c_guid)
                res = self.adapter.upsert_entity(
                    logical_key, item.external_1c_guid, serializer(item)
                )
                ref_key = res.get("Ref_Key") or res.get("guid") or item.external_1c_guid
                if ref_key:
                    item.external_1c_guid = str(ref_key)
                if hasattr(item, "external_1c_code") and res.get("Code"):
                    item.external_1c_code = str(res["Code"])
                if hasattr(item, "external_1c_number") and res.get("Number"):
                    item.external_1c_number = str(res["Number"])
                item.sync_status = "synced"
                item.last_synced_at = now
                if had_guid:
                    stats["updated"] += 1
                else:
                    stats["created"] += 1
            except Exception as exc:
                item.sync_status = "error"
                stats["errors"] += 1
                errors.append(f"{logical_key}#{item.id}: {exc}")

    def push_to_1c(self) -> Tuple[Dict[str, int], List[str]]:
        stats = {"created": 0, "updated": 0, "errors": 0}
        errors: List[str] = []

        clients = Client.query.filter(Client.sync_status.in_(["local", "pending", "error"])).all()
        self._push_collection(clients, "clients", self.client_to_1c_payload, stats, errors)

        contracts = Contract.query.filter(
            Contract.sync_status.in_(["local", "pending", "error"])
        ).all()
        self._push_collection(contracts, "contracts", self.contract_to_1c_payload, stats, errors)

        invoices = FinanceInvoice.query.filter(
            FinanceInvoice.sync_status.in_(["local", "pending", "error"]),
            FinanceInvoice.status != "draft",
        ).all()
        self._push_collection(invoices, "invoices", self.invoice_to_1c_payload, stats, errors)

        income_txs = FinanceTransaction.query.filter(
            FinanceTransaction.tx_type == "income",
            FinanceTransaction.status == "confirmed",
            FinanceTransaction.sync_status.in_(["local", "pending", "error"]),
        ).all()
        self._push_collection(income_txs, "income_payments", self.tx_to_1c_payload, stats, errors)

        expense_txs = FinanceTransaction.query.filter(
            FinanceTransaction.tx_type == "expense",
            FinanceTransaction.status == "confirmed",
            FinanceTransaction.sync_status.in_(["local", "pending", "error"]),
        ).all()
        self._push_collection(expense_txs, "expense_payments", self.tx_to_1c_payload, stats, errors)

        acts = FinanceAct.query.filter(
            FinanceAct.sync_status.in_(["local", "pending", "error"]),
            FinanceAct.status != "draft",
        ).all()
        self._push_collection(acts, "acts", self.act_to_1c_payload, stats, errors)

        return stats, errors

    # -------------------- PULL / INBOUND: 1C -> CRM --------------------

    def _upsert_client_from_1c(self, item: Dict[str, Any]) -> Tuple[str, Client]:
        now = datetime.utcnow()
        guid = str(item.get("Ref_Key") or item.get("guid") or "").strip() or None
        inn = _normalize_inn(item.get("ИНН") or item.get("inn"))
        name = str(
            item.get("Description")
            or item.get("НаименованиеПолное")
            or item.get("name")
            or ""
        ).strip()
        if not name:
            name = f"Контрагент {inn or guid or '1С'}"

        client = _find_client_by_1c(guid, inn, name)
        action = "updated"
        if client is None:
            action = "created"
            kind_raw = str(item.get("ЮрЛицоФизЛицо") or "").lower()
            ctype = "individual" if "физ" in kind_raw else "company"
            client = Client(
                name=name,
                client_type=ctype,
                inn=inn,
                source="1С:Бухгалтерия",
                status="active",
            )
            db.session.add(client)

        if name and (action == "created" or not client.name):
            client.name = name
        if inn:
            client.inn = inn
        for src_key, attr in (
            ("КПП", "kpp"),
            ("kpp", "kpp"),
            ("ОГРН", "ogrn"),
            ("ogrn", "ogrn"),
            ("ЮридическийАдрес", "legal_address"),
            ("legal_address", "legal_address"),
            ("ФактическийАдрес", "city_address"),
            ("Телефон", "phone"),
            ("phone", "phone"),
            ("Email", "email"),
            ("email", "email"),
            ("КонтактноеЛицо", "contact_person"),
            ("contact_person", "contact_person"),
            ("Банк", "bank_name"),
            ("bank_name", "bank_name"),
            ("БИК", "bik"),
            ("bik", "bik"),
            ("РасчетныйСчет", "bank_account"),
            ("bank_account", "bank_account"),
            ("КоррСчет", "corr_account"),
            ("corr_account", "corr_account"),
            ("СистемаНалогообложения", "tax_mode"),
            ("tax_mode", "tax_mode"),
        ):
            val = item.get(src_key)
            if val:
                setattr(client, attr, str(val).strip())

        if guid:
            client.external_1c_guid = guid
        if item.get("Code"):
            client.external_1c_code = str(item["Code"]).strip()
        client.sync_status = "synced"
        client.last_synced_at = now
        db.session.flush()
        return action, client

    def _upsert_contract_from_1c(self, item: Dict[str, Any]) -> Tuple[str, Optional[Contract]]:
        now = datetime.utcnow()
        guid = str(item.get("Ref_Key") or item.get("guid") or "").strip() or None
        number = str(item.get("Number") or item.get("Code") or item.get("number") or "").strip()
        title = str(item.get("Description") or item.get("title") or number or "Договор из 1С").strip()

        client = _find_client_by_1c(
            item.get("Контрагент_Key") or item.get("client_guid"),
            item.get("КонтрагентИНН") or item.get("client_inn"),
            item.get("КонтрагентНаименование") or item.get("client_name"),
        )
        if client is None:
            return "skipped", None

        contract = None
        if guid:
            contract = Contract.query.filter_by(external_1c_guid=guid).first()
        if contract is None and number:
            contract = Contract.query.filter_by(number=number).first()

        action = "updated"
        if contract is None:
            action = "created"
            contract = Contract(
                number=_unique_number(Contract, "number", number or "ДОГ-1С"),
                title=title,
                client_id=client.id,
            )
            db.session.add(contract)

        contract.title = title or contract.title
        contract.contract_date = _parse_1c_date(item.get("Дата") or item.get("date"), contract.contract_date)
        if item.get("СрокДействия"):
            contract.valid_until = _parse_1c_date(item.get("СрокДействия"))
        amt = _safe_float(item.get("Сумма") or item.get("total_amount"), -1.0)
        if amt >= 0:
            contract.total_amount = amt
        if item.get("СтавкаНДС") is not None:
            contract.vat_rate = _safe_float(item.get("СтавкаНДС"), 0.0)
        if item.get("Статус") in ("draft", "active", "completed", "terminated"):
            contract.status = item["Статус"]
        if guid:
            contract.external_1c_guid = guid
        if item.get("Code"):
            contract.external_1c_code = str(item["Code"]).strip()
        contract.sync_status = "synced"
        contract.last_synced_at = now
        db.session.flush()
        return action, contract

    def _upsert_invoice_from_1c(self, item: Dict[str, Any]) -> Tuple[str, Optional[FinanceInvoice]]:
        now = datetime.utcnow()
        guid = str(item.get("Ref_Key") or item.get("guid") or "").strip() or None
        number = str(item.get("Number") or item.get("number") or "").strip()

        client = _find_client_by_1c(
            item.get("Контрагент_Key") or item.get("client_guid"),
            item.get("КонтрагентИНН") or item.get("client_inn"),
            item.get("КонтрагентНаименование") or item.get("client_name"),
        )
        if client is None:
            return "skipped", None

        inv = None
        if guid:
            inv = FinanceInvoice.query.filter_by(external_1c_guid=guid).first()
        if inv is None and number:
            inv = FinanceInvoice.query.filter(
                (FinanceInvoice.number == number) | (FinanceInvoice.external_1c_number == number)
            ).first()

        action = "updated"
        if inv is None:
            action = "created"
            issue_dt = _parse_1c_date(item.get("Date") or item.get("issue_date"))
            inv = FinanceInvoice(
                number=_unique_number(FinanceInvoice, "number", number or "СЧ-1С"),
                issue_date=issue_dt,
                due_date=_parse_1c_date(item.get("ДатаОплаты"), issue_dt + timedelta(days=10)),
                title=str(item.get("Комментарий") or item.get("title") or "Счёт из 1С")[:220],
                client_id=client.id,
            )
            db.session.add(inv)

        if item.get("СуммаДокумента") is not None:
            inv.amount = _safe_float(item.get("СуммаДокумента"), inv.amount or 0.0)
        if item.get("СтавкаНДС") is not None:
            inv.vat_rate = _safe_float(item.get("СтавкаНДС"), inv.vat_rate or 0.0)
        if item.get("Оплачено") is not None:
            inv.paid_amount = max(
                float(inv.paid_amount or 0.0), _safe_float(item.get("Оплачено"), 0.0)
            )
        if item.get("ДоговорКонтрагента_Key"):
            contract = Contract.query.filter_by(
                external_1c_guid=str(item["ДоговорКонтрагента_Key"])
            ).first()
            if contract:
                inv.contract_id = contract.id
                if contract.project_id and not inv.project_id:
                    inv.project_id = contract.project_id
        if guid:
            inv.external_1c_guid = guid
        if number:
            inv.external_1c_number = number
        inv.recalculate_payment_status()
        inv.sync_status = "synced"
        inv.last_synced_at = now
        db.session.flush()
        return action, inv

    def _upsert_payment_from_1c(
        self, item: Dict[str, Any], tx_type: str = "income"
    ) -> Tuple[str, FinanceTransaction]:
        now = datetime.utcnow()
        guid = str(item.get("Ref_Key") or item.get("guid") or "").strip() or None
        tx_number = str(item.get("Number") or item.get("number") or "").strip()
        tx_date = _parse_1c_date(item.get("Date") or item.get("date"))
        amount = _safe_float(item.get("СуммаДокумента") or item.get("amount"), 0.0)
        purpose = str(item.get("НазначениеПлатежа") or item.get("purpose") or "").strip()

        client = _find_client_by_1c(
            item.get("Контрагент_Key") or item.get("client_guid"),
            item.get("КонтрагентИНН") or item.get("client_inn"),
            item.get("КонтрагентНаименование") or item.get("counterparty_name"),
        )
        inv = None
        if tx_type == "income":
            inv = _find_invoice_for_payment(
                item.get("СчетНаОплату_Key") or item.get("invoice_guid"),
                item.get("СчетНаОплатуНомер") or item.get("invoice_number"),
                purpose,
            )

        tx = None
        if guid:
            tx = FinanceTransaction.query.filter_by(external_1c_guid=guid).first()
        if tx is None and tx_number:
            tx = FinanceTransaction.query.filter_by(
                tx_number=tx_number, tx_date=tx_date, amount=amount, tx_type=tx_type
            ).first()

        action = "updated"
        if tx is None:
            action = "created"
            default_cat = "Оплата по договору" if tx_type == "income" else "Прочий расход (1С)"
            tx = FinanceTransaction(
                tx_number=tx_number,
                tx_type=tx_type,
                tx_date=tx_date,
                amount=amount,
                category=str(item.get("Категория") or default_cat),
                purpose=purpose or "Проведено через 1С",
                payment_method="bank",
                status="confirmed" if item.get("Проведен", True) else "planned",
            )
            db.session.add(tx)

        tx.amount = amount or tx.amount
        tx.tx_date = tx_date
        if purpose:
            tx.purpose = purpose
        if client:
            tx.client_id = client.id
            tx.counterparty_name = client.name
            tx.counterparty_inn = client.inn or ""
        else:
            tx.counterparty_name = str(
                item.get("КонтрагентНаименование") or tx.counterparty_name or ""
            )
            tx.counterparty_inn = _normalize_inn(item.get("КонтрагентИНН")) or tx.counterparty_inn

        if inv:
            tx.invoice_id = inv.id
            if inv.project_id and not tx.project_id:
                tx.project_id = inv.project_id
            if inv.contract_id and not tx.contract_id:
                tx.contract_id = inv.contract_id
            if not tx.client_id:
                tx.client_id = inv.client_id

        if guid:
            tx.external_1c_guid = guid
        tx.external_1c_doc_type = (
            "ПоступлениеНаРасчетныйСчет" if tx_type == "income" else "СписаниеСРасчетногоСчета"
        )
        tx.sync_status = "synced"
        tx.last_synced_at = now
        db.session.flush()

        if inv:
            inv.recalculate_payment_status()
        return action, tx

    def _upsert_act_from_1c(self, item: Dict[str, Any]) -> Tuple[str, Optional[FinanceAct]]:
        now = datetime.utcnow()
        guid = str(item.get("Ref_Key") or item.get("guid") or "").strip() or None
        number = str(item.get("Number") or item.get("number") or "").strip()
        client = _find_client_by_1c(
            item.get("Контрагент_Key") or item.get("client_guid"),
            item.get("КонтрагентИНН") or item.get("client_inn"),
            item.get("КонтрагентНаименование"),
        )
        if client is None:
            return "skipped", None

        act = None
        if guid:
            act = FinanceAct.query.filter_by(external_1c_guid=guid).first()
        if act is None and number:
            act = FinanceAct.query.filter_by(number=number).first()

        action = "updated"
        if act is None:
            action = "created"
            act = FinanceAct(
                number=_unique_number(FinanceAct, "number", number or "АКТ-1С"),
                act_date=_parse_1c_date(item.get("Date") or item.get("act_date")),
                title=str(item.get("Комментарий") or item.get("title") or "Акт выполненных работ (1С)")[:220],
                client_id=client.id,
            )
            db.session.add(act)

        if item.get("СуммаДокумента") is not None:
            act.amount = _safe_float(item.get("СуммаДокумента"), act.amount or 0.0)
        if item.get("СтавкаНДС") is not None:
            act.vat_rate = _safe_float(item.get("СтавкаНДС"), act.vat_rate or 0.0)
        if item.get("Статус") in ("draft", "sent", "signed", "rejected"):
            act.status = item["Статус"]
        elif item.get("Проведен"):
            act.status = "signed"
        if guid:
            act.external_1c_guid = guid
        act.sync_status = "synced"
        act.last_synced_at = now
        db.session.flush()
        return action, act

    def pull_from_1c(self) -> Tuple[Dict[str, int], List[str]]:
        stats = {"created": 0, "updated": 0, "errors": 0}
        errors: List[str] = []

        steps = [
            ("clients", lambda it: self._upsert_client_from_1c(it)),
            ("contracts", lambda it: self._upsert_contract_from_1c(it)),
            ("invoices", lambda it: self._upsert_invoice_from_1c(it)),
            ("income_payments", lambda it: self._upsert_payment_from_1c(it, "income")),
            ("expense_payments", lambda it: self._upsert_payment_from_1c(it, "expense")),
            ("acts", lambda it: self._upsert_act_from_1c(it)),
        ]
        for logical_key, handler in steps:
            try:
                rows = self.adapter.fetch_entities(logical_key)
                for row in rows:
                    try:
                        act, _ = handler(row)
                        if act == "created":
                            stats["created"] += 1
                        elif act == "updated":
                            stats["updated"] += 1
                    except Exception as exc:
                        stats["errors"] += 1
                        errors.append(f"pull:{logical_key}: {exc}")
            except OneCAdapterError as exc:
                stats["errors"] += 1
                errors.append(f"fetch:{logical_key}: {exc}")

        return stats, errors

    def run_full_sync(
        self, direction: Optional[str] = None, actor: Optional[User] = None
    ) -> Dict[str, Any]:
        """Выполняет полный двусторонний (или односторонний) цикл синхронизации с 1С."""
        eff_dir = direction or self.config.sync_direction or "bidirectional"
        push_stats = {"created": 0, "updated": 0, "errors": 0}
        pull_stats = {"created": 0, "updated": 0, "errors": 0}
        all_errors: List[str] = []

        if eff_dir in ("bidirectional", "crm_to_1c"):
            push_stats, push_errs = self.push_to_1c()
            all_errors.extend(push_errs)

        if eff_dir in ("bidirectional", "1c_to_crm"):
            pull_stats, pull_errs = self.pull_from_1c()
            all_errors.extend(pull_errs)

        total_created = push_stats["created"] + pull_stats["created"]
        total_updated = push_stats["updated"] + pull_stats["updated"]
        total_errors = push_stats["errors"] + pull_stats["errors"]

        status = "success"
        if total_errors > 0 and (total_created > 0 or total_updated > 0):
            status = "partial"
        elif total_errors > 0:
            status = "error"

        summary = (
            f"Синхронизация 1С ({eff_dir}): создано {total_created}, "
            f"обновлено {total_updated}, ошибок {total_errors}"
        )
        now = datetime.utcnow()
        self.config.last_sync_at = now
        self.config.last_sync_status = status
        self.config.last_sync_message = summary[:255]

        log_entry = Integration1CLog(
            direction=eff_dir,
            adapter_type=self.config.adapter_type,
            status=status,
            entity_type="batch",
            summary=summary[:255],
            details_json=json.dumps(
                {"push": push_stats, "pull": pull_stats, "errors": all_errors[:25]},
                ensure_ascii=False,
            ),
            created_count=total_created,
            updated_count=total_updated,
            error_count=total_errors,
            actor_id=actor.id if actor else None,
        )
        db.session.add(log_entry)

        actor_id = actor.id if actor else None
        actor_name = actor.full_name if actor else "1С:Бухгалтерия"
        emit_live_event(
            "onec_sync_completed",
            "finance",
            log_entry.id,
            actor_id,
            actor_name,
            summary,
            {
                "status": status,
                "created": total_created,
                "updated": total_updated,
                "errors": total_errors,
            },
        )
        db.session.commit()

        return {
            "ok": status != "error",
            "status": status,
            "summary": summary,
            "push": push_stats,
            "pull": pull_stats,
            "errors": all_errors,
            "log_id": log_entry.id,
        }

    # -------------------- WEBHOOK / INBOUND REST API --------------------

    def process_inbound_payload(
        self, payload: Dict[str, Any], actor: Optional[User] = None
    ) -> Dict[str, Any]:
        """Обрабатывает входящий пакет JSON из HTTP-сервиса 1С или локального агента."""
        created = 0
        updated = 0
        errors: List[str] = []

        # Поддержка двух форматов: {clients: [...], payments: [...]} или {entity_type: "payments", items: [...]}
        bundles: Dict[str, List[Dict[str, Any]]] = {}
        if isinstance(payload.get("entity_type"), str) and isinstance(payload.get("items"), list):
            bundles[payload["entity_type"]] = payload["items"]
        else:
            for key in ("clients", "contracts", "invoices", "income_payments", "payments", "expense_payments", "acts"):
                if isinstance(payload.get(key), list):
                    bundles[key] = payload[key]

        handlers = {
            "clients": self._upsert_client_from_1c,
            "contracts": self._upsert_contract_from_1c,
            "invoices": self._upsert_invoice_from_1c,
            "income_payments": lambda it: self._upsert_payment_from_1c(it, "income"),
            "payments": lambda it: self._upsert_payment_from_1c(
                it, "expense" if str(it.get("tx_type", "")).lower() == "expense" else "income"
            ),
            "expense_payments": lambda it: self._upsert_payment_from_1c(it, "expense"),
            "acts": self._upsert_act_from_1c,
        }

        for key in ("clients", "contracts", "invoices", "income_payments", "payments", "expense_payments", "acts"):
            for item in bundles.get(key, []):
                try:
                    res_act, _ = handlers[key](item)
                    if res_act == "created":
                        created += 1
                    elif res_act == "updated":
                        updated += 1
                except Exception as exc:
                    errors.append(f"{key}: {exc}")

        status = "success" if not errors else ("partial" if (created or updated) else "error")
        summary = f"Входящий пакет 1С: создано {created}, обновлено {updated}, ошибок {len(errors)}"
        log_entry = Integration1CLog(
            direction="webhook_in",
            adapter_type=self.config.adapter_type,
            status=status,
            entity_type="batch",
            summary=summary,
            details_json=json.dumps({"errors": errors[:25]}, ensure_ascii=False),
            created_count=created,
            updated_count=updated,
            error_count=len(errors),
            actor_id=actor.id if actor else None,
        )
        db.session.add(log_entry)
        self.config.last_sync_at = datetime.utcnow()
        self.config.last_sync_status = status
        self.config.last_sync_message = summary
        emit_live_event(
            "onec_sync_completed",
            "finance",
            None,
            actor.id if actor else None,
            "1С Webhook",
            summary,
            {"created": created, "updated": updated, "errors": len(errors)},
        )
        db.session.commit()
        return {
            "ok": status != "error",
            "status": status,
            "created": created,
            "updated": updated,
            "errors": errors,
            "summary": summary,
        }

    def export_changes_for_1c(self, only_pending: bool = False) -> Dict[str, Any]:
        """Формирует JSON-пакет данных CRM для вытягивания со стороны 1С или локального агента."""
        def _flt(model_cls):
            q = model_cls.query
            if only_pending and hasattr(model_cls, "sync_status"):
                q = q.filter(model_cls.sync_status.in_(["local", "pending", "error"]))
            return q.all()

        return {
            "ok": True,
            "exported_at": datetime.utcnow().isoformat() + "Z",
            "organization": {
                "name": self.config.organization_name,
                "inn": self.config.organization_inn,
                "kpp": self.config.organization_kpp,
            },
            "clients": [self.client_to_1c_payload(c) for c in _flt(Client)],
            "contracts": [self.contract_to_1c_payload(ct) for ct in _flt(Contract)],
            "invoices": [
                self.invoice_to_1c_payload(inv)
                for inv in _flt(FinanceInvoice)
                if inv.status != "draft"
            ],
            "acts": [
                self.act_to_1c_payload(act) for act in _flt(FinanceAct) if act.status != "draft"
            ],
            "transactions": [
                self.tx_to_1c_payload(tx)
                for tx in _flt(FinanceTransaction)
                if tx.status == "confirmed"
            ],
        }


# ==================== 1C CLIENT-BANK EXCHANGE (.TXT) ====================


def decode_1c_file_bytes(raw_bytes: bytes) -> str:
    for enc in ("utf-8-sig", "cp1251", "utf-8"):
        try:
            return raw_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("cp1251", errors="replace")


def parse_1c_clientbank_exchange(text: str) -> List[Dict[str, str]]:
    """
    Парсит стандартный файл обмена 1С:Предприятие ↔ Клиент-Банк (1CClientBankExchange).
    Поддерживает секции СекцияДокумент=...КонецДокумента.
    """
    docs: List[Dict[str, str]] = []
    current: Optional[Dict[str, str]] = None

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("СекцияДокумент="):
            current = {"ТипДокумента": line.split("=", 1)[1].strip()}
        elif line == "КонецДокумента":
            if current is not None:
                docs.append(current)
                current = None
        elif current is not None and "=" in line:
            key, val = line.split("=", 1)
            current[key.strip()] = val.strip()
    return docs


def import_1c_clientbank_file(
    raw_bytes: bytes, config: Optional[Integration1CConfig] = None, actor: Optional[User] = None
) -> Dict[str, Any]:
    """Импортирует банковскую выписку 1CClientBankExchange в FinanceTransaction и обновляет статусы счетов."""
    cfg = config or get_or_create_1c_config()
    org_inn = _normalize_inn(cfg.organization_inn)
    text = decode_1c_file_bytes(raw_bytes)
    docs = parse_1c_clientbank_exchange(text)

    created = 0
    skipped = 0
    matched_invoices = 0

    for doc in docs:
        doc_num = doc.get("Номер", "").strip()
        amount = _safe_float(doc.get("Сумма"), 0.0)
        if amount <= 0:
            skipped += 1
            continue

        payer_inn = _normalize_inn(doc.get("ПлательщикИНН"))
        recv_inn = _normalize_inn(doc.get("ПолучательИНН"))
        purpose = doc.get("НазначениеПлатежа", "").strip()

        # Определяем направление платежа по ИНН нашей организации или датам зачисления/списания
        if org_inn and recv_inn == org_inn:
            tx_type = "income"
        elif org_inn and payer_inn == org_inn:
            tx_type = "expense"
        elif doc.get("ДатаПоступило") and not doc.get("ДатаСписано"):
            tx_type = "income"
        elif doc.get("ДатаСписано") and not doc.get("ДатаПоступило"):
            tx_type = "expense"
        else:
            tx_type = "income"

        tx_date = _parse_1c_date(
            doc.get("ДатаПоступило") or doc.get("ДатаСписано") or doc.get("Дата")
        )
        cp_inn = payer_inn if tx_type == "income" else recv_inn
        cp_name = (
            doc.get("Плательщик1") or doc.get("Плательщик") or ""
            if tx_type == "income"
            else doc.get("Получатель1") or doc.get("Получатель") or ""
        ).strip()

        if doc_num:
            dup = FinanceTransaction.query.filter_by(
                tx_number=doc_num, tx_date=tx_date, amount=amount, tx_type=tx_type
            ).first()
            if dup:
                skipped += 1
                continue

        client = _find_client_by_1c(None, cp_inn, cp_name)
        inv = _find_invoice_for_payment(None, None, purpose) if tx_type == "income" else None
        if inv:
            matched_invoices += 1

        tx = FinanceTransaction(
            tx_number=doc_num,
            tx_type=tx_type,
            tx_date=tx_date,
            amount=amount,
            category="Оплата по договору" if tx_type == "income" else "Расход по банку (выписка 1С)",
            counterparty_name=client.name if client else cp_name,
            counterparty_inn=cp_inn,
            client_id=client.id if client else (inv.client_id if inv else None),
            project_id=inv.project_id if inv else None,
            invoice_id=inv.id if inv else None,
            contract_id=inv.contract_id if inv else None,
            created_by_id=actor.id if actor else None,
            payment_method="bank",
            purpose=purpose or "Импорт из выписки 1CClientBankExchange",
            status="confirmed",
            external_1c_doc_type=doc.get("ТипДокумента", "Платежное поручение"),
            sync_status="synced",
            last_synced_at=datetime.utcnow(),
        )
        db.session.add(tx)
        db.session.flush()
        if inv:
            inv.recalculate_payment_status()
        created += 1

    summary = (
        f"Импорт выписки 1CClientBankExchange: загружено {created}, "
        f"привязано к счетам {matched_invoices}, пропущено дублей {skipped}"
    )
    log_entry = Integration1CLog(
        direction="file_import",
        adapter_type="file_exchange",
        status="success" if docs else "error",
        entity_type="payment",
        summary=summary,
        created_count=created,
        updated_count=matched_invoices,
        error_count=0 if docs else 1,
        actor_id=actor.id if actor else None,
    )
    db.session.add(log_entry)
    emit_live_event(
        "onec_sync_completed",
        "finance",
        None,
        actor.id if actor else None,
        actor.full_name if actor else "Выписка 1С",
        summary,
        {"created": created, "matched_invoices": matched_invoices},
    )
    db.session.commit()

    return {
        "ok": len(docs) > 0,
        "total_docs": len(docs),
        "created": created,
        "skipped": skipped,
        "matched_invoices": matched_invoices,
        "summary": summary,
    }


def export_1c_clientbank_file(
    config: Integration1CConfig, transactions: List[FinanceTransaction]
) -> str:
    """Формирует текстовый файл 1CClientBankExchange для загрузки в 1С:Бухгалтерия."""
    today_str = date.today().strftime("%d.%m.%Y")
    lines = [
        "1CClientBankExchange",
        "ВерсияФормата=1.03",
        "Кодировка=UTF-8",
        "Отправитель=ARCH_CRM",
        "Получатель=1C:Enterprise",
        f"ДатаСоздания={today_str}",
        f"ДатаНачала={today_str}",
        f"ДатаКонца={today_str}",
        f"РасчСчет={config.organization_account or ''}",
    ]
    for tx in transactions:
        cp_name = tx.counterparty_name or (tx.client.name if tx.client else "Контрагент")
        cp_inn = tx.counterparty_inn or (tx.client.inn if tx.client else "")
        cp_acc = tx.client.bank_account if tx.client else ""
        cp_bik = tx.client.bik if tx.client else ""
        lines.extend(
            [
                "СекцияДокумент=Платежное поручение",
                f"Номер={tx.tx_number or tx.id}",
                f"Дата={tx.tx_date.strftime('%d.%m.%Y')}",
                f"Сумма={tx.amount:.2f}",
                f"ПлательщикИНН={cp_inn if tx.tx_type == 'income' else (config.organization_inn or '')}",
                f"Плательщик={cp_name if tx.tx_type == 'income' else (config.organization_name or '')}",
                f"ПлательщикРасчСчет={cp_acc if tx.tx_type == 'income' else (config.organization_account or '')}",
                f"ПлательщикБИК={cp_bik if tx.tx_type == 'income' else (config.organization_bik or '')}",
                f"ПолучательИНН={(config.organization_inn or '') if tx.tx_type == 'income' else cp_inn}",
                f"Получатель={(config.organization_name or '') if tx.tx_type == 'income' else cp_name}",
                f"ПолучательРасчСчет={(config.organization_account or '') if tx.tx_type == 'income' else cp_acc}",
                f"ПолучательБИК={(config.organization_bik or '') if tx.tx_type == 'income' else cp_bik}",
                f"НазначениеПлатежа={tx.purpose or tx.category}",
                "КонецДокумента",
            ]
        )
    lines.append("КонецФайла")
    return "\r\n".join(lines) + "\r\n"


def generate_sync_agent_script(crm_base_url: str, config: Integration1CConfig) -> str:
    """Генерирует готовый Python-скрипт локального агента синхронизации (если 1С закрыта в локальной сети)."""
    clean_url = (crm_base_url or "http://127.0.0.1:5000").rstrip("/")
    odata_url = (config.base_url or "http://localhost/buh/odata/standard.odata").rstrip("/")
    return f'''#!/usr/bin/env python3
"""
Локальный агент двусторонней синхронизации ARCH_CRM <-> 1С OData.
Запускается на компьютере или сервере в локальной сети рядом с 1С (по расписанию cron / Планировщику задач Windows).
Не требует внешних зависимостей (только стандартная библиотека Python 3.8+).
"""
import base64
import json
import urllib.request

CRM_URL = {clean_url!r}
CRM_API_TOKEN = {config.api_token!r}

ONEC_ODATA_URL = {odata_url!r}
ONEC_USER = {config.username!r}
ONEC_PASSWORD = "CHANGE_ME_1C_PASSWORD"


def http_json(url, method="GET", headers=None, body=None):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers or {{}}, method=method)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    crm_headers = {{
        "Authorization": f"Bearer {{CRM_API_TOKEN}}",
        "Content-Type": "application/json; charset=utf-8",
    }}
    onec_auth = base64.b64encode(f"{{ONEC_USER}}:{{ONEC_PASSWORD}}".encode("utf-8")).decode("ascii")
    onec_headers = {{
        "Authorization": f"Basic {{onec_auth}}",
        "Accept": "application/json",
        "Content-Type": "application/json; charset=utf-8",
    }}

    # 1. Забираем новые объекты из ARCH_CRM и отправляем в 1С
    crm_data = http_json(f"{{CRM_URL}}/api/1c/export?only_pending=1", headers=crm_headers)
    for client in crm_data.get("clients", []):
        http_json(f"{{ONEC_ODATA_URL}}/Catalog_Контрагенты?$format=json", method="POST", headers=onec_headers, body=client)
    for inv in crm_data.get("invoices", []):
        http_json(f"{{ONEC_ODATA_URL}}/Document_СчетНаОплатуПокупателю?$format=json", method="POST", headers=onec_headers, body=inv)

    # 2. Забираем поступления и контрагентов из 1С и пушим в ARCH_CRM
    payments = http_json(f"{{ONEC_ODATA_URL}}/Document_ПоступлениеНаРасчетныйСчет?$format=json&$top=100", headers=onec_headers)
    clients = http_json(f"{{ONEC_ODATA_URL}}/Catalog_Контрагенты?$format=json&$top=200", headers=onec_headers)
    result = http_json(
        f"{{CRM_URL}}/api/1c/inbound",
        method="POST",
        headers=crm_headers,
        body={{
            "clients": clients.get("value", []),
            "income_payments": payments.get("value", []),
        }},
    )
    print("Результат синхронизации:", result.get("summary"))


if __name__ == "__main__":
    main()
'''
