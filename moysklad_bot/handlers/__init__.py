"""handlers paketi — barcha routerlarni bitta ro'yxatda yig'adi."""
from .ai_test import router as ai_test_router
from .balans import router as balans_router
from .manual import router as manual_router
from .chooser import router as select_router
from .setup import router as setup_router
from .ship_cb import router as ship_router
from .start import router as start_router
from .excel_order import router as excel_router
from .resplit import router as resplit_router
from .viloyat_chat import router as viloyat_router
from .qarz import router as qarz_router
from .zakaz import router as zakaz_router

# Tartib muhim: zakaz_router (umumiy matn/rasm ushlovchi) eng oxirida bo'lsin,
# aks holda u boshqa buyruqlar va FSM holatlarini "yutib" yuborishi mumkin.
all_routers = [start_router, setup_router, select_router, manual_router, ship_router, balans_router, ai_test_router, excel_router, resplit_router, viloyat_router, qarz_router, zakaz_router]
