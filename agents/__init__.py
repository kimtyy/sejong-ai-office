"""
사장님 AI 비서실(Owner's AI Office) 에이전트 패키지 초기화 모듈.
공통 유틸리티(core), 예시 데이터(data), 매출 분석 에이전트(sales)를 묶어 제공한다.
"""

from .content import PromoContent, content_agent, content_fallback
from .core import AgentResult, ask_llm, get_secret, has_api_key, log, now_kst, safe_execute, today_kst
from .customer import customer_agent, customer_fallback, get_vectorstore
from .data import DATA, MENU_FAQ, ORDER_CATALOG, make_sample_data, set_data
from .datasource import (
    clear_cache,
    current_mode,
    get_daily,
    get_events,
    get_liquor_orders,
    get_purchases,
    get_top_menus,
    set_mode_override,
)
from .faults import FAULTS, any_fault_active
from .image import IMAGE_MODEL, image_agent, image_fallback
from .order import OrderItem, OrderPlan, get_weather, order_agent, order_fallback, seasonal_weather_guess
from .registry import REGISTRY, run_agent
from .sales import sales_agent, sales_fallback, sales_stats
from .store_config import clear_config_cache, get_config, next_order_info, open_weekdays, weekday_ko
from .store_profile import get_order_catalog, get_store_info, get_store_name
from .supervisor import run_office, run_office_stream

__all__ = [
    "AgentResult",
    "ask_llm",
    "get_secret",
    "has_api_key",
    "log",
    "now_kst",
    "safe_execute",
    "today_kst",
    "DATA",
    "MENU_FAQ",
    "ORDER_CATALOG",
    "make_sample_data",
    "set_data",
    "clear_cache",
    "current_mode",
    "get_daily",
    "get_events",
    "get_liquor_orders",
    "get_purchases",
    "get_top_menus",
    "set_mode_override",
    "sales_stats",
    "sales_agent",
    "sales_fallback",
    "OrderItem",
    "OrderPlan",
    "get_weather",
    "seasonal_weather_guess",
    "order_agent",
    "order_fallback",
    "PromoContent",
    "content_agent",
    "content_fallback",
    "FAULTS",
    "any_fault_active",
    "IMAGE_MODEL",
    "image_agent",
    "image_fallback",
    "get_vectorstore",
    "customer_agent",
    "customer_fallback",
    "REGISTRY",
    "run_agent",
    "get_store_info",
    "get_store_name",
    "get_order_catalog",
    "get_config",
    "clear_config_cache",
    "open_weekdays",
    "weekday_ko",
    "next_order_info",
    "run_office",
    "run_office_stream",
]
