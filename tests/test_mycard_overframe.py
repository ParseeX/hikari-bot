from types import SimpleNamespace

import pytest

from hikari_bot.services.mycard_archive.overframe import image_card_info
from hikari_bot.services.mycard_archive.profile import card_image_code


@pytest.mark.parametrize('requested,canonical,temporary,expected', [
    (100268010, 99522650, '100268010', 99522651),
    (99522650, 99522650, '100268010', 99522650),
    (99522651, 99522650, '100268010', 99522651),
    # 加一是另一张卡，核对过的出框编号实际加二。
    (100000123, 54577949, '100000123', 54577951),
    (54577950, 54577950, None, 54577950),
    # 同卡的普通异画不因已有出框图而改变。
    (70781053, 70781052, None, 70781053),
    # 没有确认出框图时使用正式卡密，未转正则保留先行卡密。
    (100000123, 46986414, '100000123', 46986414),
    (100000123, 100000123, '100000123', 100000123),
])
def test_only_explicit_temporary_ids_prefer_verified_overframe(requested, canonical, temporary, expected):
    assert card_image_code(requested, {'id': canonical, 'temporary_id': temporary}) == expected


def test_overframe_metadata_fallback_never_guesses_unknown_or_overrides_catalog():
    info = {'id': 99522650}
    cards = {99522650: info}
    catalog = SimpleNamespace(by_id=cards.get)
    assert image_card_info(catalog, 99522651) == info
    assert image_card_info(catalog, 99522652) is None
    existing = {'id': 123}
    cards[99522651] = existing
    assert image_card_info(catalog, 99522651) == existing
