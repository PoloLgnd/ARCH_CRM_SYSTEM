# Развёртывание в продакшене и администрирование

## 1. Переменные окружения

В `config.py` поддерживаются две ключевые переменные окружения:

* `SECRET_KEY` — криптографический ключ для подписи сессий Flask и CSRF-защиты (обязательно задайте длинную случайную строку в продакшене).
* `DATABASE_URL` — строка подключения SQLAlchemy (по умолчанию используется локальный файл `sqlite:///arch_crm.db`).

Пример файла `.env` или экспорта переменных:
```bash
export SECRET_KEY="change-me-to-a-long-random-secret-string"
export DATABASE_URL="postgresql+psycopg2://crm_user:strong_password@localhost:5432/arch_crm"
```

---

## 2. Запуск через Gunicorn + Nginx (Linux)

1. Установите `gunicorn` (и `psycopg2-binary`, если используете PostgreSQL):
   ```bash
   pip install gunicorn psycopg2-binary
   ```
2. Запустите WSGI-сервер на 4 воркерах:
   ```bash
   gunicorn -w 4 -b 127.0.0.1:8000 "app:create_app()"
   ```
3. Пример конфигурации обратного прокси **Nginx**:
   ```nginx
   server {
       listen 80;
       server_name crm.your-company.ru;

       location /static/ {
           alias /var/www/arch_crm/static/;
           expires 7d;
       }

       location / {
           proxy_pass http://127.0.0.1:8000;
           proxy_set_header Host $host;
           proxy_set_header X-Real-IP $remote_addr;
           proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
           proxy_set_header X-Forwarded-Proto $scheme;
       }
   }
   ```

---

## 3. Резервное копирование и сброс демо-данных

* При использовании SQLite вся база хранится в одном файле `arch_crm.db`. Для резервного копирования достаточно периодически копировать этот файл по расписанию `cron`.
* Если при первом запуске на чистом сервере вы хотите сразу завести реальных сотрудников вместо тестовых 24 аккаунтов, очистите тело функции `seed_database()` в `seed.py` (оставив только создание первого администратора) и удалите файл `arch_crm.db` перед запуском.
