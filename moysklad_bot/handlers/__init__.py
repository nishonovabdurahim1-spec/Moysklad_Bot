"""handlers paketi — barcha routerlarni bitta ro'yxatda yig'adi."""
from .ai_test import router as ai_test_router
from .chain import router as chain_router
from .ostatka import router as ostatka_router
from .balans import router as balans_router
from .manual import router as manual_router
from .chooser import router as select_router
from .guruh import router as guruh_router
from .kirim import router as kirim_router
from .setup import router as setup_router
from .ship_cb import router as ship_router
from .start import router as start_router
from .excel_order import router as excel_router
from .resplit import router as resplit_router
from .viloyat_chat import router as viloyat_router
from .feedup_chat import router as feedup_router
from .zaxira import router as zaxira_router
from .qarz import router as qarz_router
from .tochka_qarz import router as tochka_qarz_router
from .tochka_bosqich import router as tochka_bosqich_router
from .quti import router as quti_router
from .kamqoldi import router as kamqoldi_router
from .tochkalar import router as tochkalar_router
from .vanna import router as vanna_router
from .salesdoc import router as salesdoc_router
from .skladchi import router as skladchi_router
from .zakaz import router as zakaz_router

# guruh_router birinchi: kuzatiladigan guruhlardagi xabarlarni boshqalardan oldin oladi.
# Tartib muhim: zakaz_router (umumiy matn/rasm ushlovchi) eng oxirida bo'lsin,
# aks holda u boshqa buyruqlar va FSM holatlarini "yutib" yuborishi mumkin.
all_routers = [guruh_router, kirim_router, start_router, setup_router, select_router, manual_router, ship_router, balans_router, zaxira_router, ai_test_router, ostatka_router, resplit_router, viloyat_router, feedup_router, qarz_router, tochka_qarz_router, tochka_bosqich_router, kamqoldi_router, tochkalar_router, vanna_router, salesdoc_router, skladchi_router, quti_router, chain_router, excel_router, zakaz_router]
