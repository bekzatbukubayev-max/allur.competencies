"""Демо-данные: структура, должности, иерархия компетенций, матрица, сотрудники, тесты, вехи, заявки.

    python manage.py seed_demo            # только в пустую базу
    python manage.py seed_demo --force    # очистить предметные данные и загрузить заново
"""
import random
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.http import QueryDict
from django.utils import timezone

from apps.assistant.models import AIDraft
from apps.core.models import Department, Position, Role, User
from apps.matrix import services
from apps.matrix.models import (
    Competency,
    CompetencyLevel,
    EmployeeCompetency,
    Escalation,
    LevelChange,
    MaterialProgress,
    Milestone,
    PromotionRequest,
    Requirement,
    Source,
)
from apps.testing import services as test_services
from apps.testing.models import Test

PASSWORD = "demo12345"

COMPETENCIES = {
    "Ядро": {
        "resp": ("Ответственность и вовлечённость", [
            "Выполняет поручения в срок при контроле руководителя.",
            "Самостоятельно доводит задачи до результата, сообщает о рисках заранее.",
            "Берёт ответственность за результат участка, предлагает улучшения.",
            "Формирует культуру ответственности, является примером для подразделения.",
        ]),
        "client": ("Ориентация на клиента", [
            "Вежливо принимает запрос клиента или коллеги и передаёт его по процессу.",
            "Выясняет потребность вопросами, решает в своей зоне, называет срок и держит его.",
            "Решает нестандартные запросы, подключая смежные службы; удовлетворённость в его зоне выше средней по подразделению.",
            "Меняет процесс по обратной связи клиентов; число жалоб в подразделении снижается.",
        ]),
        "team": ("Командная работа", [
            "Взаимодействует с коллегами по запросу, соблюдает договорённости.",
            "Активно помогает коллегам, делится информацией без напоминаний.",
            "Налаживает взаимодействие между подразделениями, снимает конфликты.",
            "Выстраивает кросс-функциональные команды под задачи компании.",
        ]),
    },
    "Лидерство": {
        "plan": ("Планирование и организация работы", [
            "Планирует свой рабочий день и задачи на неделю.",
            "Планирует работу группы, распределяет задачи и ресурсы.",
            "Строит планы подразделения на квартал с учётом рисков.",
            "Формирует стратегические планы направления и увязывает их с целями компании.",
        ]),
        "develop": ("Развитие подчинённых", [
            "Даёт обратную связь по итогам работы.",
            "Регулярно проводит развивающие беседы, ставит цели развития.",
            "Системно развивает кадровый резерв, наставляет руководителей.",
            "Создаёт систему развития и преемственности в направлении.",
        ]),
        "decide": ("Принятие решений", [
            "Принимает решения в рамках инструкций.",
            "Самостоятельно принимает решения в типовых ситуациях, оценивая последствия.",
            "Принимает решения в условиях неопределённости, берёт ответственность.",
            "Принимает стратегические решения, влияющие на компанию.",
        ]),
    },
    "Производство": {
        "lean": ("Бережливое производство (Lean)", [
            "Знает виды потерь, поддерживает 5S на рабочем месте.",
            "Применяет стандартизированную работу, участвует в кайдзен.",
            "Ведёт проекты улучшений, применяет VSM и SMED.",
            "Развивает производственную систему направления.",
        ]),
        "safety": ("Охрана труда и промбезопасность", [
            "Знает и соблюдает инструкции по ОТ на своём рабочем месте.",
            "Выявляет опасные условия и сообщает о них, применяет СИЗ без напоминаний.",
            "Проводит инструктажи, расследует инциденты, внедряет меры.",
            "Выстраивает систему управления ОТ и культуру безопасности.",
        ]),
        "docs": ("Чтение технической документации", [
            "Читает простые чертежи и технологические карты.",
            "Свободно работает с КД и ТД своего участка.",
            "Выявляет ошибки в документации, предлагает изменения.",
            "Разрабатывает и согласует техническую документацию.",
        ]),
        "weld": ("Сварочные технологии", [
            "Выполняет простые швы под контролем мастера.",
            "Самостоятельно выполняет швы по ТК, контролирует качество.",
            "Настраивает режимы для сложных соединений, обучает сварщиков.",
            "Разрабатывает технологию сварки, аттестует персонал.",
        ]),
    },
    "Качество": {
        "qc": ("Контроль качества и измерения", [
            "Выполняет измерения по инструкции.",
            "Самостоятельно проводит входной/операционный контроль.",
            "Разрабатывает планы контроля, проводит MSA.",
            "Строит систему контроля качества направления.",
        ]),
        "rca": ("Анализ причин несоответствий (8D)", [
            "Фиксирует несоответствия.",
            "Участвует в команде 8D, применяет «5 почему».",
            "Ведёт 8D-отчёты, применяет Исикаву и FMEA.",
            "Внедряет методологию решения проблем в компании.",
        ]),
    },
    "ИТ": {
        "python": ("Разработка на Python", [
            "Пишет простые скрипты, понимает синтаксис.",
            "Самостоятельно реализует задачи, пишет тесты.",
            "Проектирует модули, проводит код-ревью, оптимизирует.",
            "Определяет архитектуру и стандарты разработки.",
        ]),
        "sql": ("SQL и базы данных", [
            "Пишет простые SELECT-запросы.",
            "Пишет запросы с JOIN и агрегатами, проектирует таблицы.",
            "Оптимизирует запросы, проектирует схемы, работает с индексами.",
            "Отвечает за архитектуру данных и производительность СУБД.",
        ]),
        "devops": ("DevOps и CI/CD", [
            "Понимает процесс сборки и деплоя.",
            "Настраивает пайплайны CI для своих проектов.",
            "Строит инфраструктуру как код, мониторинг, контейнеризацию.",
            "Определяет платформу и практики эксплуатации.",
        ]),
    },
}

# Код, описание, «Зачем Allur», показатели, решения, факт для уровня 3, факт для уровня 4
MATERIAL = {
    "resp": ("C1", "Доводит взятые задачи до результата и отвечает за качество своей работы.",
             "Надёжность исполнения — основа производственного плана и сервиса Allur.",
             "Выполнение плана в срок; доля задач, закрытых без эскалаций.",
             "Найм, оценка и обратная связь, ИПР, кадровый резерв.",
             "2+ внедрённых за квартал предложения по улучшению участка.",
             "Подразделение выполняет план без эскалаций; отзывы коллег и руководителя."),
    "client": ("C2", "Выясняет и решает задачу внешнего или внутреннего клиента так, чтобы ему не пришлось обращаться повторно.",
               "Клиент и городская мобильность; единая компания Allur.",
               "Удовлетворённость клиентов продажами и сервисом (CSI); конверсия обращений в продажу; выполнение стандартов бренда в дилерской сети.",
               "Найм, оценка и обратная связь, ИПР и обучение.",
               "CSI или отзывы по сотруднику за квартал, 2 разобранных кейса.",
               "Изменённый процесс и динамика жалоб или CSI до и после."),
    "team": ("C3", "Работает на общий результат, а не только на свой участок.",
             "Сборка автомобиля — цепочка участков: результат зависит от взаимодействия.",
             "Время передачи задач между участками; число межцеховых конфликтов.",
             "Оценка и обратная связь, назначения в проектные команды.",
             "Межцеховая задача, решённая с его участием: протокол или отзыв.",
             "Кросс-функциональная команда, созданная под задачу, и её результат."),
    "plan": ("L1", "Превращает цели в выполнимый план и ресурсы.",
             "Ритмичность производства и загрузка мощностей.",
             "Выполнение графика; загрузка персонала и оборудования.",
             "Назначение на руководящие роли, кадровый резерв.",
             "Квартальный план подразделения с рисками и его выполнение.",
             "Стратегический план направления, увязанный с целями компании."),
    "develop": ("L2", "Растит людей: ставит цели развития и даёт обратную связь.",
                "Компании нужен собственный кадровый резерв под рост производства.",
                "Доля сотрудников с ИПР; закрытие вакансий изнутри; текучесть в первый год.",
                "Кадровый резерв, оценка руководителей, бонус.",
                "2+ наставляемых с подтверждённым ростом уровня или готовый преемник.",
                "Система преемственности направления, позиции закрыты изнутри."),
    "decide": ("L3", "Принимает решения вовремя и отвечает за последствия.",
               "Скорость реакции на отклонения в производстве и сервисе.",
               "Время принятия решения по отклонению; доля решений без повторной эскалации.",
               "Назначения, полномочия, кадровый резерв.",
               "2 решения в условиях неопределённости с разбором последствий.",
               "Стратегическое решение и его эффект на показатели компании."),
    "lean": ("F-PRD-1", "Видит потери и устраняет их в своём процессе.",
             "Производственная система Allur: меньше потерь — ниже себестоимость автомобиля.",
             "Кайдзен-предложения на сотрудника; потери времени на линии; аудит 5S.",
             "Оценка, премия за улучшения, ИПР.",
             "Проект улучшений с измеренным эффектом (VSM, SMED).",
             "Развитие производственной системы направления, эффект в цифрах."),
    "safety": ("F-PRD-2", "Работает безопасно сам и не допускает опасных действий вокруг.",
               "Ноль травм — безусловный приоритет на всех площадках.",
               "LTIFR; выявленные и устранённые опасные условия; результаты аудитов ОТ.",
               "Допуск к работам, аттестация, ИПР.",
               "Проведённые инструктажи и расследование инцидента с внедрёнными мерами.",
               "Система управления ОТ, снижение травматизма."),
    "docs": ("F-PRD-3", "Работает строго по технологической и конструкторской документации.",
             "Сборка строго по технологии бренда-партнёра.",
             "Брак из-за несоблюдения ТД; число принятых изменений в документации.",
             "Допуск к операциям, аттестация.",
             "Изменения в ТД, принятые по его замечаниям.",
             "Разработанная и согласованная документация."),
    "weld": ("F-PRD-4", "Выполняет сварные соединения кузова с требуемым качеством.",
             "Качество сварки кузова определяет безопасность автомобиля.",
             "Брак сварных соединений; результаты разрушающего контроля.",
             "Аттестация, разряд, допуск к ответственным швам.",
             "Настроенные режимы сложных соединений, обученные сварщики.",
             "Разработанная технология сварки, аттестация персонала."),
    "qc": ("F-QA-1", "Находит дефекты до того, как их увидит клиент.",
           "Качество — обещание Allur клиентам и брендам-партнёрам.",
           "Дефекты на единицу продукции (DPU); пропуск дефектов к клиенту.",
           "Допуск к контролю, аттестация, ИПР.",
           "План контроля и проведённый MSA.",
           "Система контроля качества направления."),
    "rca": ("F-QA-2", "Устраняет коренные причины несоответствий, а не симптомы.",
            "Каждая проблема решается один раз и навсегда.",
            "Срок закрытия 8D; повторяемость несоответствий.",
            "Оценка инженеров, ИПР.",
            "Закрытые 8D-отчёты с FMEA и подтверждённой эффективностью.",
            "Методология решения проблем, внедрённая в компании."),
    "python": ("F-IT-1", "Создаёт надёжный и поддерживаемый код.",
               "Цифровые сервисы для производства, продаж и клиентов.",
               "Срок поставки задач; дефекты в продакшене.",
               "Грейд, найм, ИПР.",
               "Спроектированный модуль и код-ревью коллег.",
               "Архитектурные решения и стандарты команды."),
    "sql": ("F-IT-2", "Работает с данными быстро и корректно.",
            "Данные о производстве и продажах — основа решений.",
            "Скорость отчётов; инциденты с данными.",
            "Грейд, ИПР.",
            "Оптимизированные запросы с измеренным ускорением.",
            "Архитектура данных компании."),
    "devops": ("F-IT-3", "Доставляет изменения в продакшен быстро и безопасно.",
               "Быстрая и надёжная доставка изменений.",
               "Частота релизов; время восстановления после сбоя.",
               "Грейд, дежурства, ИПР.",
               "Инфраструктура как код и мониторинг сервиса.",
               "Платформа эксплуатации и её практики."),
}

GRADES = {
    "gen_dir": "G7 (Топ-менеджмент)", "dir": "G6 (Директор направления)", "shop_head": "G5 (Руководитель подразделения)",
    "dev_lead": "G5 (Руководитель подразделения)", "master": "G4 (Руководитель группы)", "hrbp": "G4 (Эксперт)",
    "welder": "G3 (Опытный исполнитель / специалист)", "qa_eng": "G3 (Опытный исполнитель / специалист)",
    "dev": "G3 (Опытный исполнитель / специалист)", "operator": "G2 (Исполнитель)",
}
CAREER = {"operator": ["master"], "welder": ["master"], "master": ["shop_head"], "shop_head": ["dir"],
          "dev": ["dev_lead"], "dev_lead": ["dir"], "qa_eng": ["dir"], "hrbp": ["dir"]}

POSITIONS = {
    "gen_dir": ("Генеральный директор", "company", {"resp": 4, "team": 4, "client": 4, "plan": 4, "develop": 4, "decide": 4}),
    "dir": ("Директор направления", None, {"resp": 4, "team": 3, "client": 3, "plan": 4, "develop": 3, "decide": 4}),
    "shop_head": ("Начальник цеха", "prod", {"resp": 3, "team": 3, "plan": 3, "develop": 3, "decide": 3, "lean": 3, "safety": 4, "docs": 3}),
    "master": ("Мастер участка", "assembly", {"resp": 3, "team": 3, "plan": 2, "develop": 2, "lean": 3, "safety": 3, "docs": 3}),
    "operator": ("Оператор сборочной линии", "assembly", {"resp": 2, "team": 2, "lean": 2, "safety": 3, "docs": 2}),
    "welder": ("Сварщик", "welding", {"resp": 2, "team": 2, "safety": 3, "docs": 2, "weld": 3}),
    "qa_eng": ("Инженер ОТК", "otk", {"resp": 3, "team": 2, "client": 2, "qc": 3, "rca": 3, "docs": 3}),
    "dev": ("Python-разработчик", "dev", {"resp": 3, "team": 3, "python": 3, "sql": 2, "devops": 2}),
    "dev_lead": ("Руководитель разработки", "dev", {"resp": 3, "team": 3, "plan": 3, "develop": 3, "decide": 3, "python": 4, "sql": 3, "devops": 3}),
    "hrbp": ("HR-бизнес-партнёр", "hr", {"resp": 3, "team": 3, "client": 3, "develop": 3, "plan": 2}),
}

DEPARTMENTS = [
    # key, name, kind, parent
    ("company", "Компания (дирекция)", Department.Kind.COMPANY, None),
    ("prod", "Производство", Department.Kind.DIRECTION, "company"),
    ("assembly", "Цех сборки", Department.Kind.DEPARTMENT, "prod"),
    ("welding", "Цех сварки и окраски", Department.Kind.DEPARTMENT, "prod"),
    ("quality", "Качество", Department.Kind.DIRECTION, "company"),
    ("otk", "Отдел технического контроля", Department.Kind.DEPARTMENT, "quality"),
    ("it", "Информационные технологии", Department.Kind.DIRECTION, "company"),
    ("dev", "Отдел разработки", Department.Kind.DEPARTMENT, "it"),
    ("hr", "Персонал", Department.Kind.DIRECTION, "company"),
]

USERS = [
    # username, last, first, middle, role, dept, position, manager, heads
    ("admin", "Администратор", "Системы", "", Role.ADMIN, None, None, None, []),
    ("ceo", "Жумабаев", "Ерлан", "Маратович", Role.TOP, "company", "gen_dir", None, ["company"]),
    ("hr", "Ким", "Алина", "Сергеевна", Role.HR, "hr", "hrbp", "ceo", ["hr"]),
    ("prod_dir", "Сергеев", "Андрей", "Викторович", Role.HEAD, "prod", "dir", "ceo", ["prod"]),
    ("asm_head", "Ахметов", "Данияр", "Нурланович", Role.HEAD, "assembly", "shop_head", "prod_dir", ["assembly"]),
    ("weld_head", "Ли", "Виктор", "Петрович", Role.HEAD, "welding", "shop_head", "prod_dir", ["welding"]),
    ("master", "Иванов", "Павел", "Андреевич", Role.EMPLOYEE, "assembly", "master", "asm_head", []),
    ("op1", "Беков", "Руслан", "Каримович", Role.EMPLOYEE, "assembly", "operator", "master", []),
    ("op2", "Смирнова", "Ольга", "Игоревна", Role.EMPLOYEE, "assembly", "operator", "master", []),
    ("op3", "Токаев", "Нурлан", "Ерикович", Role.EMPLOYEE, "assembly", "operator", "master", []),
    ("op4", "Пак", "Денис", "Олегович", Role.EMPLOYEE, "assembly", "operator", "master", []),
    ("welder1", "Сатпаев", "Арман", "Болатович", Role.EMPLOYEE, "welding", "welder", "weld_head", []),
    ("welder2", "Кузнецов", "Илья", "Сергеевич", Role.EMPLOYEE, "welding", "welder", "weld_head", []),
    ("welder3", "Омаров", "Тимур", "Асланович", Role.EMPLOYEE, "welding", "welder", "weld_head", []),
    ("welder4", "Волков", "Максим", "Дмитриевич", Role.EMPLOYEE, "welding", "welder", "weld_head", []),
    ("qa_dir", "Нурланова", "Айгерим", "Каиратовна", Role.HEAD, "quality", "dir", "ceo", ["quality", "otk"]),
    ("qa1", "Морозова", "Елена", "Викторовна", Role.EMPLOYEE, "otk", "qa_eng", "qa_dir", []),
    ("qa2", "Исаев", "Канат", "Маратович", Role.EMPLOYEE, "otk", "qa_eng", "qa_dir", []),
    ("qa3", "Фёдоров", "Артём", "Павлович", Role.EMPLOYEE, "otk", "qa_eng", "qa_dir", []),
    ("it_dir", "Петров", "Игорь", "Николаевич", Role.HEAD, "it", "dir", "ceo", ["it"]),
    ("dev_lead", "Смагулов", "Арман", "Ержанович", Role.HEAD, "dev", "dev_lead", "it_dir", ["dev"]),
    ("dev1", "Абенов", "Ерлан", "Талгатович", Role.EMPLOYEE, "dev", "dev", "dev_lead", []),
    ("dev2", "Соколова", "Мария", "Андреевна", Role.EMPLOYEE, "dev", "dev", "dev_lead", []),
    ("dev3", "Жанибеков", "Алихан", "Серикович", Role.EMPLOYEE, "dev", "dev", "dev_lead", []),
]

TESTS = [
    {
        "title": "Охрана труда: подтверждение уровня 3", "comp": "safety", "level": 3, "pass": 70,
        "description": "Для операторов, сварщиков и мастеров: проведение инструктажей и реагирование на инциденты.",
        "questions": [
            {"text": "Сотрудник получил микротравму, но просит никому не сообщать. Ваши действия?", "kind": "single", "choices": [
                {"text": "Оказать помощь и зафиксировать случай по установленному порядку", "is_correct": True},
                {"text": "Не сообщать — травма незначительная", "is_correct": False},
                {"text": "Отправить сотрудника домой без оформления", "is_correct": False},
                {"text": "Сообщить только в конце месяца в отчёте", "is_correct": False}]},
            {"text": "Какие инструктажи по охране труда существуют?", "kind": "multiple", "choices": [
                {"text": "Вводный", "is_correct": True}, {"text": "Первичный на рабочем месте", "is_correct": True},
                {"text": "Целевой", "is_correct": True}, {"text": "Ежечасный", "is_correct": False}]},
            {"text": "На линии сработала аварийная остановка. Первое действие мастера?", "kind": "single", "choices": [
                {"text": "Перезапустить линию, чтобы не терять план", "is_correct": False},
                {"text": "Убедиться в безопасности людей и выяснить причину остановки", "is_correct": True},
                {"text": "Позвонить начальнику цеха и ждать", "is_correct": False}]},
            {"text": "Что относится к средствам индивидуальной защиты сварщика?", "kind": "multiple", "choices": [
                {"text": "Сварочная маска со светофильтром", "is_correct": True}, {"text": "Краги", "is_correct": True},
                {"text": "Синтетическая одежда", "is_correct": False}, {"text": "Огнестойкий костюм", "is_correct": True}]},
            {"text": "Как часто проводится повторный инструктаж для рабочих профессий?", "kind": "single", "choices": [
                {"text": "Не реже одного раза в 6 месяцев", "is_correct": True}, {"text": "Раз в 3 года", "is_correct": False},
                {"text": "Только при приёме на работу", "is_correct": False}]},
        ],
    },
    {
        "title": "Python: уровень 3 (продвинутый)", "comp": "python", "level": 3, "pass": 75,
        "description": "Проектирование модулей, производительность, код-ревью.",
        "questions": [
            {"text": "Что выведет `print([i * 2 for i in range(3) if i])`?", "kind": "single", "choices": [
                {"text": "[0, 2, 4]", "is_correct": False}, {"text": "[2, 4]", "is_correct": True}, {"text": "[1, 2]", "is_correct": False}]},
            {"text": "Какие конструкции помогают избежать утечек ресурсов?", "kind": "multiple", "choices": [
                {"text": "with / контекстные менеджеры", "is_correct": True}, {"text": "try/finally", "is_correct": True},
                {"text": "global-переменные", "is_correct": False}]},
            {"text": "Сервис медленно отдаёт список заказов из ORM. Какие шаги диагностики вы предпримете?", "kind": "text", "choices": []},
        ],
    },
    {
        "title": "Бережливое производство: основы", "comp": "lean", "level": 2, "pass": 70,
        "description": "Виды потерь, 5S, стандартизированная работа.",
        "questions": [
            {"text": "Что из перечисленного — потеря (муда)?", "kind": "multiple", "choices": [
                {"text": "Лишнее перемещение", "is_correct": True}, {"text": "Ожидание", "is_correct": True},
                {"text": "Добавление ценности для клиента", "is_correct": False}, {"text": "Перепроизводство", "is_correct": True}]},
            {"text": "Первый шаг 5S — это…", "kind": "single", "choices": [
                {"text": "Сортировка", "is_correct": True}, {"text": "Стандартизация", "is_correct": False}, {"text": "Совершенствование", "is_correct": False}]},
        ],
    },
]


class Command(BaseCommand):
    help = "Загрузить демо-данные для единой матрицы компетенций"

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Очистить данные и загрузить заново")

    def handle(self, *args, force=False, **opts):
        if User.objects.exists() and not force:
            raise CommandError("База не пуста. Используйте --force, чтобы очистить и загрузить демо-данные заново.")
        with transaction.atomic():
            if force:
                for model in (AIDraft, Escalation, PromotionRequest, Milestone, MaterialProgress, LevelChange, EmployeeCompetency, Test,
                              Requirement, CompetencyLevel):
                    model.objects.all().delete()
                Competency.objects.filter(parent__isnull=False).delete()
                Competency.objects.all().delete()
                User.objects.update(department=None, position=None, manager=None)
                Department.objects.update(head=None, parent=None)
                Department.objects.all().delete()
                Position.objects.all().delete()
                User.objects.all().delete()
            self._seed()
        services.recalc_escalations()
        if opts.get("verbosity", 1) >= 1:
            self.stdout.write(self.style.SUCCESS(
                f"Готово. Пользователи: {', '.join(u[0] for u in USERS)}. Пароль у всех: {PASSWORD}"
            ))

    def _seed(self):
        rnd = random.Random(7)
        today = timezone.localdate()

        comps = {}
        for ci, (cluster_name, items) in enumerate(COMPETENCIES.items()):
            cluster = Competency.objects.create(kind=Competency.Kind.CLUSTER, name=cluster_name, order=ci)
            for ki, (key, (name, levels)) in enumerate(items.items()):
                code, descr, why, indicators, decisions, ev3, ev4 = MATERIAL[key]
                c = Competency.objects.create(
                    kind=Competency.Kind.COMPETENCY, parent=cluster, name=name, order=ki, code=code,
                    description=descr, why=why, indicators=indicators, decisions=decisions,
                )
                evidence = {3: ev3, 4: ev4}
                CompetencyLevel.objects.bulk_create([
                    CompetencyLevel(competency=c, level=i + 1, description=d, evidence=evidence.get(i + 1, ""))
                    for i, d in enumerate(levels)
                ])
                comps[key] = c

        depts = {}
        for key, name, kind, parent in DEPARTMENTS:
            depts[key] = Department.objects.create(name=name, kind=kind, parent=depts.get(parent), order=len(depts))

        positions = {}
        for key, (name, dept, reqs) in POSITIONS.items():
            p = Position.objects.create(name=name, department=depts.get(dept), grade=GRADES.get(key, ""))
            for ck, lv in reqs.items():
                Requirement.objects.create(position=p, competency=comps[ck], required_level=lv,
                                           weight=2 if ck in ("safety", "weld", "python", "qc") else 1)
            positions[key] = (p, reqs)
        for key, nxt in CAREER.items():
            positions[key][0].next_positions.set([positions[n][0] for n in nxt])

        users = {}
        for username, last, first, middle, role, dept, pos, manager, heads in USERS:
            u = User(
                username=username, last_name=last, first_name=first,
                middle_name=middle, role=role, department=depts.get(dept),
                position=positions[pos][0] if pos else None, manager=users.get(manager),
                hired_at=today - timedelta(days=rnd.randint(120, 2500)),
                is_staff=role == Role.ADMIN, is_superuser=role == Role.ADMIN,
                email=f"{username}@example.com",
            )
            u.set_password(PASSWORD)
            u.save()
            users[username] = u
            for h in heads:
                depts[h].head = u
                depts[h].save()

        # Фактические уровни: вокруг требований, сварка «просела» по профильной компетенции
        hr = users["hr"]
        for username, *_rest in USERS:
            u = users[username]
            if not u.position_id:
                continue
            reqs = positions[[k for k, v in positions.items() if v[0].pk == u.position_id][0]][1]
            for ck, req in reqs.items():
                if u.role in (Role.TOP, Role.HEAD) or username == "hr":
                    lv = max(1, min(4, req + rnd.choice([-1, 0, 0, 0])))
                elif ck == "weld":
                    lv = max(1, req - rnd.choice([1, 1, 2]))
                else:
                    lv = max(0, min(4, req + rnd.choice([-2, -1, -1, 0, 0, 0, 1])))
                EmployeeCompetency.objects.create(
                    user=u, competency=comps[ck], level=lv, source=Source.IMPORT, confirmed_by=hr, confirmed_at=timezone.now(),
                )
                LevelChange.objects.create(user=u, competency=comps[ck], old_level=None, new_level=lv,
                                           source=Source.IMPORT, changed_by=hr, comment="Первичная оценка")
        # Самооценки: у большинства есть, у двоих оценка не завершена; несколько расхождений на 2+ уровня
        for ec in EmployeeCompetency.objects.select_related("user"):
            if ec.user.username in ("op4", "dev3"):
                continue
            ec.self_level = max(0, min(4, ec.level + rnd.choice([0, 0, 0, 1, 1, -1])))
            ec.save()
        for username, ck, self_lv in (("welder2", "weld", 3), ("op2", "lean", 4), ("qa2", "qc", 4)):
            ec = EmployeeCompetency.objects.get(user=users[username], competency=comps[ck])
            ec.self_level = self_lv
            if ec.level > self_lv - 2:
                ec.level = max(0, self_lv - 2)
            ec.save()

        # Тесты
        tests = {}
        for t in TESTS:
            test = Test.objects.create(
                title=t["title"], description=t["description"], competency=comps[t["comp"]], level=t["level"],
                pass_percent=t["pass"], is_published=True, author=hr,
            )
            test_services.save_questions(test, t["questions"])
            tests[t["comp"]] = test

        def take(username, comp_key, correct=True):
            test = tests[comp_key]
            attempt = test_services.start_attempt(test, users[username])
            qd = QueryDict(mutable=True)
            for q in test.questions.prefetch_related("choices"):
                if q.kind == "text":
                    qd[f"q_{q.id}"] = "Включу логирование SQL, проверю N+1 (select_related/prefetch_related), индексы и пагинацию."
                    continue
                for c in q.choices.all():
                    if c.is_correct == correct or (not correct and rnd.random() < 0.3):
                        qd.appendlist(f"q_{q.id}", str(c.id))
            test_services.submit_attempt(attempt, qd)
            return attempt

        # Оператор с уровнем ОТ ниже требуемого сдаёт тест -> автозаявка на +1
        ec = EmployeeCompetency.objects.get(user=users["op3"], competency=comps["safety"])
        ec.level = 2
        ec.save()
        take("op3", "safety", correct=True)
        take("op4", "safety", correct=False)
        take("welder1", "safety", correct=True)
        take("dev1", "python", correct=True)  # с открытым вопросом -> на проверку
        take("op2", "lean", correct=True)

        # Заявки OK/NOK
        for username, ck, ok, comment in (
            ("dev2", "python", True, "Подтверждаю: провела ревью модуля интеграции."),
            ("qa1", "rca", False, "Нужен самостоятельно проведённый 8D-отчёт."),
        ):
            u = users[username]
            ec = EmployeeCompetency.objects.get(user=u, competency=comps[ck])
            if ec.level >= 4:
                ec.level = 2
                ec.save()
            req = services.create_promotion(u, comps[ck], u, "Прошу повысить уровень: выполнил(а) проекты в течение полугода.")
            services.decide_promotion(req, req.approver, ok, comment)
        for username, ck in (("welder3", "weld"), ("qa2", "qc")):
            u = users[username]
            try:
                services.create_promotion(u, comps[ck], u, "Освоил(а) сложные операции, готов(а) подтвердить на практике.")
            except services.DomainError:
                pass

        # План развития (вехи) по модели 70/20/10
        P, S, F = Milestone.Activity.PRACTICE, Milestone.Activity.SOCIAL, Milestone.Activity.FORMAL
        done, work, plan = Milestone.Status.DONE, Milestone.Status.IN_PROGRESS, Milestone.Status.PLANNED
        for username, ck, act, title, weeks, evidence, due_days, status in (
            ("welder2", "weld", P, "Выполнить 20 швов по ТК без брака под контролем мастера", 6, "протокол визуально-измерительного контроля", -10, work),
            ("welder2", "weld", S, "Еженедельный разбор швов с наставником", 8, "8 протоколов разбора", 40, work),
            ("welder2", "weld", F, "Курс «Сварка тонкостенных конструкций»", 2, "сертификат курса", 30, plan),
            ("welder2", "safety", P, "Работать по чек-листу стандарта операции, в конце смены сверять с наставником", 4, "чек-листы за 4 недели без пропущенных шагов", 28, work),
            ("welder2", "safety", S, "Еженедельный разбор инцидентов и почти-инцидентов с мастером", 6, "6 протоколов разбора", 42, plan),
            ("welder2", "safety", F, "Обязательное обучение по охране труда", 1, "протокол проверки знаний", 14, done),
            ("welder2", "docs", P, "Подготовить 3 операции по ТК без замечаний ОТК", 6, "3 операции приняты ОТК с первого раза", 60, plan),
            ("welder2", "docs", F, "Тренинг «Чтение чертежей сварных узлов»", 2, "тест тренинга сдан", 21, plan),
            ("welder1", "weld", F, "Аттестация НАКС на сварку тонкостенных конструкций", 4, "удостоверение НАКС", 30, work),
            ("welder4", "weld", S, "Обучение у наставника — 40 часов", 6, "журнал наставника", 45, plan),
            ("op1", "lean", P, "Подать 2 кайдзен-предложения", 4, "2 принятых предложения", -20, done),
            ("op1", "lean", S, "Участвовать в кайдзен-сессии участка вместе с мастером", 4, "протокол сессии", 25, plan),
            ("op1", "safety", P, "Провести 2 поведенческих аудита безопасности на своём участке", 6, "2 листа аудита", 40, plan),
            ("op1", "safety", F, "Курс «Опасные факторы на сборочной линии»", 1, "сертификат", 14, plan),
            ("dev3", "devops", P, "Настроить CI для сервиса отчётности", 3, "пайплайн в репозитории", 21, plan),
            ("qa3", "rca", P, "Провести 8D по рекламации клиента", 8, "закрытый 8D-отчёт", 60, plan),
            ("master", "develop", S, "Подготовить преемника на позицию мастера", 16, "преемник подтвердил уровень 2 по планированию", 120, work),
        ):
            u = users[username]
            lv = EmployeeCompetency.objects.filter(user=u, competency=comps[ck]).first()
            Milestone.objects.create(
                user=u, title=title, competency=comps[ck], target_level=min(4, (lv.level if lv else 0) + 1),
                activity=act, weeks=weeks, evidence=evidence,
                due_date=today + timedelta(days=due_days), status=status, created_by=u.manager or hr,
                completed_at=timezone.now() if status == done else None,
            )
        for username, cks in (("welder2", ["weld", "safety"]), ("op1", ["lean"]), ("qa1", ["qc", "rca", "resp"])):
            for ck in cks:
                MaterialProgress.objects.create(user=users[username], competency=comps[ck])
