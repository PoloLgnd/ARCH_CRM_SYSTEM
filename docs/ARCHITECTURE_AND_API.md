# Техническая документация: Архитектура, База данных и REST API

## 1. Архитектура приложения

Приложение построено по модульной архитектуре на базе **Flask** и **SQLAlchemy ORM**:

```text
arch_crm/
├── app.py                  # Фабрика приложения, декораторы RBAC, HTML-маршруты и JSON REST API
├── config.py               # Конфигурация SECRET_KEY и подключения к БД (SQLite / PostgreSQL)
├── models.py               # Модели SQLAlchemy, бизнес-логика зависимостей, BFS-проверка циклов и автокаскад
├── seed.py                 # Инициализация стартовых данных (24 сотрудника, 5 проектов, 20 задач, 12 связей)
├── requirements.txt        # Зависимости Python
├── static/
│   ├── css/style.css       # Адаптивный макет (Flexbox + Grid), стили Канбана и SVG-стрелок Ганта
│   └── js/main.js          # Управление мобильным сайдбаром и Drag & Drop Канбан-доски
└── templates/              # Серверные шаблоны Jinja2 + Bootstrap 5
```

### Используемые фронтенд-библиотеки (CDN)
* **Bootstrap 5.3.3 + Bootstrap Icons 1.11.3** — сетка, модальные окна, формы и адаптивный интерфейс.
* **Chart.js 4.4.3** — круговая диаграмма статусов и столбчатый график загрузки команды на дэшборде.
* **Frappe Gantt 0.6.1** — интерактивная SVG-диаграмма Ганта с поддержкой стрелок зависимостей (`dependencies`) и Drag & Drop сроков.
* **FullCalendar 6.1.15** — интерактивный календарь событий и дедлайнов.

---

## 2. Схема базы данных

База данных состоит из **6 таблиц**:

### 2.1. `users` (Сотрудники и учётные записи)
| Поле | Тип | Описание |
| :--- | :--- | :--- |
| `id` | `INTEGER PK` | Уникальный идентификатор сотрудника |
| `username` | `VARCHAR(64)` | Уникальный логин для входа |
| `full_name` | `VARCHAR(120)` | ФИО сотрудника |
| `email` | `VARCHAR(120)` | Уникальный рабочий email |
| `position` | `VARCHAR(100)` | Должность |
| `department` | `VARCHAR(100)` | Отдел (Разработка, Дизайн и Продукт, Управление и др.) |
| `password_hash` | `VARCHAR(256)` | Хеш пароля (`werkzeug.security.generate_password_hash`) |
| `role` | `VARCHAR(20)` | Роль доступа: `admin`, `manager`, `employee` |
| `is_active_user` | `BOOLEAN` | Флаг активности аккаунта (`False` = заблокирован) |

### 2.2. `projects` и `project_members` (Проекты и команды)
* `projects`: `id`, `code` (уникальный код, напр. `PRJ-101`), `title`, `description`, `client_name`, `status` (`planning`, `active`, `on_hold`, `completed`), `priority`, `start_date`, `end_date`, `budget`, `manager_id` (`FK -> users.id`).
* `project_members`: ассоциативная таблица `многие-ко-многим` (`project_id`, `user_id`).

### 2.3. `tasks` (Задачи)
| Поле | Тип | Описание |
| :--- | :--- | :--- |
| `id` | `INTEGER PK` | Номер задачи |
| `title` | `VARCHAR(200)` | Название задачи |
| `description` | `TEXT` | Подробное описание |
| `status` | `VARCHAR(30)` | Статус: `new`, `in_progress`, `review`, `done` |
| `priority` | `VARCHAR(20)` | Приоритет: `low`, `medium`, `high`, `critical` |
| `start_date` | `DATE` | Дата начала выполнения |
| `due_date` | `DATE` | Крайний срок (дедлайн) |
| `progress` | `INTEGER` | Процент выполнения (`0..100`) |
| `estimated_hours` | `FLOAT` | Трудоёмкость в часах |
| `project_id` | `INTEGER FK` | Привязка к проекту (`projects.id`, nullable) |
| `assignee_id` | `INTEGER FK` | Исполнитель (`users.id`) |
| `creator_id` | `INTEGER FK` | Постановщик (`users.id`) |

### 2.4. `task_dependencies` (Связи между задачами в диаграмме Ганта)
| Поле | Тип | Описание |
| :--- | :--- | :--- |
| `id` | `INTEGER PK` | Идентификатор связи |
| `predecessor_id` | `INTEGER FK` | Задача-источник (`tasks.id`, `ON DELETE CASCADE`) |
| `successor_id` | `INTEGER FK` | Вытекающая зависимая задача (`tasks.id`, `ON DELETE CASCADE`) |
| `dependency_type` | `VARCHAR(10)` | Тип зависимости (`FS` — Finish-to-Start) |
| `created_at` | `DATETIME` | Дата создания связи |

Ограничение уникальности: `UNIQUE(predecessor_id, successor_id)`.

### 2.5. `calendar_events` (События календаря)
* `id`, `title`, `description`, `event_type` (`meeting`, `milestone`, `release`, `personal`), `start_datetime`, `end_datetime`, `color`, `creator_id`, `project_id`.

---

## 3. Алгоритмы графа зависимостей (`models.py`)

### 3.1. Защита от циклических зависимостей (`has_dependency_cycle`)
Перед созданием связи `predecessor_id → successor_id` выполняется поиск в ширину (BFS) по исходящим рёбрам графа, начиная из `successor_id`. Если узел `predecessor_id` достижим из `successor_id` (или `predecessor_id == successor_id`), связь отклоняется, предотвращая бесконечную рекурсию при расчёте дат и отрисовке стрелок.

### 3.2. Автоматический каскадный сдвиг дат (`cascade_task_dates`)
При создании связи или перетаскивании полосы задачи-источника на диаграмме Ганта:
1. Вычисляется длительность зависимой задачи: `duration = max(0, (succ.due_date - succ.start_date).days)`.
2. Если `succ.start_date <= pred.due_date`, дата начала зависимой задачи устанавливается на `pred.due_date + 1 день`, а дедлайн — на `succ.start_date + duration`.
3. Процедура рекурсивно применяется ко всем последующим звеньям цепочки (`A → B → C`).

---

## 4. Справочник JSON REST API

Все API-эндпоинты требуют активной сессии авторизованного пользователя (`@login_required`).

### 4.0. Универсальное inline-обновление параметров задачи (Список задач)
* **URL:** `PATCH /api/tasks/<int:task_id>` (также поддерживается `POST`)
* **Тело запроса (любой набор изменяемых полей):**
  ```json
  {
    "title": "Обновлённое название задачи",
    "project_id": 2,
    "assignee_id": 6,
    "priority": "high",
    "status": "in_progress",
    "progress": 60,
    "start_date": "2026-11-23",
    "due_date": "2026-11-28",
    "auto_cascade": true
  }
  ```
* **Ответ (`200 OK`):** возвращает обновлённый объект задачи (`task`), список каскадно сдвинутых ID (`cascaded_ids`) и обновлённые зависимые задачи (`related_tasks`).

### 4.1. Обновление статуса задачи (Канбан Drag & Drop)
* **URL:** `POST /api/tasks/<int:task_id>/status`
* **Тело запроса:**
  ```json
  { "status": "in_progress" }
  ```
* **Ответ (`200 OK`):**
  ```json
  { "ok": true, "status": "in_progress", "progress": 50 }
  ```

### 4.2. Обновление сроков и прогресса задачи (Гант Drag & Drop)
* **URL:** `POST /api/tasks/<int:task_id>/dates`
* **Тело запроса:**
  ```json
  {
    "start_date": "2026-11-20",
    "due_date": "2026-11-25",
    "auto_cascade": true
  }
  ```
* **Ответ (`200 OK`):**
  ```json
  {
    "ok": true,
    "cascaded_ids": [4, 5]
  }
  ```

### 4.3. Создание связи между задачами
* **URL:** `POST /api/tasks/dependencies`
* **Тело запроса:**
  ```json
  {
    "predecessor_id": 2,
    "successor_id": 4,
    "auto_align": true
  }
  ```
* **Успешный ответ (`200 OK`):**
  ```json
  {
    "ok": true,
    "dependency": {
      "id": 13,
      "predecessor_id": 2,
      "predecessor_title": "Разработка REST API",
      "successor_id": 4,
      "successor_title": "Интеграция с платёжным шлюзом"
    },
    "cascaded_ids": [4, 5]
  }
  ```
* **Ошибка при цикле (`400 Bad Request`):**
  ```json
  {
    "ok": false,
    "error": "Невозможно создать связь: образуется циклическая зависимость (A → B → ... → A)."
  }
  ```

### 4.4. Удаление связи между задачами
* **URL:** `DELETE /api/tasks/dependencies/<int:dep_id>`
* **Ответ (`200 OK`):** `{"ok": true}`

### 4.5. Получение событий и задач для календаря
* **URL:** `GET /api/calendar/events?project_id=1&only_my=0`
* **Ответ (`200 OK`):** массив объектов в формате FullCalendar Event Object.
