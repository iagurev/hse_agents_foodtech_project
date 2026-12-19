import json
import math
import re
from dataclasses import dataclass

from app.catalog.search.features import Language
from app.models import NormalizedProduct, UnitConversion

VERSION = "metro-labels-v2"
STATE_IDENTITY = re.compile(
    r"заморож|замороз|морожен|консерв|маринова|приготов|сушен|сушить|копчен|коптить|солен|солить"
)
UNITS = {"г": (1, "g"), "кг": (1000, "g"), "мл": (1, "ml"), "л": (1000, "ml"), "шт": (1, "pcs")}
QUANTITY = r"(\d+(?:[.,]\d+)?)\s*(кг|мл|шт\.?|г|л)"
FORWARD_PACK = re.compile(QUANTITY + r"\s*(?:[xх×*]\s*)?(\d+)\s*шт\.?", re.I)
REVERSE_PACK = re.compile(r"(?<!\d)(\d+)\s*[xх×*]\s*" + QUANTITY, re.I)
SINGLE_PACK = re.compile(QUANTITY + r"\s*$", re.I)
PREFIX_PACK = re.compile(r"^\s*" + QUANTITY + r"(?=\s)", re.I)
STATES = {
    "frozen": r"заморож|замороз|морожен|(?<!\w)с/м(?!\w)",
    "canned": r"консерв|маринован|в собственном соку|в томатном соке|в рассоле|в сиропе|в масле",
    "smoked": r"копчен|копчён",
    "dried": r"сушен|сушён|вялен|вялен|сухофрукт",
    "cooked": r"приготовлен(?!и)|жарен|запечен|варен(?:ый|ая|ое|ые|ого|ой|н|о\b)|грил|отварн|печен(?:ый|ая|ое|ые|ого|ой|н)|тушен|карамелиз",
    "salted": r"солен|солён|слабосол|малосол",
}
NONFOOD = re.compile(
    r"соль.*для ванн|для мытья|для уборки|для бритья|"
    r"для (?:кош|собак|котят|щен|питомц|животн)|\bкорм\b|\bнаполнитель\b.*(?:туалет|кош)|"
    r"(?:крем|маска|масло|бальзам|лосьон|сыворотка).*(?:лиц|волос|тела|рук|век|ног|кож)|"
    r"^(?:тарелк|кастрюл|сковород|сотейник|кружк|стакан|бокал|чашк|блюдо\b|"
    r"контейнер|банка\b|салфет|шампун|гель\b|мыло|средство\b|порошок\b|"
    r"бумага\b|полотен|щетка|щётка|зубн|губка|пакет\b|мешок\b|пленка|плёнка|"
    r"фольга|перчат|батарей|лампа|лампоч|свеча|швабра|ведро|таз\b|ролик|ручка\b|"
    r"карандаш|тетрадь|блокнот|скоросшив|нож\b|ножниц|вилка\b|ложка\b|"
    r"подгузник|прокладк|тампон|дезодорант|антиперспирант|освежител|"
    r"очистител|отбеливател|кондиционер|пятновыводител|расчес|бритв|станок\b)"
)
ALCOHOL = re.compile(
    r"^(?:вино|водка|виски|коньяк|бренди|ром\b|джин\b|текила|пиво|сидр|ликер|ликёр|шампанск)"
)
LEADING = {"сыр", "творожный", "гриб", "крупа", "орех", "филе", "мясо", "мука", "хлопья", "приправа"}
LEADING |= {"капуста", "зелень", "ядро"}
SPECIAL = {
    "Мука": ["мука пшеничная"],
    "Овсяные хлопья": ["хлопья овсяные", "геркулес"],
    "Гречневая крупа": ["крупа гречневая", "гречка"],
    "Манная крупа": ["крупа манная", "манка"],
    "Перловая крупа": ["крупа перловая"],
    "Кукурузная крупа": ["крупа кукурузная"],
    "Яйцо куриное": ["яйцо", "яйца"],
    "Куриная грудка": [
        "грудка куриная",
        "филе грудки куриное",
        "филе куриное",
        "филе грудки цыпленка-бройлера",
        "грудка цыпленка-бройлера",
    ],
    "Куриное бедро": ["бедро куриное", "бедро цыпленка-бройлера"],
    "Куриные крылья": ["крыло куриное", "крыло цыпленка-бройлера"],
    "Куриная голень": ["голень цыпленка-бройлера"],
    "Куриная печень": ["печень цыпленка-бройлера"],
    "Куриная печень замороженная": ["печень цыпленка-бройлера"],
    "Помидор": ["томат", "томаты"],
    "Масло растительное рафинированное": ["масло подсолнечное рафинированное"],
    "Филе индейки": ["филе грудки индейки"],
    "Шампиньоны": ["шампиньон"],
    "Болгарский перец": ["перец сладкий"],
    "Болгарский перец замороженный": ["перец сладкий"],
    "Говядина": ["вырезка говяжья", "лопатка говяжья", "мякоть говяжья", "гуляш говяжий"],
    "Баранина замороженная": ["лопатка баранья", "мякоть баранья"],
    "Масло топленое": ["масло гхи", "масло топленое"],
    "Сгущенное молоко": ["молоко сгущенное", "сгущенка"],
    "Сахар": ["сахар песок", "сахар белый", "сахар рафинад"],
    "Мука безглютеновая смесь": ["смесь безглютеновая", "мука универсальная без глютена"],
    "Курица": ["тушка курицы", "тушка цыпленка-бройлера"],
    "Тыквенные семечки": ["семена тыквы", "семена тыквенные"],
    "Макароны": ["макаронные изделия", "спагетти", "пенне", "фузилли", "фарфалле", "вермишель"],
    "Мед": ["мед", "мёд"],
    "Капуста белокочанная": ["капуста белая"],
    "Томаты консервированные": ["томаты в собственном соку", "томаты консервированные"],
    "Кофе растворимый": ["кофе сублимированный"],
    "Лавровый лист сушеный": ["лист лавровый"],
    "Чернослив": ["чернослив"],
    "Изюм сушеный": ["изюм"],
    "Курага сушеная": ["курага"],
    "Грюйер": ["грюйер", "le gruyere"],
    "Пармезан": ["пармезан", "пармеджано"],
    "Моцарелла": ["моцарелла", "моцарелла в воде"],
    "Сок лимонный": ["сок лимона"],
    "Помидор сушеный": ["томаты вяленые", "томаты сушеные"],
    "Помидор консервированный": ["помидоры консервированные"],
    "Топинамбурный сироп": ["сироп топинамбура"],
    "Сельдерей стеблевой": ["сельдерей черешковый", "стебель сельдерея"],
    "Халуми": ["халлуми", "халумис", "halloumi"],
    "Тофу": ["продукт соевый тофу"],
    "Тортилья": ["тортильи", "лепешка тортилья"],
    "Кале": ["кейл"],
    "Кокосовый йогурт": ["десерт кокосовый с йогуртовой закваской"],
    "Салат морковный по-корейски приготовленный": ["морковь по-корейски"],
    "Картофель запеченный приготовленный": ["картофель гриль"],
    "Курица гриль приготовленная": ["филе куриное гриль"],
    "Эдамаме замороженное": ["эдамамэ", "соевые бобы эдамаме"],
    "Мексиканская смесь замороженная": ["смесь овощная мексиканская"],
    "Начос": ["чипсы кукурузные начос"],
    "Бриошь": ["хлеб тостовый бриошь", "булочка бриошь"],
    "Удон": ["лапша удон", "лапша пшеничная удон"],
    "Икра красная соленая": ["икра горбуши", "икра кеты", "икра кижуча", "икра нерки", "икра лососевая"],
}
# Группы, у которых вид сырья должен явно совпасть; общая строка не поглощает разновидности.
VARIANTS = {
    "молоко": r"сгущ|коз|овеч|кокос|соев|миндаль|овсян|рисов|раститель|безлактоз|сухое|сухой|топлен|топлён",
    "сахар": r"заменител|сахарозамен|ванил|коричнев|кокос|пудра|пудры",
    "мука": r"миндаль|рисов|кукуруз|ржан|овсян|гречнев|кокос|нутов|льнян|безглютен",
    "соль": r"ванн|посудомо|нитрит|смесь|приправ|пряност|травами",
    "яйцо": r"перепел|страус|меланж|белок|сухой",
    "вода": r"мицелляр|туалетн|парфюм|розов|кокос|минераль|(?<!не)газирован",
    "йогурт": r"питьев|кокос|раститель|безлактоз|клубник|персик|вишн|черник|манго|наполнител",
    "творог": r"коз|безлактоз|десерт|масса|сырок|начинк",
    "шампиньон": r"маринован|консерв|заморож|резаные в|гриль",
}
CHEESES = {
    "Маскарпоне",
    "Моцарелла",
    "Пармезан",
    "Гауда",
    "Грюйер",
    "Чеддер",
    "Бри",
    "Камамбер",
    "Рикотта",
    "Фета",
    "Брынза",
    "Сулугуни",
    "Буррата",
    "Халуми",
    "Страчателла",
}
UNCONFIRMED = re.compile(
    r"напиток.*витамин|пюре\b|\bначинк|\bфарширован|\bсалат\b.*(?:морков|капуст|огур)|\bнабор\b"
)
NONFOOD_HEAD = re.compile(
    r"^(?:набор.*(?:игр|шар|тарел|нож|бокал|круж|свеч|новогод|полотен|посуд|мисок)|"
    r"комплект|салатник|подушк|папка|колгот|сумка|журнал|шар\b|украшен|фигур|"
    r"тапоч|стиральн|нос[ок]|ежедневник|форма\b|корзин|насадк|электрогирлянд|"
    r"подвеск|плед|клей|кукла|трусы|краска|лента|пластилин|рюкзак|простын|"
    r"дневник|пена|елочн|подарочн|игрушк|ель\b|книга|чемодан|лак\b|свечи|"
    r"гирлянд|вентилятор|обложк|чайная пара|бутылк|конструктор|стул|пазл|"
    r"блендер|удобрен|туалетн|ящик|термос|блок\b|ковер|коврик|скатерт|"
    r"одеял|покрывал|занавес|штора|горшок|кашпо|земля|грунт|посуда|"
    r"щипцы|лопатк|половник|поднос|сито|терка|тёрка|сахарниц|солонк|"
    r"ваза|миска|пепельниц|пепельниц|сигарет|табак|зажигал|калькул|"
    r"булавк|скрепк|скоб|степлер|файл|папирос|пищев.*пленк|резинк|"
    r"корректор|картридж|тушь|помад|парфюм|спрей|масло моторн|антифриз|"
    r"ароматизатор автомоб|семена (?:тимирязев|артикул)|аккумулятор)"
)
FOOD_HEAD = re.compile(
    r"^(?:напиток|нектар|сок\b|энергетическ|холодн.*чай|тоник|квас|"
    r"смесь.*(?:овощ|орех|семян|молоч|кисломолоч|выпечк)|салат|"
    r"семена.*(?:чиа|льна|кунжут|тыкв|подсолнеч)|шоколад|приправа|тушка|"
    r"стейк|кулич|капуста|лосось|филе|грудка|ягодн|голень|шейка|"
    r"биойогурт|крыло|фарш|ассорти.*(?:печень|ваф|фрукт)|"
    r"масло (?:подсолнеч|оливков|рапсов|льнян|кокосов|раститель)|"
    r"полуфабрикат|булоч|пирож|снэк|снек|сдоба|сухая смесь|консерв|"
    r"приправа|горбуша|скумбрия|сельдь|рыба|судак|форель|семга|семга|"
    r"мидии|кревет|кальмар|морской|картоф|помидор|томат|перец|огур|"
    r"свекл|морков|редис|редька|руккол|рукол|брокколи|петруш|укроп|"
    r"манго|папай|помело|финик|фундук|кешью|миндаль|арахис|"
    r"молок|сливк|паста|макарон|крупа|рис\b|пшено|сахар|кофе|чай\b|"
    r"продукт (?:творож|молоч|сметан|сыр|белково)|крем.*(?:взбит|сливоч|кондитер))"
)
REVIEW_NAMES = {
    "Батончик",
    "Биолакт",
    "Биточки",
    "Булочка замороженная",
    "Бургер",
    "Желе",
    "Паста",
    "Суп",
    "Цикорий",
    "Роллы",
    "Колбаса",
    "Сыр",
    "Соус",
    "Фасоль красная",
    "Пельмени",
    "Рулет",
    "Свинина",
    "Чай",
}
NONFOOD_MORE = re.compile(
    r"^(?:чайник|доска|подставк|записн|короб|текстовыдел|пылесос|букет|маска|"
    r"сушилка|смартфон|гриль\b|молочко для|таблетки.*(?:посуд|стирк)|линейк|"
    r"крышк|гастроемк|ручки|маркер|пенка|фильтр|альбом|шлепан|скетчбук|игров|"
    r"капсулы.*(?:посуд|стирк)|машина|обувь|фоторам|подслед|бумажн|жидкость|"
    r"пододеяльник|холодильник|наклей|баллон|матрас|губки|кабель|электрическ|"
    r"чехол|ополаскив|коннектор|диск\b|ковш|робот|френч|салют|зимние|боксер|"
    r"столовый набор|ланч-бокс|кронштейн|мясорубк|еженедель|бассейн|игра\b|"
    r"закладк|ластик|рукавиц|стопка|стол\b|прихватк|решетк|наволоч|тряпк|"
    r"флэш|мобильн|вытяжк|планшет|разморажив|полироль|пилка|бусы|кисти|"
    r"аппарат|органайзер|батарея|конвектор|открытка|сидушка|тележк|кресло|"
    r"пистолет|помпа|парогенератор|фасовочн|тесто для лепки|тонер|специальное чистящее|"
    r"подсвечник|шоубокс|мельница\b|отверт|набор для чая|набор.*(?:инструмент|столов|кастрюл|фарфор|игруш|новогод|полотен|космет|ложек|вилок))"
)
FOOD_MORE = re.compile(
    r"^(?:каша|мини-пицц|леденц|слойка|окорок|бедро|мясо|грудинк|бульон|"
    r"дыня|ребрыш|сельдер|уксус|устриц|карп|шея|ассорти|сервелат|готовый завтрак|"
    r"отруб|пюре|цыплен|абрикос|бастурм|хрен|спарж|черешн|карбонад|сливы|"
    r"корейк|барабуль|лук\b|желудок|горошек|маракуй|часть.*говяж|блины|"
    r"десерт|завтрак|лимонад|вафельн|топпинг|окороч|котлетное|брусник|черемш|"
    r"патиссон|треска|купат|хлопья|масло.*(?:пищев|облепих|виноград)|"
    r"продукт.*(?:биокефир|молоч|йогурт))"
)


@dataclass(frozen=True)
class Label:
    """Разметка карточки и основание принятого соответствия."""

    category: str
    status: str
    product_id: str | None
    reason: str
    candidates: tuple[str, ...] = ()


def reviewed_label(
    raw: dict, label: Label, products: dict[str, NormalizedProduct], decision: dict | None
) -> Label:
    """Применяет ручную связь только к неизменившимся проверенным фактам.

    :param raw: Исходная карточка METRO
    :param label: Результат автоматической разметки
    :param products: Действующий общий справочник
    :param decision: Версионируемое ручное подтверждение либо None
    :return: Проверенная ручная или исходная автоматическая связь
    """
    if decision is None:
        return label
    facts = raw.get("display_facts") or {}
    if (
        decision["expected_title"] != raw["title"]
        or decision["source_url"] != raw["source_url"]
        or decision["product_id"] not in products
        or not decision["reason"]
        or label.category in {"nonfood", "pet", "alcohol"}
        or (
            "expected_composition" in decision
            and decision["expected_composition"] != facts.get("composition")
        )
        or not set(decision.get("expected_attributes", [])) <= set(facts.get("attributes", []))
        or not set(decision.get("expected_categories", [])) <= set(facts.get("categories", []))
    ):
        raise ValueError("Ручное подтверждение METRO требует повторной проверки: " + raw["sku"])
    return Label("food", "accepted", decision["product_id"], "Ручная проверка: " + decision["reason"])


def package(title: str) -> tuple[float | None, str | None, str]:
    """Нормализует однозначную полную упаковку без предположений о весовой продаже.

    :param title: Исходное название
    :return: Полное количество, единица и основание
    """
    if re.search(r"~|≈|весов|на вес", title, re.I):
        return None, None, "Весовая продажа или приблизительная масса: единица цены не подтверждена"
    for range_unit in re.findall(r"\d(?:[.,]\d+)?\s*[-–—]\s*\d+(?:[.,]\d+)?\s*(кг|мл|шт|г|л)\b", title, re.I):
        final = SINGLE_PACK.search(title)
        if final and UNITS[final[2].lower().rstrip(".")][1] != UNITS[range_unit.lower()][1]:
            continue
        return None, None, "Диапазон количества: точная фасовка не подтверждена"
    if matches := list(FORWARD_PACK.finditer(title)):
        match = matches[-1]
        amount, unit, count = match.groups()
    elif matches := list(REVERSE_PACK.finditer(title)):
        match = matches[-1]
        count, amount, unit = match.groups()
    elif match := SINGLE_PACK.search(title) or PREFIX_PACK.search(title):
        amount, unit = match.groups()
        count = "1"
        factor, normalized = UNITS[unit.lower().rstrip(".")]
        selected = float(amount.replace(",", ".")) * factor
        for value, other_unit in re.findall(QUANTITY + r"(?=\W|$)", title, re.I):
            other_factor, other_normalized = UNITS[other_unit.lower().rstrip(".")]
            if other_normalized == normalized and not math.isclose(
                float(value.replace(",", ".")) * other_factor, selected
            ):
                return None, None, "Противоречат явные количества в названии"
    else:
        return None, None, "Нет однозначной фасовки в исходных данных"
    factor, normalized = UNITS[unit.lower().rstrip(".")]
    total = float(amount.replace(",", ".")) * int(count) * factor
    if not math.isfinite(total) or total <= 0:
        return None, None, "Некорректная фасовка"
    final = SINGLE_PACK.search(title)
    if final and final.start() >= match.end() and int(count) > 1:
        value, final_unit = final.groups()
        final_factor, final_normalized = UNITS[final_unit.lower().rstrip(".")]
        if final_normalized == normalized and not math.isclose(
            float(value.replace(",", ".")) * final_factor, total
        ):
            return None, None, "Противоречат полная масса и размер мультиупаковки"
    return total, normalized, "Полная упаковка из названия: " + match.group(0)


def metro_quantity(raw: dict) -> dict:
    """Нормализует упаковку либо подтверждённую основную цену за кг/л.

    :param raw: Карточка с необязательными фактами HTML основного товара
    :return: Поля количества и основания для ProductMatch
    """
    amount, unit, basis = package(raw["title"])
    if (raw.get("display_facts") or {}).get("quantity_conflict"):
        return {
            "package_amount": None,
            "package_unit": None,
            "package_basis": "Противоречат источники единицы основной цены METRO",
            "sale_unit": None,
        }
    price = (raw.get("display_facts") or {}).get("price_unit")
    sale_unit = None
    if price and price.get("currency") == "RUB" and raw.get("price_kopecks") is not None:
        from decimal import Decimal, InvalidOperation

        try:
            same_price = Decimal(str(price.get("price"))) * 100 == raw["price_kopecks"]
        except InvalidOperation:
            same_price = False
        if same_price and price.get("unit") in {"кг", "л"}:
            sale_unit = {"кг": "kg", "л": "l"}[price["unit"]]
            amount, unit = 1000, {"kg": "g", "l": "ml"}[sale_unit]
            basis = "Основная цена карточки METRO за " + price["unit"] + ": " + price["text"]
    return {"package_amount": amount, "package_unit": unit, "package_basis": basis, "sale_unit": sale_unit}


def metro_raw(row: dict, document: dict | None = None) -> dict:
    """Преобразует сохранённый результат парсера в сырой вход подготовки.

    :param row: Строка assortment
    :param document: Сохранённые первичные факты
    :return: Карточка с исходным JSON-LD и основанием единицы цены
    """
    result = {
        k: row[k]
        for k in (
            "sku",
            "title",
            "brand",
            "price_kopecks",
            "availability",
            "package_amount",
            "package_unit",
            "source_url",
            "observed_at",
        )
    }
    if document:
        result |= {
            "product_json": json.loads(document["raw_json"]),
            "display_facts": json.loads(document["display_json"]),
            "source_context": json.loads(document["context"]),
        }
    return result


def apply_unit_conversions(products: dict[str, NormalizedProduct], rows: list[dict]) -> set[str]:
    """Дополняет только явно заданные пересчёты с источником и пометкой оценки.

    :param products: Общий справочник, изменяемый в памяти подготовки
    :param rows: Версионируемые подтверждённые справочные коэффициенты
    :return: ID продуктов с дополненным полем conversions
    """
    seen = set()
    changed = set()
    for row in rows:
        pid, unit = row["product_id"], row["from_unit"]
        if (
            pid not in products
            or products[pid].unit != row["expected_unit"]
            or unit == products[pid].unit
            or unit not in {"g", "ml", "pcs"}
            or (pid, unit) in seen
        ):
            raise ValueError("Некорректная цель справочного пересчёта")
        seen.add((pid, unit))
        conversion = UnitConversion.model_validate(row["conversion"])
        if not conversion.source_url.startswith("https://") or not conversion.note:
            raise ValueError("Не указан источник и область применения пересчёта")
        old = products[pid].conversions.get(unit)
        if old is not None and old != conversion:
            raise ValueError("Нельзя молча заменить принятый пересчёт единиц")
        products[pid].conversions[unit] = conversion
        changed.add(pid)
    return changed


class Labeler:
    """Сопоставляет явные виды продуктов, отделяя сомнительное от принятого."""

    def __init__(self, products: dict[str, NormalizedProduct]) -> None:
        self.language = Language()
        self.products = products
        self.names = {p.name.casefold().replace("ё", "е") for p in products.values()}
        self.entries = []
        for pid, product in products.items():
            aliases = [product.name, *SPECIAL.get(product.name, [])]
            for alias in aliases:
                words = self.words(alias)
                state = self.states(product.name)
                # Состояние проверяется отдельно, кроме устойчивых названий сухофруктов и лавра.
                identity = [w for w in words if not STATE_IDENTITY.search(w) or product.name == "Мороженое"]
                if identity:
                    self.entries.append((pid, identity, state, product.name))

    def words(self, value: str) -> list[str]:
        """Возвращает леммы русского наименования.

        :param value: Название или алиас
        :return: Нормализованные слова
        """
        return [{"отварный": "вареный"}.get(word, word) for word in self.language.words(value)]

    @staticmethod
    def states(title: str) -> set[str]:
        """Выделяет существенные состояния сырья.

        :param title: Наименование
        :return: Явно названные состояния
        """
        text = title.lower().replace("ё", "е")
        text = re.sub(r"для\s+(?:жарки|гриля|запекания|варки)", "", text)
        result = {key for key, pattern in STATES.items() if re.search(pattern, text)}
        if re.search(r"(?<!\w)ж/с(?!\w)", text):
            result |= {"cooked", "salted"}
        if re.search(r"(?<!\w)(?:х/к|г/к|к/в)(?!\w)", text):
            result.add("smoked")
        if re.search(r"(?<!\w)к/в(?!\w)", text):
            result.add("cooked")
        if re.search(r"(?<!\w)с/с(?!\w)", text):
            result.add("salted")
        return result

    def label(self, title: str, brand: str | None = None, facts: dict | None = None) -> Label:
        """Размечает карточку по виду продукта, контексту и состоянию.

        :param title: Исходное название SKU
        :param brand: Бренд для удаления из смыслового названия
        :param facts: Категории и характеристики основной карточки METRO
        :return: Принятая связь либо явная причина отсутствия связи
        """
        text = title.casefold().replace("ё", "е")
        if brand and brand.casefold().replace("ё", "е") not in self.names:
            text = text.replace(brand.casefold().replace("ё", "е"), " ").strip()
        text = re.sub(r"^(?:metro chef|metro|aro|fine life|rioba)\s+", "", text).strip()
        text = re.sub(r"^\d+(?:[.,]\d+)?\s*(?:кг|мл|шт|г|л)\s*", "", text)
        context = re.sub(r"^[^а-я]+", "", text)
        seed_brand = brand and brand.casefold() in {"артикул", "тимирязевский питомник", "гавриш", "аэлита"}
        if re.search(r"\b(?:корм|лакомство)\b.*(?:кош|собак|котят|щен)", context):
            return Label("pet", "excluded", None, "Корм или лакомство для животных")
        meat_shoulder = bool(re.match(r"лопатка\b.*(?:свин|говяж|баран)", context))
        if (
            NONFOOD.search(context)
            or (NONFOOD_HEAD.search(context) and not meat_shoulder)
            or NONFOOD_MORE.search(context)
            or seed_brand
        ):
            category = "pet" if re.search(r"кош|собак|котят|щен|питомц|корм", text) else "nonfood"
            return Label(category, "excluded", None, "Явный непищевой или зоотовар в названии")
        if (
            ALCOHOL.search(context)
            or re.match(r"^(?:пивной|настойка|бальзам\s+бугульма|медовуха)", context)
            or re.match(r"бальзам\s+бугульма", title.casefold())
        ):
            return Label(
                "alcohol", "excluded", None, "Алкогольная категория, не ингредиент текущего каталога"
            )
        words = self.words(text)
        if not words:
            return Label("unknown", "needs_review", None, "Нет русского вида продукта в названии")
        tokens = set(words)
        state_context = ""
        category_context = ""
        kind_context = ""
        lactose_free = False
        if facts:
            state_context = " ".join(
                [
                    a
                    for a in facts.get("attributes", [])
                    if re.match(r"^(?:Тип|Вид|Обработка|Состояние|Способ обработки)\b", a)
                ]
            )
            category_context = " ".join(
                c
                for c in facts.get("categories", [])
                if not re.search(r",|\bи\b|\bили\b|консервация", c, re.I)
            )
            kind_context = " ".join(
                a.lower().replace("ё", "е")
                for a in facts.get("attributes", [])
                if re.match(r"^(?:Тип|Вид)\b", a)
            )
            lactose_free = any(
                re.fullmatch(r"Без лактозы\s+Да", a, re.I) for a in facts.get("attributes", [])
            )
        explicit_states = self.states(text)
        context_states = self.states(state_context)
        category_states = self.states(category_context)
        if (
            re.search(r"охлажден|свеж", text)
            and "frozen" in context_states | category_states
            and "frozen" not in explicit_states
        ):
            return Label(
                "food", "needs_review", None, "Название и категория противоречат по состоянию заморозки"
            )
        states = explicit_states | context_states | (category_states if not explicit_states else set())
        matches = {}
        potential = set()
        for pid, identity, required, name in self.entries:
            if not set(identity) <= tokens:
                continue
            positions = [words.index(w) for w in identity]
            first = min(positions)
            leading = LEADING | {"сербский", "болгарский", "российский"}
            if name in {"Тофу", "Тофу копченый"}:
                leading |= {"продукт", "соевый", "растительный"}
            explicit_cheese_sort = (
                name in CHEESES
                and words[0] == "сыр"
                and any(
                    a.startswith("Сорт ") and self.words(a[5:]) == identity
                    for a in (facts or {}).get("attributes", [])
                )
            )
            if first > 4 or (
                not explicit_cheese_sort
                and (
                    first > 3 or any(w not in leading and not STATE_IDENTITY.search(w) for w in words[:first])
                )
            ):
                continue
            if max(positions) - first > len(identity) + 2:
                continue
            potential.add(pid)
            if UNCONFIRMED.search(text) and not re.search(r"пюре|начинк|салат|набор", name.casefold()):
                continue
            if (
                re.search(r"(?:без\s+лактозы|безлактоз|лактоз.*free)", text) or lactose_free
            ) and "безлактоз" not in name.casefold():
                continue
            if name in {
                "Горошек зелёный",
                "Голубика",
                "Клюква",
                "Малина",
                "Вишня",
                "Клубника",
                "Ежевика",
            } and not re.search(r"свеж", text):
                continue
            if brand and brand.casefold() == "sanren" and name in {"Имбирь", "Чеснок"}:
                continue
            if name == "Мука" and ("пшенич" not in text or "цельнозерн" in text):
                continue
            if name == "Мука безглютеновая смесь" and (
                not re.search(r"\bмука\b|универсальн", text)
                or re.search(r"блин|торт|кекс|брауни|пицц|хлеб|печень", text)
            ):
                continue
            if name == "Какао" and re.search(r"масло|напиток|смесь", text):
                continue
            if name in {"Горчица", "Горчица зернистая"} and re.search(r"порошок|сухая|сухой|зерно", text):
                continue
            if name == "Пекан" and re.search(r"кленов|плетен|выпечк", text + " " + kind_context):
                continue
            if name == "Сухофрукты" and re.search(r"шоколад|глазур|йогурт", text):
                continue
            if name == "Сгущенное молоко" and re.search(
                r"кокос|раститель|соев|миндал", text + " " + kind_context
            ):
                continue
            if name == "Картофельное пюре приготовленное" and re.search(
                r"быстрого приготовления|сухо[ей]|хлопья", text + " " + kind_context
            ):
                continue
            if name == "Колбаски замороженные" and re.search(r"раститель|beyond|vega|без мяса", text):
                continue
            if name == "Ягодная смесь замороженная" and re.search(r"чай|имбир|фруктов|манго", text):
                continue
            if name in {"Курица", "Куриная грудка", "Говядина", "Свинина", "Филе индейки"} and re.search(
                r"заливн|холодец", text
            ):
                continue
            if name == "Сок лимонный":
                composition = (facts or {}).get("composition") or ""
                shares = re.findall(r"сок[^%]{0,80}?(\d+(?:[.,]\d+)?)\s*%", composition, re.I)
                diluted = any(float(share.replace(",", ".")) < 99 for share in shares)
                pure = re.search(r"сок[^%]{0,80}(?:99[,.]9|100)\s*%", composition, re.I)
                if diluted or ("концентр" in text + " " + kind_context and not pure):
                    continue
            if name == "Картофель" and "батат" in text:
                continue
            if name == "Помидор" and re.search(r"очищенн|резаные|пассата", text):
                continue
            if name == "Рис" and re.search(r"дикий|дикого|бурый|красный|нешлифован|смесь", text):
                continue
            if name in {"Морковь", "Свекла", "Капуста белокочанная"} and re.search(
                r"по-корейски|закуск", text
            ):
                continue
            if name in {"Бекон", "Ветчина"} and re.search(r"говяж|говядин|индей|курин|птиц", text):
                continue
            if name in {"Йогурт", "Творог"} and re.search(
                r"клубник|земляник|вишн|черешн|ревен|персик|черник|манго|наполнител|сахаром", text
            ):
                continue
            if name in {"Шоколад молочный", "Шоколад темный"} and re.search(
                r"\b[сc]\s|нуга|марципан|начинк|без сахара|орех|миндал|мят|лайм", text
            ):
                continue
            if name in {"Сыр творожный", "Чиабатта"} and re.search(
                r"ветчин|прованск|зелень|чеснок|начинк|кревет|гриб", text
            ):
                continue
            if name == "Сливки" and re.search(r"раститель|кокос|соев|сух|сахар|крем|кондитер", text):
                continue
            if name in CHEESES and re.search(
                r"плавлен|сырный продукт|заменител|раститель", text + " " + kind_context
            ):
                continue
            if name in {
                "Куриная грудка",
                "Куриное бедро",
                "Говядина",
                "Свинина",
                "Филе индейки",
                "Бедро индейки",
            } and re.search(r"соус|маринад|по-|тушен|карамел|приправ", text):
                continue
            if name in {"Йогурт", "Йогурт безлактозный"} and "питьев" in text:
                continue
            if name == "Хлеб пшеничный" and "ржано" in text:
                continue
            if name in {"Вода", "Вода минеральная"} and re.search(
                r"вишн|лимон|ягод|витамин|сок|мят|аромат|яблок|земляник", text
            ):
                continue
            stable_dry = name in {
                "Изюм сушеный",
                "Курага сушеная",
                "Чернослив",
                "Лавровый лист сушеный",
                "Паприка",
                "Корица",
                "Куркума",
                "Кориандр",
                "Зира",
                "Гвоздика",
                "Перец черный",
                "Перец душистый",
                "Мускатный орех",
                "Барбарис",
                "Чабрец",
                "Орегано",
                "Кардамон",
            }
            category_variants = (
                name in {"Фисташки приготовленные", "Миндаль приготовленный", "Арахис приготовленный"}
                and states == {"cooked", "salted"}
            ) or (name == "Помидор сушеный" and states == {"dried", "canned"})
            # Эти общие категории уже содержат замороженные SKU ВкусВилла;
            # их короткое имя не включает состояние, существенное для остальных продуктов.
            category_variants |= name in {"Картофель фри", "Фрикадельки"} and states == {"frozen"}
            category_variants |= name == "Цукаты" and states == {"dried"}
            category_variants |= name in {"Пекан", "Тыквенные семечки"} and states == {"dried"}
            category_variants |= name == "Краб консервированный" and states == {"canned", "salted"}
            category_variants |= name in {"Грудинка свиная копченая", "Скумбрия копченая"} and states == {
                "cooked",
                "smoked",
            }
            if not category_variants and not (stable_dry and states <= {"dried"}) and required != states:
                continue
            head = identity[0]
            if (
                len(identity) == 1
                and not required
                and head in VARIANTS
                and re.search(VARIANTS[head], text + " " + kind_context)
            ):
                continue
            # Не принимать ингредиент внутри смеси, начинки, блюда или вкусовой добавки.
            if re.search(r"\b(?:со вкусом|с ароматом|для приготовления|с начинкой|смесь для)\b", text):
                continue
            additive_text = text
            if name in {"Фисташки приготовленные", "Миндаль приготовленный", "Арахис приготовленный"}:
                additive_text = re.sub(r"\bс\s+солью\b", "", text)
            if len(identity) == 1 and re.search(
                r"\bс\s+(?!пищев|морск|йод|кожей\b|головой\b|костью\b|костями\b)", additive_text
            ):
                continue
            score = len(set(identity)) * 10 + len(required) * 3 + (40 if name in CHEESES else 0)
            if name in {"Тофу", "Тофу копченый"}:
                score += 40
            if name == "Тесто слоеное замороженное":
                score += 10
            matches[pid] = max(score, matches.get(pid, 0))
        if matches:
            best = max(matches.values())
            ids = [pid for pid, score in matches.items() if score == best]
            # Прежние одноимённые категории с разными единицами не сливаются.
            if len(ids) > 1 and len({self.products[pid].name for pid in ids}) == 1:
                ids = [sorted(ids, key=lambda pid: (not pid.startswith("product_vvcat_"), pid))[0]]
            if len(ids) == 1:
                if self.products[ids[0]].name in REVIEW_NAMES:
                    return Label(
                        "food",
                        "needs_review",
                        None,
                        "Общая категория недостаточна для проверки разновидности",
                        tuple(ids),
                    )
                return Label(
                    "food",
                    "accepted",
                    ids[0],
                    "Явный вид продукта и совпадающее состояние: " + self.products[ids[0]].name,
                )
            return Label(
                "food", "needs_review", None, "Несколько возможных общих продуктов", tuple(sorted(ids))
            )
        if potential:
            return Label(
                "food",
                "needs_review",
                None,
                "Вид продукта найден, но состояние или разновидность требуют проверки",
                tuple(sorted(potential)),
            )
        if FOOD_HEAD.search(context) or FOOD_MORE.search(context):
            return Label(
                "food", "unmapped", None, "Пищевой товар без подтверждённого соответствия общему продукту"
            )
        return Label("unknown", "needs_review", None, "Нет подтверждаемого соответствия в общем справочнике")
