import json as _json
from datetime import date, datetime, timedelta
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
)


def seed_database():
    if User.query.first() is not None:
        return

    today = date.today()

    staff_data = [
        ("admin", "Алексей Соколов", "sokolov@arch-crm.ru", "Управляющий партнёр / Админ", "Управление", "admin", "admin123"),
        ("manager", "Елена Морозова", "morozova@arch-crm.ru", "Главный архитектор проекта (ГАП)", "Архитектурный отдел", "manager", "manager123"),
        ("kuznetsov", "Дмитрий Кузнецов", "kuznetsov@arch-crm.ru", "Главный инженер проекта (ГИП)", "Конструктив и инженерия", "manager", "manager123"),
        ("smirnova", "Анна Смирнова", "smirnova@arch-crm.ru", "Руководитель студии интерьеров", "Дизайн интерьеров", "manager", "manager123"),
        ("ivanov", "Иван Иванов", "ivanov@arch-crm.ru", "Ведущий архитектор", "Архитектурный отдел", "employee", "user123"),
        ("petrova", "Мария Петрова", "petrova@arch-crm.ru", "Архитектор-градостроитель", "Архитектурный отдел", "employee", "user123"),
        ("volkov", "Сергей Волков", "volkov@arch-crm.ru", "Ведущий инженер-конструктор (КР)", "Конструктив и инженерия", "employee", "user123"),
        ("novikova", "Ольга Новикова", "novikova@arch-crm.ru", "Дизайнер интерьеров", "Дизайн интерьеров", "employee", "user123"),
        ("fedorov", "Артём Фёдоров", "fedorov@arch-crm.ru", "BIM-координатор", "BIM и визуализация", "employee", "user123"),
        ("mikhailova", "Татьяна Михайлова", "mikhailova@arch-crm.ru", "Архитектор рабочей документации", "Архитектурный отдел", "employee", "user123"),
        ("egorov", "Максим Егоров", "egorov@arch-crm.ru", "Инженер ОВиК и ВК", "Конструктив и инженерия", "employee", "user123"),
        ("kozlova", "Екатерина Козлова", "kozlova@arch-crm.ru", "3D-визуализатор", "BIM и визуализация", "employee", "user123"),
        ("stepanov", "Николай Степанов", "stepanov@arch-crm.ru", "Инженер ЭОМ и СС", "Конструктив и инженерия", "employee", "user123"),
        ("nikolaeva", "Наталья Николаева", "nikolaeva@arch-crm.ru", "Менеджер по развитию и тендерам", "Работа с клиентами", "employee", "user123"),
        ("orlov", "Павел Орлов", "orlov@arch-crm.ru", "Руководитель клиентского отдела", "Работа с клиентами", "employee", "user123"),
        ("andreeva", "Юлия Андреева", "andreeva@arch-crm.ru", "Комплектатор интерьеров", "Дизайн интерьеров", "employee", "user123"),
        ("makarov", "Андрей Макаров", "makarov@arch-crm.ru", "Архитектор (АГР и фасады)", "Архитектурный отдел", "employee", "user123"),
        ("zaharova", "Светлана Захарова", "zaharova@arch-crm.ru", "Инженер-сметчик", "Конструктив и инженерия", "employee", "user123"),
        ("zaitsev", "Роман Зайцев", "zaitsev@arch-crm.ru", "Ландшафтный архитектор", "Архитектурный отдел", "employee", "user123"),
        ("solovieva", "Виктория Соловьёва", "solovieva@arch-crm.ru", "HR и офис-менеджер", "Управление", "employee", "user123"),
        ("borisov", "Кирилл Борисов", "borisov@arch-crm.ru", "Инженер авторского надзора", "Конструктив и инженерия", "employee", "user123"),
        ("koroleva", "Алина Королёва", "koroleva@arch-crm.ru", "Менеджер по работе с заказчиками", "Работа с клиентами", "employee", "user123"),
        ("gusev", "Денис Гусев", "gusev@arch-crm.ru", "Специалист по согласованиям и экспертизе", "Управление", "employee", "user123"),
        ("titova", "Ксения Титова", "titova@arch-crm.ru", "Нормоконтролёр и архивариус", "BIM и визуализация", "employee", "user123"),
    ]

    users = {}
    for uname, fname, email, pos, dept, role, pwd in staff_data:
        u = User(
            username=uname,
            full_name=fname,
            email=email,
            position=pos,
            department=dept,
            role=role,
            is_active_user=True,
        )
        u.set_password(pwd)
        db.session.add(u)
        users[uname] = u

    db.session.flush()

    c1 = Client(
        name="ГК «Северная Столица Девелопмент»",
        client_type="company",
        inn="7704389210",
        kpp="770401001",
        ogrn="1147746123456",
        legal_address="123112, г. Москва, Пресненская наб., д. 12",
        bank_name="ПАО Банк ВТБ",
        bik="044525187",
        bank_account="40702810100000045120",
        corr_account="30101810700000000187",
        tax_mode="ОСНО (НДС 20%)",
        contact_person="Воронцов Игорь Сергеевич",
        phone="+7 (495) 740-18-92",
        email="vorontsov@sever-dev.ru",
        city_address="г. Москва, Пресненская наб., 12",
        source="Постоянный заказчик",
        status="active",
        notes="Крупный девелопер бизнес-класса. Требуется прохождение Москомархитектуры (АГР) и BIM-модель в Revit.",
        manager_id=users["orlov"].id,
    )
    c2 = Client(
        name="ООО «Акварель Ритейл Групп»",
        client_type="company",
        inn="7810542918",
        kpp="781001001",
        ogrn="1167847198230",
        legal_address="196128, г. Санкт-Петербург, Московский пр-т, д. 145",
        bank_name="ПАО Сбербанк",
        bik="044030653",
        bank_account="40702810855000019283",
        corr_account="30101810500000000653",
        tax_mode="ОСНО (НДС 20%)",
        contact_person="Белова Дарья Андреевна",
        phone="+7 (812) 602-44-11",
        email="d.belova@aquarelle-group.ru",
        city_address="г. Санкт-Петербург, Московский пр-т, 145",
        source="Рекомендация",
        status="active",
        notes="Сеть бутик-отелей и общественных пространств. Важны сроки сдачи рабочей документации.",
        manager_id=users["koroleva"].id,
    )
    c3 = Client(
        name="Семья Громовых (Частный заказчик)",
        client_type="individual",
        inn="",
        contact_person="Громов Константин Викторович",
        phone="+7 (916) 512-33-80",
        email="k.gromov@mail.ru",
        city_address="Московская обл., КП «Барвиха Хиллс», уч. 14",
        source="Сайт бюро",
        status="active",
        notes="Загородная резиденция 680 м² в стиле современного минимализма + ландшафтный проект и интерьеры.",
        manager_id=users["smirnova"].id,
    )
    c4 = Client(
        name="ГКУ «Дирекция развития общественных пространств»",
        client_type="government",
        inn="7707412980",
        contact_person="Сафонов Олег Николаевич",
        phone="+7 (495) 690-12-55",
        email="safonov@urban-dir.mos.ru",
        city_address="г. Москва, ул. Тверская, 13",
        source="Госзакупки / Конкурс",
        status="active",
        notes="Благоустройство набережной и павильонов проката. Обязательно прохождение государственной экспертизы.",
        manager_id=users["manager"].id,
    )
    c5 = Client(
        name="АО «Технопарк Инновация»",
        client_type="company",
        inn="5024198732",
        contact_person="Лебедева Марина Олеговна",
        phone="+7 (495) 988-71-04",
        email="lebedeva@tp-innov.ru",
        city_address="г. Красногорск, бульвар Строителей, 4",
        source="Архитектурная выставка",
        status="potential",
        notes="Планируют строительство R&D-корпуса на 12 000 м² во 2 квартале.",
        manager_id=users["nikolaeva"].id,
    )
    c6 = Client(
        name="ООО «Ресторанный дом „Соль и Перец“»",
        client_type="company",
        inn="7703819450",
        contact_person="Тарасов Артём Павлович",
        phone="+7 (903) 219-88-40",
        email="tarasov@saltpepper.rest",
        city_address="г. Москва, ул. Малая Бронная, 24",
        source="Соцсети / Портфолио",
        status="potential",
        notes="Флагманский ресторан на Патриарших прудах (340 м²), требуется дизайн-проект и авторский надзор.",
        manager_id=users["koroleva"].id,
    )

    for c in (c1, c2, c3, c4, c5, c6):
        db.session.add(c)
    db.session.flush()

    p1 = Project(
        code="PRJ-101",
        title="ЖК «Горизонт» — Архитектурная концепция и АГР",
        description="Разработка архитектурно-градостроительного решения жилого комплекса бизнес-класса (3 корпуса, 28 500 м²) с подземным паркингом.",
        client_name=c1.name,
        client_id=c1.id,
        status="active",
        priority="high",
        start_date=today - timedelta(days=12),
        end_date=today + timedelta(days=25),
        budget=4850000,
        manager_id=users["manager"].id,
        members=[users["manager"], users["kuznetsov"], users["ivanov"], users["makarov"], users["kozlova"], users["fedorov"]],
    )
    p2 = Project(
        code="PRJ-102",
        title="Бутик-отель «Невский Пассаж» — Стадия РД и интерьеры",
        description="Рабочая документация реконструкции исторического особняка под бутик-отель на 42 номера и дизайн общественных зон.",
        client_name=c2.name,
        client_id=c2.id,
        status="active",
        priority="high",
        start_date=today - timedelta(days=8),
        end_date=today + timedelta(days=34),
        budget=3600000,
        manager_id=users["kuznetsov"].id,
        members=[users["kuznetsov"], users["smirnova"], users["volkov"], users["novikova"], users["egorov"], users["borisov"]],
    )
    p3 = Project(
        code="PRJ-103",
        title="Загородная резиденция в КП «Барвиха Хиллс»",
        description="Индивидуальный жилой дом 680 м²: архитектурный и конструктивный разделы (АР, КР), инженерные сети и благоустройство участка.",
        client_name=c3.name,
        client_id=c3.id,
        status="active",
        priority="medium",
        start_date=today - timedelta(days=5),
        end_date=today + timedelta(days=18),
        budget=2400000,
        manager_id=users["smirnova"].id,
        members=[users["smirnova"], users["ivanov"], users["novikova"], users["zaitsev"], users["andreeva"]],
    )
    p4 = Project(
        code="PRJ-104",
        title="Благоустройство Южной набережной и павильонов",
        description="Концепция и проектная документация пешеходной набережной протяжённостью 1,8 км с малыми архитектурными формами.",
        client_name=c4.name,
        client_id=c4.id,
        status="planning",
        priority="medium",
        start_date=today + timedelta(days=1),
        end_date=today + timedelta(days=28),
        budget=3150000,
        manager_id=users["manager"].id,
        members=[users["manager"], users["petrova"], users["zaitsev"], users["zaharova"], users["gusev"]],
    )
    p5 = Project(
        code="PRJ-105",
        title="Внутренний BIM-стандарт и библиотека семейств Revit",
        description="Унификация шаблонов оформления чертежей (ГОСТ Р 21.101), настройка проверок коллизий и корпоративного архива.",
        client_name="Внутренний проект бюро",
        client_id=None,
        status="completed",
        priority="high",
        start_date=today - timedelta(days=25),
        end_date=today - timedelta(days=2),
        budget=450000,
        manager_id=users["admin"].id,
        members=[users["admin"], users["fedorov"], users["mikhailova"], users["titova"]],
    )

    for p in (p1, p2, p3, p4, p5):
        db.session.add(p)
    db.session.flush()

    deals_seed = [
        (
            "DEAL-101",
            "ЖК «Горизонт» — Архитектурная концепция и АГР",
            "won",
            4850000,
            100,
            "Многоквартирный жилой комплекс",
            28500,
            "АГР + Стадия П",
            today - timedelta(days=14),
            "Договор подписан, аванс 40% получен. Передано в работу проектной группе.",
            c1.id,
            "orlov",
            p1.id,
        ),
        (
            "DEAL-102",
            "Бутик-отель «Невский Пассаж» — Стадия РД",
            "won",
            3600000,
            100,
            "Гостиничный комплекс / Реконструкция",
            3200,
            "Стадия РД + Дизайн-проект",
            today - timedelta(days=10),
            "Согласованы этапы закрытия актов КС-2/КС-3 по разделам АР, КР и ИОС.",
            c2.id,
            "koroleva",
            p2.id,
        ),
        (
            "DEAL-103",
            "Резиденция «Барвиха Хиллс» — Полный цикл проектирования",
            "won",
            2400000,
            100,
            "Частный загородный дом",
            680,
            "ЭП + АР + КР + Интерьеры",
            today - timedelta(days=6),
            "Подписан комплексный договор на архитектуру, конструктив и дизайн интерьеров.",
            c3.id,
            "smirnova",
            p3.id,
        ),
        (
            "DEAL-104",
            "R&D-корпус «Технопарк Инновация» — Эскизный проект",
            "negotiation",
            6200000,
            80,
            "Общественное / Офисно-лабораторное здание",
            12000,
            "ЭП + Стадия П (BIM)",
            today + timedelta(days=7),
            "Юристы заказчика согласовывают график платежей и ответственность за прохождение экспертизы.",
            c5.id,
            "nikolaeva",
            None,
        ),
        (
            "DEAL-105",
            "Ресторан «Соль и Перец» на Малой Бронной",
            "proposal",
            1350000,
            55,
            "Общественный интерьер / HoReCa",
            340,
            "Дизайн-проект + Авторский надзор",
            today + timedelta(days=12),
            "Отправлено коммерческое предложение с 3 вариантами планировочных решений и сметой.",
            c6.id,
            "koroleva",
            None,
        ),
        (
            "DEAL-106",
            "Вторая очередь ЖК «Горизонт» — Благоустройство двора без машин",
            "briefing",
            2900000,
            35,
            "Благоустройство и ландшафт",
            14500,
            "Концепция + РД благоустройства",
            today + timedelta(days=20),
            "Проведён выезд на площадку с девелопером, формируем техническое задание на проектирование.",
            c1.id,
            "orlov",
            None,
        ),
        (
            "DEAL-107",
            "Загородный SPA-комплекс в Истринском районе",
            "lead",
            4100000,
            20,
            "Рекреационный комплекс",
            2100,
            "ЭП + П + РД",
            today + timedelta(days=28),
            "Первичная заявка с сайта. Запрошен ГПЗУ и топосъёмка участка для оценки объёма работ.",
            c5.id,
            "nikolaeva",
            None,
        ),
    ]

    for (
        dcode,
        dtitle,
        dstage,
        damount,
        dprob,
        dobj,
        darea,
        ddesign,
        dclose,
        ddesc,
        cid,
        resp_u,
        pid,
    ) in deals_seed:
        db.session.add(
            Deal(
                code=dcode,
                title=dtitle,
                stage=dstage,
                amount=damount,
                probability=dprob,
                object_type=dobj,
                area_sqm=darea,
                design_stage=ddesign,
                expected_close_date=dclose,
                description=ddesc,
                client_id=cid,
                responsible_id=users[resp_u].id,
                project_id=pid,
            )
        )

    db.session.flush()

    tasks_seed = [
        ("ux_proto", "Анализ ГПЗУ, инсоляции и посадка корпусов ЖК «Горизонт»", "done", "high", -12, -7, 100, 24, p1, "petrova", "manager"),
        ("rest_api", "Разработка планировочных решений типовых этажей и паркинга", "in_progress", "critical", -6, 1, 70, 32, p1, "ivanov", "manager"),
        ("html_tpl", "Архитектурные решения фасадов и ведомость отделки (АГР)", "in_progress", "high", -6, 4, 55, 28, p1, "makarov", "manager"),
        ("pay_gw", "Сборка буклета АГР и фотореалистичных видовых кадров", "review", "high", 2, 7, 90, 20, p1, "kozlova", "manager"),
        ("auto_qa", "Проверка BIM-модели на коллизии перед подачей в МКА", "new", "medium", 8, 14, 10, 16, p1, "fedorov", "manager"),

        ("mob_ui", "Обмерные чертежи и лазерное сканирование особняка", "done", "high", -8, -4, 100, 18, p2, "novikova", "kuznetsov"),
        ("mob_geo", "Рабочие чертежи усиления перекрытий и проёмов (раздел КР)", "in_progress", "critical", -3, 7, 45, 40, p2, "volkov", "kuznetsov"),
        ("mob_stg", "Трассировка систем вентиляции, кондиционирования и ВК", "done", "medium", -7, -3, 100, 12, p2, "egorov", "kuznetsov"),
        ("mob_ws", "Разработка дизайн-проекта номерного фонда и лобби", "in_progress", "high", -2, 8, 40, 24, p2, "smirnova", "kuznetsov"),
        ("mob_qa", "Сводный нормоконтроль комплекта РД перед выдачей в стройку", "new", "medium", 9, 18, 0, 20, p2, "borisov", "kuznetsov"),

        ("bi_req", "Согласование эскизного проекта и поэтажных планов с заказчиком", "done", "high", -5, -2, 100, 16, p3, "smirnova", "manager"),
        ("bi_etl", "Расчёт фундаментной плиты и монолитного каркаса резиденции", "in_progress", "high", -1, 5, 60, 24, p3, "volkov", "kuznetsov"),
        ("bi_ltv", "Дендроплан, вертикальная планировка и освещение участка", "new", "medium", 6, 15, 0, 20, p3, "zaitsev", "smirnova"),

        ("mkt_land", "Функциональное зонирование набережной и веломаршрутов", "new", "high", 1, 8, 15, 22, p4, "petrova", "manager"),
        ("mkt_ads", "Разработка малых архитектурных форм и павильонов проката", "new", "medium", 9, 16, 0, 16, p4, "zaitsev", "manager"),
        ("mkt_mail", "Предварительный сметный расчёт благоустройства (СБЦ)", "in_progress", "low", -1, 8, 35, 14, p4, "zaharova", "manager"),
        ("mkt_sale", "Подготовка пакета документов для прохождения экспертизы", "new", "medium", 3, 12, 0, 10, p4, "gusev", "manager"),

        ("sec_load", "Аудит корпоративных шаблонов Revit и настроек слоёв", "done", "high", -15, -7, 100, 16, p5, "fedorov", "admin"),
        ("sec_doc", "Утверждение регламента оформления и архивации чертежей", "done", "low", -6, -2, 100, 10, p5, "titova", "admin"),
        ("act_ovr", "Просроченная задача: подписание акта закрытия этапа ЭП с заказчиком", "in_progress", "high", -9, -2, 65, 8, p1, "orlov", "manager"),
    ]

    task_map = {}
    for key, title, status, prio, s_off, d_off, prog, hrs, proj, assignee_u, creator_u in tasks_seed:
        t = Task(
            title=title,
            description=f"Проектная задача в рамках объекта «{proj.title}». Оформление согласно внутреннему BIM-стандарту бюро.",
            status=status,
            priority=prio,
            start_date=today + timedelta(days=s_off),
            due_date=today + timedelta(days=d_off),
            progress=prog,
            estimated_hours=hrs,
            project_id=proj.id,
            assignee_id=users[assignee_u].id,
            creator_id=users[creator_u].id,
        )
        db.session.add(t)
        task_map[key] = t

    db.session.flush()

    dependencies_seed = [
        ("ux_proto", "rest_api"),
        ("ux_proto", "html_tpl"),
        ("rest_api", "pay_gw"),
        ("pay_gw", "auto_qa"),
        ("mob_ui", "mob_geo"),
        ("mob_stg", "mob_ws"),
        ("mob_geo", "mob_qa"),
        ("mob_ws", "mob_qa"),
        ("bi_req", "bi_etl"),
        ("bi_etl", "bi_ltv"),
        ("mkt_land", "mkt_ads"),
        ("sec_load", "sec_doc"),
    ]
    for pred_key, succ_key in dependencies_seed:
        db.session.add(
            TaskDependency(
                predecessor_id=task_map[pred_key].id,
                successor_id=task_map[succ_key].id,
                dependency_type="FS",
            )
        )

    events_seed = [
        ("Еженедельная планёрка ГАПов и ГИПов", "meeting", 0, 10, 11, "#2563eb", p1.id, "admin"),
        ("Защита буклета АГР перед заказчиком (ГК «Северная Столица»)", "milestone", 2, 14, 16, "#7c3aed", p1.id, "manager"),
        ("Выдача комплекта РД по конструктиву на стройплощадку", "release", 9, 12, 13, "#059669", p2.id, "kuznetsov"),
        ("Согласование палитры материалов и интерьеров с клиентом", "meeting", 3, 15, 16, "#d97706", p3.id, "smirnova"),
        ("Общий технический совет архитектурного бюро (24 чел.)", "meeting", 5, 11, 12, "#0284c7", None, "admin"),
        ("Сдача материалов благоустройства на экспертизу", "milestone", 15, 16, 17, "#dc2626", p4.id, "manager"),
    ]

    for title, etype, day_off, h_start, h_end, color, pid, creator_u in events_seed:
        dt_base = datetime.combine(today + timedelta(days=day_off), datetime.min.time())
        db.session.add(
            CalendarEvent(
                title=title,
                description="Запланированное совещание или контрольная точка архитектурного бюро.",
                event_type=etype,
                start_datetime=dt_base.replace(hour=h_start),
                end_datetime=dt_base.replace(hour=h_end),
                color=color,
                project_id=pid,
                creator_id=users[creator_u].id,
            )
        )

    checklist_seed = [
        ("rest_api", "Проверить коэффициенты освещённости и КЕО в квартирах", True),
        ("rest_api", "Согласовать радиусы поворота в подземном паркинге", True),
        ("rest_api", "Выгрузить ТЭПы по площадям квартир в ведомость", False),
        ("html_tpl", "Подобрать артикулы керамогранита и витражного остекления", True),
        ("html_tpl", "Оформить развёртки фасадов по осям 1–18", False),
        ("pay_gw", "Сверстать пояснительную записку и схему СПОЗУ", True),
        ("pay_gw", "Подготовить 4 вечерних и дневных ракурса", True),
        ("pay_gw", "Передать модель BIM-координатору на проверку", False),
        ("mob_geo", "Выполнить расчёт балок перекрытия 2-го этажа", True),
        ("mob_geo", "Оформить узлы опирания лестничных маршей", False),
    ]
    for idx, (tkey, item_title, done_flag) in enumerate(checklist_seed):
        if tkey in task_map:
            db.session.add(
                TaskChecklistItem(
                    task_id=task_map[tkey].id,
                    title=item_title,
                    is_done=done_flag,
                    position=idx,
                )
            )

    comments_seed = [
        ("rest_api", "kuznetsov", "Шахты инженерных коммуникаций согласованы, можно фиксировать планировки."),
        ("rest_api", "ivanov", "Принято! Обновляю ведомость площадей и передаю на сборку буклета."),
        ("pay_gw", "kozlova", "Дневные рендеры готовы, вечернюю подсветку фасадов догружу сегодня."),
        ("mob_geo", "volkov", "По результатам обмеров уточнили отметки перекрытий в центральной части."),
    ]
    for tkey, author_u, text in comments_seed:
        if tkey in task_map and author_u in users:
            db.session.add(
                TaskComment(
                    task_id=task_map[tkey].id,
                    author_id=users[author_u].id,
                    body=text,
                )
            )

    db.session.commit()
    seed_finance_demo_data()


def seed_finance_demo_data():
    """
    Заполняет финансовые сущности и конфигурацию 1С демонстрационными данными архитектурного бюро,
    если таблица договоров ещё пуста (безопасно для уже существующей локальной базы).
    """
    if Integration1CConfig.query.first() is None:
        default_map = {
            "clients": "Catalog_Контрагенты",
            "contracts": "Catalog_ДоговорыКонтрагентов",
            "invoices": "Document_СчетНаОплатуПокупателю",
            "income_payments": "Document_ПоступлениеНаРасчетныйСчет",
            "expense_payments": "Document_СписаниеСРасчетногоСчета",
            "acts": "Document_РеализацияТоваровУслуг",
        }
        db.session.add(
            Integration1CConfig(
                name="1С:Бухгалтерия 3.0 (Основная база)",
                adapter_type="mock_1c",
                is_enabled=True,
                sync_direction="bidirectional",
                base_url="https://1c.your-company.ru/buh/odata/standard.odata",
                username="odata_sync",
                entity_mapping_json=_json.dumps(default_map, ensure_ascii=False, indent=2),
            )
        )
        db.session.commit()

    if Contract.query.first() is not None:
        return

    clients = Client.query.order_by(Client.id.asc()).all()
    projects = Project.query.order_by(Project.id.asc()).all()
    if not clients or not projects:
        return

    today = date.today()
    admin_user = User.query.filter_by(role="admin").first() or User.query.first()
    actor_id = admin_user.id if admin_user else None

    p_by_code = {p.code: p for p in projects}
    d_by_code = {d.code: d for d in Deal.query.all()}

    p1 = p_by_code.get("PRJ-101") or projects[0]
    p2 = p_by_code.get("PRJ-102") or (projects[1] if len(projects) > 1 else projects[0])
    p3 = p_by_code.get("PRJ-103") or (projects[2] if len(projects) > 2 else projects[0])
    p4 = p_by_code.get("PRJ-104") or (projects[3] if len(projects) > 3 else projects[0])

    # Заполним банковские реквизиты у существующих клиентов, если они пустые
    if p1.client_record and not p1.client_record.kpp:
        p1.client_record.kpp = "770401001"
        p1.client_record.ogrn = "1147746123456"
        p1.client_record.bank_name = "ПАО Банк ВТБ"
        p1.client_record.bik = "044525187"
        p1.client_record.bank_account = "40702810100000045120"
        p1.client_record.tax_mode = "ОСНО (НДС 20%)"
    if p2.client_record and not p2.client_record.kpp:
        p2.client_record.kpp = "781001001"
        p2.client_record.ogrn = "1167847198230"
        p2.client_record.bank_name = "ПАО Сбербанк"
        p2.client_record.bik = "044030653"
        p2.client_record.bank_account = "40702810855000019283"
        p2.client_record.tax_mode = "ОСНО (НДС 20%)"

    ct1 = Contract(
        number="ДОГ-2026/01",
        title="Договор на разработку АГР и Стадии П ЖК «Горизонт»",
        contract_date=today - timedelta(days=32),
        valid_until=today + timedelta(days=120),
        client_id=p1.client_id or clients[0].id,
        deal_id=d_by_code["DEAL-101"].id if "DEAL-101" in d_by_code else None,
        project_id=p1.id,
        total_amount=4850000,
        vat_rate=20.0,
        status="active",
    )
    ct2 = Contract(
        number="ДОГ-2026/02",
        title="Договор на РД и дизайн-проект бутик-отеля «Невский Пассаж»",
        contract_date=today - timedelta(days=25),
        valid_until=today + timedelta(days=90),
        client_id=p2.client_id or clients[0].id,
        deal_id=d_by_code["DEAL-102"].id if "DEAL-102" in d_by_code else None,
        project_id=p2.id,
        total_amount=3600000,
        vat_rate=20.0,
        status="active",
    )
    ct3 = Contract(
        number="ДОГ-2026/03",
        title="Комплексное проектирование резиденции «Барвиха Хиллс»",
        contract_date=today - timedelta(days=18),
        valid_until=today + timedelta(days=75),
        client_id=p3.client_id or clients[0].id,
        deal_id=d_by_code["DEAL-103"].id if "DEAL-103" in d_by_code else None,
        project_id=p3.id,
        total_amount=2400000,
        vat_rate=0.0,
        status="active",
    )
    ct4 = Contract(
        number="ДОГ-2026/04",
        title="Концепция и ПД благоустройства Южной набережной",
        contract_date=today - timedelta(days=5),
        valid_until=today + timedelta(days=150),
        client_id=p4.client_id or clients[0].id,
        project_id=p4.id,
        total_amount=3150000,
        vat_rate=20.0,
        status="active",
    )
    db.session.add_all([ct1, ct2, ct3, ct4])
    db.session.flush()

    stages = [
        PaymentStage(contract_id=ct1.id, project_id=p1.id, title="Аванс 40% (старт концепции)", stage_code="Аванс", percent=40, planned_amount=1940000, planned_date=today - timedelta(days=28), status="paid", position=1),
        PaymentStage(contract_id=ct1.id, project_id=p1.id, title="Этап 2: Сдача буклета АГР", stage_code="АГР", percent=30, planned_amount=1455000, planned_date=today + timedelta(days=5), status="invoiced", position=2),
        PaymentStage(contract_id=ct1.id, project_id=p1.id, title="Этап 3: Завершение Стадии П", stage_code="П", percent=30, planned_amount=1455000, planned_date=today + timedelta(days=28), status="planned", position=3),
        PaymentStage(contract_id=ct2.id, project_id=p2.id, title="Аванс 50% по разделу КР и ИОС", stage_code="Аванс", percent=50, planned_amount=1800000, planned_date=today - timedelta(days=20), status="paid", position=1),
        PaymentStage(contract_id=ct2.id, project_id=p2.id, title="Этап 2: Выдача сводного комплекта РД", stage_code="РД", percent=50, planned_amount=1800000, planned_date=today + timedelta(days=14), status="invoiced", position=2),
        PaymentStage(contract_id=ct3.id, project_id=p3.id, title="Аванс и эскизный проект (50%)", stage_code="ЭП", percent=50, planned_amount=1200000, planned_date=today - timedelta(days=12), status="paid", position=1),
        PaymentStage(contract_id=ct3.id, project_id=p3.id, title="Окончательный расчёт (АР+КР+Интерьер)", stage_code="РД", percent=50, planned_amount=1200000, planned_date=today - timedelta(days=1), status="invoiced", position=2),
    ]
    db.session.add_all(stages)
    db.session.flush()

    inv1 = FinanceInvoice(
        number="СЧ-2026-001",
        issue_date=today - timedelta(days=30),
        due_date=today - timedelta(days=20),
        title="Аванс 40% по договору ДОГ-2026/01 (ЖК «Горизонт»)",
        client_id=ct1.client_id,
        project_id=p1.id,
        contract_id=ct1.id,
        payment_stage_id=stages[0].id,
        created_by_id=actor_id,
        amount=1940000,
        vat_rate=20.0,
        paid_amount=1940000,
        status="paid",
    )
    inv2 = FinanceInvoice(
        number="СЧ-2026-002",
        issue_date=today - timedelta(days=4),
        due_date=today + timedelta(days=6),
        title="Этап 2 (АГР) по договору ДОГ-2026/01 (ЖК «Горизонт»)",
        client_id=ct1.client_id,
        project_id=p1.id,
        contract_id=ct1.id,
        payment_stage_id=stages[1].id,
        created_by_id=actor_id,
        amount=1455000,
        vat_rate=20.0,
        paid_amount=0,
        status="issued",
    )
    inv3 = FinanceInvoice(
        number="СЧ-2026-003",
        issue_date=today - timedelta(days=22),
        due_date=today - timedelta(days=14),
        title="Аванс 50% по бутик-отелю «Невский Пассаж»",
        client_id=ct2.client_id,
        project_id=p2.id,
        contract_id=ct2.id,
        payment_stage_id=stages[3].id,
        created_by_id=actor_id,
        amount=1800000,
        vat_rate=20.0,
        paid_amount=1800000,
        status="paid",
    )
    inv4 = FinanceInvoice(
        number="СЧ-2026-004",
        issue_date=today - timedelta(days=6),
        due_date=today + timedelta(days=8),
        title="Промежуточный платёж по стадии РД (Невский Пассаж)",
        client_id=ct2.client_id,
        project_id=p2.id,
        contract_id=ct2.id,
        payment_stage_id=stages[4].id,
        created_by_id=actor_id,
        amount=900000,
        vat_rate=20.0,
        paid_amount=450000,
        status="partial",
    )
    inv5 = FinanceInvoice(
        number="СЧ-2026-005",
        issue_date=today - timedelta(days=16),
        due_date=today - timedelta(days=10),
        title="Аванс 50% по резиденции «Барвиха Хиллс»",
        client_id=ct3.client_id,
        project_id=p3.id,
        contract_id=ct3.id,
        payment_stage_id=stages[5].id,
        created_by_id=actor_id,
        amount=1200000,
        vat_rate=0.0,
        paid_amount=1200000,
        status="paid",
    )
    inv6 = FinanceInvoice(
        number="СЧ-2026-006",
        issue_date=today - timedelta(days=14),
        due_date=today - timedelta(days=3),
        title="Закрытие этапа КР и инженерии «Барвиха Хиллс»",
        client_id=ct3.client_id,
        project_id=p3.id,
        contract_id=ct3.id,
        payment_stage_id=stages[6].id,
        created_by_id=actor_id,
        amount=600000,
        vat_rate=0.0,
        paid_amount=0,
        status="issued",
    )
    db.session.add_all([inv1, inv2, inv3, inv4, inv5, inv6])
    db.session.flush()

    txs = [
        FinanceTransaction(
            tx_number="ПП-401",
            tx_type="income",
            tx_date=today - timedelta(days=27),
            amount=1940000,
            category="Аванс по договору",
            counterparty_name=p1.client_name,
            counterparty_inn=p1.client_record.inn if p1.client_record else "",
            client_id=ct1.client_id,
            project_id=p1.id,
            invoice_id=inv1.id,
            contract_id=ct1.id,
            created_by_id=actor_id,
            purpose="Оплата по счёту СЧ-2026-001 (аванс ЖК «Горизонт»)",
            status="confirmed",
        ),
        FinanceTransaction(
            tx_number="ПП-412",
            tx_type="income",
            tx_date=today - timedelta(days=19),
            amount=1800000,
            category="Аванс по договору",
            counterparty_name=p2.client_name,
            counterparty_inn=p2.client_record.inn if p2.client_record else "",
            client_id=ct2.client_id,
            project_id=p2.id,
            invoice_id=inv3.id,
            contract_id=ct2.id,
            created_by_id=actor_id,
            purpose="Оплата по счёту СЧ-2026-003 (Невский Пассаж)",
            status="confirmed",
        ),
        FinanceTransaction(
            tx_number="ПП-428",
            tx_type="income",
            tx_date=today - timedelta(days=13),
            amount=1200000,
            category="Оплата по договору",
            counterparty_name=p3.client_name,
            client_id=ct3.client_id,
            project_id=p3.id,
            invoice_id=inv5.id,
            contract_id=ct3.id,
            created_by_id=actor_id,
            purpose="Оплата по счёту СЧ-2026-005 (Барвиха Хиллс)",
            status="confirmed",
        ),
        FinanceTransaction(
            tx_number="ПП-441",
            tx_type="income",
            tx_date=today - timedelta(days=3),
            amount=450000,
            category="Оплата по договору",
            counterparty_name=p2.client_name,
            counterparty_inn=p2.client_record.inn if p2.client_record else "",
            client_id=ct2.client_id,
            project_id=p2.id,
            invoice_id=inv4.id,
            contract_id=ct2.id,
            created_by_id=actor_id,
            purpose="Частичная оплата по счёту СЧ-2026-004 (стадия РД)",
            status="confirmed",
        ),
        FinanceTransaction(
            tx_number="РС-108",
            tx_type="expense",
            tx_date=today - timedelta(days=15),
            amount=380000,
            category="Субподряд (инженерия/визуализация)",
            counterparty_name="ООО «ГеоТехПроект»",
            counterparty_inn="7708451290",
            project_id=p1.id,
            created_by_id=actor_id,
            purpose="Расчёт инсоляции, КЕО и инженерные изыскания для ЖК «Горизонт»",
            status="confirmed",
        ),
        FinanceTransaction(
            tx_number="РС-114",
            tx_type="expense",
            tx_date=today - timedelta(days=9),
            amount=420000,
            category="Субподряд (инженерия/визуализация)",
            counterparty_name="Студия «BIM-Инжиниринг»",
            counterparty_inn="7814901233",
            project_id=p2.id,
            created_by_id=actor_id,
            purpose="Разработка разделов ОВиК и обследование несущих конструкций",
            status="confirmed",
        ),
        FinanceTransaction(
            tx_number="РС-119",
            tx_type="expense",
            tx_date=today - timedelta(days=4),
            amount=165000,
            category="Софт / Лицензии (BIM)",
            counterparty_name="ООО «САПР-Софт»",
            counterparty_inn="7719881022",
            project_id=None,
            created_by_id=actor_id,
            purpose="Продление подписок Autodesk Revit и облачного рендер-кластера",
            status="confirmed",
        ),
        FinanceTransaction(
            tx_number="РС-122",
            tx_type="expense",
            tx_date=today - timedelta(days=2),
            amount=210000,
            category="Субподряд (инженерия/визуализация)",
            counterparty_name="ИП Воронцов Д.А. (Дендрология)",
            counterparty_inn="502481920134",
            project_id=p3.id,
            created_by_id=actor_id,
            purpose="Топосъёмка, дендроплан и подбор посадочного материала",
            status="confirmed",
        ),
    ]
    db.session.add_all(txs)

    acts = [
        FinanceAct(
            number="АКТ-2026-001",
            act_date=today - timedelta(days=8),
            title="Акт сдачи-приёмки: Анализ ГПЗУ и предпроектная концепция ЖК «Горизонт»",
            client_id=ct1.client_id,
            project_id=p1.id,
            contract_id=ct1.id,
            invoice_id=inv1.id,
            amount=1940000,
            vat_rate=20.0,
            status="signed",
        ),
        FinanceAct(
            number="АКТ-2026-002",
            act_date=today - timedelta(days=2),
            title="Акт КС-2: Обмерные чертежи и раздел КР бутик-отеля «Невский Пассаж»",
            client_id=ct2.client_id,
            project_id=p2.id,
            contract_id=ct2.id,
            invoice_id=inv3.id,
            amount=1800000,
            vat_rate=20.0,
            status="sent",
        ),
    ]
    db.session.add_all(acts)
    db.session.commit()
