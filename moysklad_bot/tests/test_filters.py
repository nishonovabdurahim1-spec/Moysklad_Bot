"""Filtrlar: async __call__li oddiy sinf aiogram'da await qilinmaydi (coroutine har doim «rost») — hamma matnni noto'g'ri handler ushlab olardi."""
import asyncio
import inspect
import time

from aiogram.filters import BaseFilter
from aiogram.types import Chat, Message, User

from handlers import all_routers
import handlers.qarz as qarz
import handlers.viloyat_chat as vc


def test_every_class_filter_is_a_basefilter():
    bad = []
    for r in all_routers:
        for obs in r.observers.values():
            for h in obs.handlers:
                for f in h.filters:
                    cb = f.callback
                    if inspect.isfunction(cb) or inspect.ismethod(cb) or inspect.isbuiltin(cb):
                        continue
                    if inspect.iscoroutinefunction(getattr(cb, "__call__", None)) and not isinstance(cb, BaseFilter):
                        bad.append(f"{type(cb).__module__}.{type(cb).__name__}")
    assert not bad, f"BaseFilter'dan meros olinmagan async filtrlar: {bad}"


def test_plain_text_is_not_swallowed_by_viloyat_or_qarz_when_nothing_awaited():
    uid = 1                                   # conftest: ADMIN_IDS=1,2
    qarz._QA.pop(uid, None)
    vc._AWAIT.pop(uid, None)
    msg = Message(message_id=5, date=0, chat=Chat(id=uid, type="private"), from_user=User(id=uid, is_bot=False, first_name="A"), text="salom")
    assert asyncio.run(qarz._Awaiting()(msg)) is False
    assert asyncio.run(vc._Awaiting()(msg)) is False


def test_awaiting_filters_true_only_for_their_user():
    msg = Message(message_id=5, date=0, chat=Chat(id=1, type="private"), from_user=User(id=1, is_bot=False, first_name="A"), text="x")
    qarz._QA[1] = {"sid": "s", "stage": "search", "t": time.time()}
    try:
        assert asyncio.run(qarz._Awaiting()(msg)) is True
        assert asyncio.run(vc._Awaiting()(msg)) is False
    finally:
        qarz._QA.pop(1, None)
