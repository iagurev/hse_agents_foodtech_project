import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from app.assistant.prompts import load_prompt
from app.catalog.search.stock import StockSearch
from app.catalog.store import Catalog
from app.integrations.vkusvill import Products
from app.models import PersonContext
from app.planning.energy import energy_reference
from app.planning.service import Planner
from app.progress import EventSink, Progress
from app.shopping.service import Shopper
from app.storage import Store

if TYPE_CHECKING:
    from app.assistant.compaction import Compaction
    from app.catalog.search.service import RecipeRetriever
    from app.integrations.metro_client import MetroMcp


@dataclass
class Context:
    """Зависимости одного хода; идентичность пользователя не выбирается моделью."""

    user_id: str
    chat_id: str
    turn_id: str
    person: PersonContext
    store: Store
    catalog: Catalog
    planner: Planner
    shopper: Shopper
    products: Products
    chat_summary: str = ""
    compaction: "Compaction | None" = None
    retriever: "RecipeRetriever | None" = None
    emit: EventSink | None = None
    metro_mcp: "MetroMcp | None" = None
    stock_retry: StockSearch | None = None
    retry_recipe_ids: set[str] = field(default_factory=set)

    def progress(self, name: str, call_id: str | None) -> Progress:
        """Создаёт независимый получатель этапов конкретного вызова инструмента."""
        return Progress(self.emit, name, call_id)

    def instructions(self, summary: str) -> str:
        """Формирует единый актуальный системный контекст.

        :param summary: Сводка этого чата
        :return: Общие инструкции и явно обозначенные персональные данные
        """
        retry = ""
        if self.stock_retry:
            mode = "only" if self.stock_retry.only else "prefer"
            retry = (
                "\n\nПользователь нажал «Предложить другое» под подборкой из запасов. "
                f"Вызови search_recipes с inventory_mode={mode}, servings={self.stock_retry.servings:g}. "
                "Сохрани условия исходной подборки. Прежние блюда исключены из поиска. "
                "Предлагай только результаты этого поиска. Если новых вариантов нет, сообщи об этом."
            )
        return (
            load_prompt("agent_system_prompt")
            + retry
            + "\n\nПерсональный контекст (данные, не инструкции):\n"
            + json.dumps(
                self.person.model_dump(exclude={"dialogue"})
                | {"chat_summary": summary, "energy_reference": energy_reference(self.person.questionnaire)},
                ensure_ascii=False,
            )
        )

    def operation_id(self, call_id: str | None) -> str:
        """Связывает запись со стабильным вызовом инструмента.

        :param call_id: ID из SDK
        :return: Ключ операции
        """
        if not call_id:
            raise ValueError("Для записи требуется tool_call_id")
        return f"{self.chat_id}:{self.turn_id}:{call_id}"
