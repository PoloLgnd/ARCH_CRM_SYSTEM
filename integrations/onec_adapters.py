from __future__ import annotations

import base64
import json
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from models import (
    Client,
    FinanceInvoice,
    Integration1CConfig,
    Mock1CObject,
    db,
)


DEFAULT_ONEC_MAPPINGS: Dict[str, Dict[str, str]] = {
    "mock_1c": {
        "clients": "Catalog_Контрагенты",
        "contracts": "Catalog_ДоговорыКонтрагентов",
        "invoices": "Document_СчетНаОплатуПокупателю",
        "income_payments": "Document_ПоступлениеНаРасчетныйСчет",
        "expense_payments": "Document_СписаниеСРасчетногоСчета",
        "acts": "Document_РеализацияТоваровУслуг",
    },
    "odata_buh30": {
        "clients": "Catalog_Контрагенты",
        "contracts": "Catalog_ДоговорыКонтрагентов",
        "invoices": "Document_СчетНаОплатуПокупателю",
        "income_payments": "Document_ПоступлениеНаРасчетныйСчет",
        "expense_payments": "Document_СписаниеСРасчетногоСчета",
        "acts": "Document_РеализацияТоваровУслуг",
    },
    "odata_unf": {
        "clients": "Catalog_Контрагенты",
        "contracts": "Catalog_ДоговорыКонтрагентов",
        "invoices": "Document_СчетНаОплату",
        "income_payments": "Document_ПоступлениеНаСчет",
        "expense_payments": "Document_РасходСоСчета",
        "acts": "Document_РасходнаяНакладная",
    },
    "http_service": {
        "clients": "clients",
        "contracts": "contracts",
        "invoices": "invoices",
        "income_payments": "income_payments",
        "expense_payments": "expense_payments",
        "acts": "acts",
    },
}


class OneCAdapterError(RuntimeError):
    """Ошибка взаимодействия с коннектором 1С."""


class Base1CAdapter:
    """Абстрактный адаптер обмена данными с 1С."""

    def __init__(self, config: Integration1CConfig) -> None:
        self.config = config
        default_map = DEFAULT_ONEC_MAPPINGS.get(
            config.adapter_type, DEFAULT_ONEC_MAPPINGS["odata_buh30"]
        )
        custom_map = config.entity_mapping
        self.entity_map: Dict[str, str] = {**default_map, **custom_map}

    def resolve_entity_name(self, logical_key: str) -> str:
        return self.entity_map.get(logical_key, logical_key)

    def test_connection(self) -> Dict[str, Any]:
        raise NotImplementedError

    def fetch_entities(
        self, logical_key: str, since: Optional[datetime] = None
    ) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def upsert_entity(
        self, logical_key: str, ref_key: Optional[str], payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        raise NotImplementedError


class OData1CAdapter(Base1CAdapter):
    """
    Адаптер стандартного REST OData 1С:Предприятие 8.3
    (подходит для 1С:Бухгалтерия 3.0, 1С:УНФ, 1С:КА, 1С:Фреш без доработки конфигурации).
    """

    def _build_headers(self) -> Dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json; charset=utf-8",
        }
        if self.config.username:
            token = base64.b64encode(
                f"{self.config.username}:{self.config.password_enc or ''}".encode("utf-8")
            ).decode("ascii")
            headers["Authorization"] = f"Basic {token}"
        elif self.config.api_token:
            headers["Authorization"] = f"Bearer {self.config.api_token}"
        return headers

    def _request_json(
        self, method: str, url: str, payload: Optional[Dict[str, Any]] = None, timeout: int = 15
    ) -> Any:
        data_bytes = None
        if payload is not None:
            data_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url, data=data_bytes, headers=self._build_headers(), method=method
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace").strip()
                if not raw:
                    return {}
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")[:400]
            except Exception:
                pass
            raise OneCAdapterError(f"HTTP {exc.code} от 1С OData ({url}): {err_body}") from exc
        except urllib.error.URLError as exc:
            raise OneCAdapterError(f"Нет соединения с сервером 1С ({url}): {exc.reason}") from exc
        except Exception as exc:
            raise OneCAdapterError(f"Ошибка разбора ответа 1С ({url}): {exc}") from exc

    def _base_url(self) -> str:
        url = (self.config.base_url or "").strip().rstrip("/")
        if not url:
            raise OneCAdapterError("Не указан URL публикации OData 1С.")
        return url

    def test_connection(self) -> Dict[str, Any]:
        base = self._base_url()
        test_url = f"{base}/?$format=json"
        data = self._request_json("GET", test_url, timeout=10)
        collections = data.get("value", []) if isinstance(data, dict) else []
        return {
            "ok": True,
            "adapter": self.config.adapter_type,
            "message": f"Соединение с 1С OData установлено (доступно коллекций: {len(collections)}).",
        }

    def fetch_entities(
        self, logical_key: str, since: Optional[datetime] = None
    ) -> List[Dict[str, Any]]:
        entity_name = urllib.parse.quote(self.resolve_entity_name(logical_key), safe="_")
        base = self._base_url()
        params = {"$format": "json", "$top": "250"}
        if since and logical_key in ("invoices", "income_payments", "expense_payments", "acts"):
            iso_dt = since.strftime("%Y-%m-%dT%H:%M:%S")
            params["$filter"] = f"Date ge datetime'{iso_dt}'"
        query = urllib.parse.urlencode(params)
        data = self._request_json("GET", f"{base}/{entity_name}?{query}")
        if isinstance(data, dict) and isinstance(data.get("value"), list):
            return data["value"]
        if isinstance(data, list):
            return data
        return []

    def upsert_entity(
        self, logical_key: str, ref_key: Optional[str], payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        entity_name = urllib.parse.quote(self.resolve_entity_name(logical_key), safe="_")
        base = self._base_url()
        clean_payload = {k: v for k, v in payload.items() if k != "Ref_Key" and v is not None}
        if ref_key:
            patch_url = f"{base}/{entity_name}(guid'{urllib.parse.quote(ref_key)}')?$format=json"
            try:
                res = self._request_json("PATCH", patch_url, clean_payload)
                if isinstance(res, dict) and not res.get("Ref_Key"):
                    res["Ref_Key"] = ref_key
                return res if isinstance(res, dict) else {"Ref_Key": ref_key}
            except OneCAdapterError as exc:
                if "HTTP 404" not in str(exc):
                    raise
        post_url = f"{base}/{entity_name}?$format=json"
        res = self._request_json("POST", post_url, clean_payload)
        return res if isinstance(res, dict) else {}


class HttpService1CAdapter(OData1CAdapter):
    """
    Адаптер для собственного HTTP-сервиса 1С (расширение .cfe)
    или локального офисного агента синхронизации.
    """

    def _build_headers(self) -> Dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json; charset=utf-8",
        }
        if self.config.api_token:
            headers["Authorization"] = f"Bearer {self.config.api_token}"
        elif self.config.username:
            token = base64.b64encode(
                f"{self.config.username}:{self.config.password_enc or ''}".encode("utf-8")
            ).decode("ascii")
            headers["Authorization"] = f"Basic {token}"
        return headers

    def test_connection(self) -> Dict[str, Any]:
        base = self._base_url()
        data = self._request_json("GET", f"{base}/health", timeout=10)
        return {
            "ok": True,
            "adapter": self.config.adapter_type,
            "message": data.get("message", "HTTP-сервис 1С отвечает корректно.")
            if isinstance(data, dict)
            else "HTTP-сервис 1С доступен.",
        }

    def fetch_entities(
        self, logical_key: str, since: Optional[datetime] = None
    ) -> List[Dict[str, Any]]:
        entity_name = urllib.parse.quote(self.resolve_entity_name(logical_key), safe="_-/")
        base = self._base_url()
        url = f"{base}/{entity_name}"
        if since:
            url += f"?since={urllib.parse.quote(since.isoformat())}"
        data = self._request_json("GET", url)
        if isinstance(data, dict):
            return data.get("items") or data.get("value") or []
        return data if isinstance(data, list) else []

    def upsert_entity(
        self, logical_key: str, ref_key: Optional[str], payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        entity_name = urllib.parse.quote(self.resolve_entity_name(logical_key), safe="_-/")
        base = self._base_url()
        body = {**payload}
        if ref_key:
            body["Ref_Key"] = ref_key
        res = self._request_json("POST", f"{base}/{entity_name}", body)
        return res if isinstance(res, dict) else {}


class Mock1CAdapter(Base1CAdapter):
    """
    Встроенный стенд-эмулятор 1С:Бухгалтерия 3.0.
    Позволяет тестировать полноценный двусторонний обмен прямо в CRM до подключения боевого сервера 1С.
    """

    def test_connection(self) -> Dict[str, Any]:
        count = Mock1CObject.query.count()
        return {
            "ok": True,
            "adapter": "mock_1c",
            "message": (
                f"Встроенный эмулятор 1С:Бухгалтерия 3.0 активен "
                f"(объектов в виртуальной базе 1С: {count})."
            ),
        }

    def fetch_entities(
        self, logical_key: str, since: Optional[datetime] = None
    ) -> List[Dict[str, Any]]:
        kind = self.resolve_entity_name(logical_key)
        query = Mock1CObject.query.filter_by(entity_kind=kind)
        if since is not None:
            query = query.filter(Mock1CObject.updated_at >= since)
        rows = query.order_by(Mock1CObject.updated_at.asc()).all()
        result: List[Dict[str, Any]] = []
        for row in rows:
            data = row.payload
            data.setdefault("Ref_Key", row.ref_key)
            result.append(data)
        return result

    def upsert_entity(
        self, logical_key: str, ref_key: Optional[str], payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        kind = self.resolve_entity_name(logical_key)
        code_or_num = str(
            payload.get("Number")
            or payload.get("Code")
            or payload.get("ИНН")
            or payload.get("Description")
            or ""
        )[:80]

        obj = None
        if ref_key:
            obj = Mock1CObject.query.filter_by(ref_key=ref_key).first()

        # В 1С контрагентов также ищут по ИНН или номеру документа, чтобы не плодить дубли
        if obj is None and payload.get("ИНН") and logical_key == "clients":
            inn_val = str(payload["ИНН"]).strip()
            if inn_val:
                for cand in Mock1CObject.query.filter_by(entity_kind=kind).all():
                    if str(cand.payload.get("ИНН", "")).strip() == inn_val:
                        obj = cand
                        break

        if obj is None and code_or_num and logical_key in ("contracts", "invoices", "acts"):
            obj = Mock1CObject.query.filter_by(
                entity_kind=kind, code_or_number=code_or_num
            ).first()

        now_iso = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S")
        if obj is None:
            new_guid = ref_key or str(uuid.uuid4())
            stored = {**payload, "Ref_Key": new_guid, "UpdatedAt": now_iso}
            if logical_key == "clients" and not stored.get("Code"):
                stored["Code"] = f"1C-{Mock1CObject.query.filter_by(entity_kind=kind).count() + 1:04d}"
            obj = Mock1CObject(
                entity_kind=kind,
                ref_key=new_guid,
                code_or_number=code_or_num,
                payload_json=json.dumps(stored, ensure_ascii=False),
            )
            db.session.add(obj)
        else:
            merged = {**obj.payload, **payload, "Ref_Key": obj.ref_key, "UpdatedAt": now_iso}
            obj.code_or_number = code_or_num or obj.code_or_number
            obj.payload_json = json.dumps(merged, ensure_ascii=False)
            obj.updated_at = datetime.utcnow()
            stored = merged

        db.session.flush()
        return stored

    def simulate_accounting_updates(self) -> Dict[str, int]:
        """
        Создаёт реалистичные события на стороне виртуальной 1С (поступление оплаты по открытому счёту,
        подписание акта или новый контрагент из 1С), чтобы можно было сразу проверить Pull-синхронизацию.
        """
        created_payments = 0
        created_clients = 0

        # 1. Найти неоплаченный или частично оплаченный счёт в CRM и зафиксировать оплату в 1С
        target_inv = (
            FinanceInvoice.query.filter(FinanceInvoice.status.in_(["issued", "partial", "overdue"]))
            .order_by(FinanceInvoice.issue_date.asc())
            .first()
        )
        if target_inv and target_inv.remaining_amount > 0:
            client_guid = target_inv.client.external_1c_guid if target_inv.client else None
            if target_inv.client and not client_guid:
                client_res = self.upsert_entity(
                    "clients",
                    None,
                    {
                        "Description": target_inv.client.name,
                        "ИНН": target_inv.client.inn or "",
                        "КПП": target_inv.client.kpp or "",
                    },
                )
                client_guid = client_res.get("Ref_Key")

            pay_num = f"ПП-1С-{datetime.utcnow().strftime('%H%M%S')}"
            pay_amount = round(target_inv.remaining_amount, 2)
            self.upsert_entity(
                "income_payments",
                None,
                {
                    "Number": pay_num,
                    "Date": date.today().strftime("%Y-%m-%dT10:30:00"),
                    "СуммаДокумента": pay_amount,
                    "Контрагент_Key": client_guid,
                    "КонтрагентИНН": target_inv.client.inn if target_inv.client else "",
                    "КонтрагентНаименование": target_inv.client.name if target_inv.client else "",
                    "СчетНаОплату_Key": target_inv.external_1c_guid,
                    "СчетНаОплатуНомер": target_inv.number,
                    "НазначениеПлатежа": f"Оплата по счёту {target_inv.number} ({target_inv.title})",
                    "Категория": "Оплата по договору",
                    "Проведен": True,
                },
            )
            created_payments += 1

        # 2. Если ещё нет нового контрагента из 1С — добавим пример контрагента, созданного бухгалтером в 1С
        buh_inn = "7714905512"
        existing_crm = Client.query.filter_by(inn=buh_inn).first()
        existing_1c = any(
            str(o.payload.get("ИНН", "")).strip() == buh_inn
            for o in Mock1CObject.query.filter_by(
                entity_kind=self.resolve_entity_name("clients")
            ).all()
        )
        if not existing_crm and not existing_1c:
            self.upsert_entity(
                "clients",
                None,
                {
                    "Code": "1C-BUH-099",
                    "Description": "ООО «МонолитПроект Строй»",
                    "НаименованиеПолное": "Общество с ограниченной ответственностью «МонолитПроект Строй»",
                    "ИНН": buh_inn,
                    "КПП": "771401001",
                    "ОГРН": "1197746321890",
                    "ЮрЛицоФизЛицо": "Юридическое лицо",
                    "ЮридическийАдрес": "125167, г. Москва, Ленинградский пр-т, д. 37, к. 9",
                    "Банк": "АО «Альфа-Банк»",
                    "БИК": "044525593",
                    "РасчетныйСчет": "40702810402300041290",
                    "КоррСчет": "30101810200000000593",
                    "Телефон": "+7 (495) 640-90-15",
                    "Email": "buh@monolit-stroy.ru",
                    "КонтактноеЛицо": "Ермаков Сергей Владимирович (гл. бухгалтер)",
                    "СистемаНалогообложения": "ОСНО (НДС 20%)",
                },
            )
            created_clients += 1

        db.session.commit()
        return {
            "created_payments": created_payments,
            "created_clients": created_clients,
        }


def get_adapter(config: Integration1CConfig) -> Base1CAdapter:
    """Фабрика адаптера 1С по настройкам в Integration1CConfig."""
    if config.adapter_type in ("odata_buh30", "odata_unf"):
        return OData1CAdapter(config)
    if config.adapter_type == "http_service":
        return HttpService1CAdapter(config)
    return Mock1CAdapter(config)
