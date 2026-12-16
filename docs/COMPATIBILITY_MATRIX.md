# Кросс-браузерное и кросс-платформенное тестирование ARCH_CRM_SYSTEM

Документ подготовлен в рамках производственной практики по модулю **ПМд.14 «Верификация и тестирование программных продуктов»** (тема: *«Кросс-браузерное и кросс-платформенное тестирование веб-приложения с матрицей совместимости»*).

---

## 1. Область тестирования и окружение

- **Тестируемая система:** `ARCH_CRM_SYSTEM` (Python 3, Flask, SQLAlchemy, SQLite, Jinja2, Bootstrap 5, Chart.js 4.4.3, Frappe Gantt 0.6.1, FullCalendar 6.1.15, Vanilla JS).
- **Браузерные движки E2E (Playwright):**
  - **Blink / Chromium** (Google Chrome, Microsoft Edge, Яндекс Браузер);
  - **Gecko** (Mozilla Firefox);
  - **WebKit** (Apple Safari / iOS Safari).
- **Целевые разрешения экрана (Viewports):**
  - **Desktop:** `1920×1080`
  - **Laptop:** `1366×768`
  - **Mobile:** `390×844` (touch-интерфейс, Android / iOS)
- **Тестовые учётные записи (изолированная БД из `seed.py`):**
  - Администратор: `admin` / `admin123`
  - Руководитель (ГАП): `manager` / `manager123`
  - Сотрудник (Архитектор): `ivanov` / `user123`

---

## 2. Чек-лист тест-кейсов (E2E и ручная верификация)

| ID | Модуль | Предусловия | Шаги проверки | Ожидаемый результат |
| :--- | :--- | :--- | :--- | :--- |
| **TC-CB-01** | Авторизация и RBAC (`/login`, `#appSidebar`) | Изолированная БД заполнена через `seed_database()`. Пользователь не авторизован. | 1. Открыть `/login`.<br>2. Войти поочерёдно под `admin`, `manager`, `ivanov`.<br>3. Проверить пункты бокового меню и доступность разделов. | Успешный вход и редирект на `/`. У `admin` видны «Сотрудники и роли» и «Финансы и 1С»; у `manager` — «Финансы и 1С» (без администрирования); у `ivanov` скрыты оба раздела; `0` JS-ошибок. |
| **TC-CB-02** | Интерактивный дашборд (`/`, `/api/dashboard/summary`) | Пользователь авторизован (`admin`/`manager`). | 1. Открыть `/`.<br>2. Проверить отрисовку 4 графиков (`#statusChart`, `#monthlyTrendChart`, `#workloadChart`, `#funnelChart`) и блока «Коммерция и финансы бюро».<br>3. Переключить фильтр периода (`#filterPeriod` → `30d`) и охват (`Мои задачи`). | Запрос `GET /api/dashboard/summary` возвращает HTTP `200`, графики и KPI перерисовываются без перезагрузки, горизонтальное переполнение отсутствует (`scrollWidth <= innerWidth`). |
| **TC-CB-03** | Канбан-доска сделок (`/deals?view=kanban`, `/api/deals/<id>/stage`) | Пользователь авторизован как `manager`. В БД есть сделки в разных этапах. | 1. Открыть `/deals?view=kanban` на `1920×1080`, `1366×768` и `390×844`.<br>2. На Desktop перетащить карточку сделки в другую колонку (Drag-and-Drop).<br>3. На Mobile/Laptop переключить этап через `.js-deal-stage-select`. | На `390×844` колонки скроллятся внутри `.deals-kanban-board` без переполнения `documentElement`. Запрос `PATCH /api/deals/<id>/stage` возвращает HTTP `200`, этап сохраняется. |
| **TC-CB-04** | Единое окно задачи, чек-лист и чат (`#taskCollabModal`) | Пользователь авторизован как `ivanov`. В БД есть активная задача. | 1. Открыть `/tasks?view=list`.<br>2. Нажать на задачу (`[data-open-task]`).<br>3. Добавить пункт чек-листа и отметить его выполненным.<br>4. Отправить сообщение в чат задачи. | `GET /api/tasks/<id>/details`, `POST /api/tasks/<id>/checklist`, `PATCH /api/tasks/checklist/<item_id>/toggle`, `POST /api/tasks/<id>/comments` возвращают HTTP `200`; данные отображаются в модальном окне. |
| **TC-CB-05** | Диаграмма Ганта и Канбан задач (`/tasks?view=gantt`, `/tasks?view=kanban`) | Пользователь авторизован. В БД есть задачи и зависимости. | 1. Открыть `/tasks?view=gantt`, переключить масштаб (`День` / `Неделя` / `Месяц`).<br>2. Открыть `/tasks?view=kanban` на `390×844`, сменить статус через `.js-kanban-status-select`. | SVG `#ganttChart` отрисовывается корректно; при смене дат на Ганте не происходит смещения дня в часовых поясах `UTC+`; на мобильном карточка переносится в целевую колонку через `POST /api/tasks/<id>/status` (`200`). |
| **TC-CB-06** | Клиенты, финансы и мобильная навигация (`/clients`, `/finance`, `/finance/invoices`) | Пользователь авторизован как `admin`/`manager`. | 1. Открыть `/clients`, `/finance`, `/finance/invoices` на `390×844`.<br>2. Открыть мобильный сайдбар кнопкой `#sidebarToggle` и закрыть по `#sidebarBackdrop` / `Escape`.<br>3. Открыть панель «Живая лента CRM» (`#liveActivityDrawer`). | Таблицы оборачиваются в `.table-responsive` без переполнения экрана; `#liveActivityDrawer` умещается в `100vw`; мобильный сайдбар плавно открывается и закрывается. |

---

## 3. Матрица кросс-браузерной и кросс-платформенной совместимости

Обозначения статусов:
- **Passed** — сценарий работает корректно без замечаний;
- **Fixed** — выявленное несоответствие браузеру/платформе устранено в ходе доработки кода;
- **Minor** — незначительное визуальное отличие на уровне системного рендера (например, нативные `<input type="date">` / скроллбары), не влияющее на функциональность.

| Браузер | Движок | ОС / Платформа | Разрешение | Авторизация и RBAC | Дашборд и графики | Канбан сделок | Задачи, чек-листы, чат | Гант и календарь | Клиенты, Финансы и 1С |
| :--- | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Google Chrome** | Blink | Windows 10/11 | `1920×1080` | Passed | Passed | Passed | Passed | Passed | Passed |
| **Google Chrome** | Blink | Ubuntu Linux | `1366×768` | Passed | Passed | Fixed | Passed | Passed | Passed |
| **Google Chrome (Mobile)** | Blink | Android | `390×844` | Passed | Passed | Fixed | Fixed | Minor | Fixed |
| **Яндекс Браузер** | Blink | Windows 10/11 | `1920×1080` | Passed | Passed | Passed | Passed | Passed | Passed |
| **Яндекс Браузер** | Blink | Android | `390×844` | Passed | Passed | Fixed | Fixed | Minor | Fixed |
| **Microsoft Edge** | Blink | Windows 10/11 | `1920×1080` | Passed | Passed | Passed | Passed | Passed | Passed |
| **Microsoft Edge** | Blink | Windows 10/11 | `1366×768` | Passed | Passed | Fixed | Passed | Passed | Passed |
| **Mozilla Firefox** | Gecko | Windows 10/11 | `1920×1080` | Passed | Fixed | Passed | Passed | Fixed | Passed |
| **Mozilla Firefox** | Gecko | Ubuntu Linux | `1366×768` | Passed | Fixed | Fixed | Passed | Fixed | Passed |
| **Apple Safari** | WebKit | macOS | `1920×1080` | Passed | Fixed | Fixed | Passed | Fixed | Passed |
| **Apple Safari (Mobile)** | WebKit | iOS | `390×844` | Passed | Fixed | Fixed | Fixed | Minor | Fixed |

---

## 4. Реестр выявленных и исправленных дефектов (Bug Reports)

| ID | Заголовок дефекта | Браузер / Платформа | Симптом и причина | Внесённое исправление |
| :--- | :--- | :--- | :--- | :--- |
| **BUG-01** | Сжатие 6 колонок канбан-доски сделок на узких экранах и невозможность перетаскивания на touch-устройствах | Android Chrome, iOS Safari (`390×844`), Laptop/Tablet (`< 1200px`) | Контейнер `d-flex` с `flex: 1 1 0` сжимал 6 колонок в ширину `390px` (~55px на колонку), а переключение этапов работало только через HTML5 Drag-and-Drop (`dragstart`/`drop`), который не поддерживается на сенсорных экранах iOS/Android. | В [static/css/style.css](..static/css/style.css) добавлена сетка `.deals-kanban-board` с адаптацией (`6` → `3` колонки и горизонтальный `scroll-snap` с `-webkit-overflow-scrolling: touch` на `< 768px`). В [templates/deals/index.html](../templates/deals/index.html) добавлен touch/клавиатурный селект `.js-deal-stage-select`, вызывающий `PATCH /api/deals/<id>/stage`. |
| **BUG-02** | Невозможность перевести статус карточки на канбан-доске задач без мыши (на мобильных устройствах) | Android, iOS (`390×844`) | Карточки в `/tasks?view=kanban` поддерживали только desktop HTML5 Drag-and-Drop. | В [templates/tasks/index.html](../templates/tasks/index.html) и [static/js/main.js](../static/js/main.js) добавлен мобильный переключатель статуса `.js-kanban-status-select` (`d-md-none`) с вызовом `POST /api/tasks/<id>/status` и пересчётом счётчиков колонок. |
| **BUG-03** | Отсутствие вендорных префиксов и fallback-свойств в CSS (`backdrop-filter`, `scrollbar-width`, `user-select`, `appearance`, `100dvh`) | Mozilla Firefox, Apple Safari (macOS / iOS) | Отсутствовали `-webkit-backdrop-filter`, `-moz-appearance: none`, `-webkit-user-select` / `-moz-user-select`, `scrollbar-width: thin` (Firefox), `100dvh` fallback (обрезание панели по высоте в iOS Safari при появлении адресной строки), а `d-block` ломал `-webkit-line-clamp: 2` в названиях сделок. | В [static/css/style.css](../ARCH_CRM_SYSTEM/static/css/style.css) добавлены префиксы `-webkit-`, `-moz-`, `@supports` fallback для `backdrop-filter`, `scrollbar-width` + `::-webkit-scrollbar`, `100dvh`, `overflow-x: clip` (с fallback `hidden`) и класс `.deals-title-clamp` с `line-clamp: 2`. |
| **BUG-04** | Переполнение ширины боковой панели и шапки на смартфонах (`390×844`) | iOS Safari, Android Chrome (`< 768px`) | У `#liveActivityDrawer` была жёстко задана ширина `400px` без `max-width: 100vw`, а `.app-topbar` имел фиксированную высоту `64px` без переноса кнопок. | В [templates/base.html](../templates/base.html) добавлено `max-width: 100vw` для `#liveActivityDrawer`. В [static/css/style.css](../static/css/style.css) под `@media (max-width: 767.98px)` сделана гибкая высота `.app-topbar`, адаптация `.tasks-search-box` и `-webkit-overflow-scrolling: touch` для `.table-responsive`. В [static/js/main.js](../static/js/main.js) добавлено автозакрытие мобильного сайдбара по клику на пункт меню и `Escape`. |
| **BUG-05** | Сдвиг даты на −1 день при перетаскивании полосы на диаграмме Ганта и обрыв SSE при навигации | Chrome / Firefox / Safari в часовых поясах `UTC+` (например, Москва `UTC+3`) | `d.toISOString().slice(0, 10)` переводил локальную полночь в UTC, сдвигая дату назад на 1 день; незакрытый `EventSource` при переходах провоцировал прерывание потока в Firefox/WebKit. | В [templates/tasks/index.html](../templates/tasks/index.html) форматирование дат в `on_date_change` переведено на локальные `getFullYear()/getMonth()/getDate()`. В [static/js/live-sync.js](../static/js/live-sync.js) добавлено закрытие `EventSource` на событие `pagehide`. |

---

## 5. Инструкция по запуску автотестов из терминала

### 5.1. Установка зависимостей и браузеров Playwright

> Для работы Playwright на Windows требуется **64-разрядный Python** (3.9+).

```bash
python -m venv venv
# Windows:
venv\Scripts\activate
# Linux / macOS:
source venv/bin/activate

pip install -r requirements.txt
playwright install chromium firefox webkit
```

### 5.2. Запуск кросс-браузерных E2E-тестов (Playwright + pytest)

```bash
# Полный прогон по всем 3 движкам (Chromium, Firefox, WebKit) и 3 разрешениям:
pytest tests/test_cross_browser.py -v

# Выборочный прогон только для одного движка (например, WebKit или Firefox):
pytest tests/test_cross_browser.py -k "webkit" -v
pytest tests/test_cross_browser.py -k "firefox" -v
```

### 5.3. Запуск модульных, интеграционных и live-sync тестов

```bash
# Все тесты проекта через pytest:
pytest -v

# Тесты финансового модуля и интеграции с 1С (через стандартный unittest, не требует внешних библиотек):
python -m unittest discover -s tests -p "test_finance*.py" -v
```
