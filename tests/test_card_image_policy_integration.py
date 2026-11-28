"""完整卡面各入口必须先解析旧先行编号，再读取缓存。"""
import asyncio
import io
from types import SimpleNamespace

from PIL import Image, ImageDraw
import pytest

from hikari_bot.services import ygocard, card_media
from hikari_bot.services.card_image_cache import write_card_image


def face(color):
    image = Image.new('RGB', (200, 290), color)
    ImageDraw.Draw(image).rectangle((30, 60, 170, 200), fill='white')
    out = io.BytesIO(); image.save(out, 'PNG')
    return out.getvalue()


@pytest.fixture
def policy_cache(tmp_path, monkeypatch):
    info = {'id': 99522650, 'temporary_id': '100268010'}
    catalog = SimpleNamespace(by_id=lambda code: info if int(code) in (99522650, 99522651, 100268010) else None)
    monkeypatch.setattr(ygocard, 'catalog', catalog)
    monkeypatch.setattr(ygocard, 'CARD_PICS', str(tmp_path))
    images = {100268010: face('red'), 99522650: face('blue'), 99522651: face('green')}
    for code, data in images.items():
        write_card_image(tmp_path / f'{code}.jpg', data)
        write_card_image(tmp_path / 'full' / f'{code}.jpg', data)
    return tmp_path, catalog, images


@pytest.mark.parametrize('half', [True, False])
def test_generator_loader_bypasses_old_temporary_cache(policy_cache, half):
    _, _, images = policy_cache
    assert asyncio.run(ygocard.get_ygopic('100268010', half=half)) == images[99522651]
    assert asyncio.run(ygocard.get_ygopic(99522650, half=half)) == images[99522650]
    assert asyncio.run(ygocard.get_ygopic(99522651, half=half)) == images[99522651]


def test_generator_uses_new_chinese_cache_before_old_small_card(policy_cache):
    root, _, images = policy_cache
    write_card_image(root / '99522650.jpg', face('red'))
    assert asyncio.run(ygocard.get_ygopic(99522650)) == images[99522650]


def test_official_full_card_bypasses_legacy_cache(policy_cache, monkeypatch):
    root, catalog, images = policy_cache
    async def download(session, source, **kwargs):
        return images[99522651] if source.url.endswith('/99522651.webp') else None
    monkeypatch.setattr(card_media, 'download_image', download)
    media = card_media.CardMedia(catalog, root)
    assert asyncio.run(media.full(100268010)) == images[99522651]


def test_official_full_card_prefers_shared_chinese_over_cached_fallback(policy_cache):
    root, catalog, images = policy_cache
    cache = root / 'qq'
    write_card_image(cache / 'v2/fallback/99522650.jpg', face('red'))
    media = card_media.CardMedia(catalog, cache, shared_cache=root)
    assert asyncio.run(media.full(99522650)) == images[99522650]


def test_deck_renderer_preserves_deck_ids_but_uses_selected_image(policy_cache):
    from hikari_bot.services.ygodeck import batch_get_images
    _, _, images = policy_cache
    result = asyncio.run(batch_get_images(['100268010', '99522650', '100268010'], size=(200, 290)))
    assert len(result) == 3
    for output, code in zip(result, [99522651, 99522650, 99522651]):
        with Image.open(io.BytesIO(images[code])) as expected:
            assert output.tobytes() == expected.tobytes()


def test_background_cache_ignores_wrong_old_id_and_recognizes_selected_full_image(policy_cache):
    from hikari_bot.services.mycard_archive.image_cache import CardImageCache
    root, catalog, _ = policy_cache
    catalog.cards_by_id = lambda codes: {code: catalog.by_id(code) for code in codes}
    path = root / 'library.sqlite3'; path.touch()
    cache = CardImageCache(SimpleNamespace(path=path, card_ids=lambda: [100268010]), directory=root)
    assert cache.inventory() == ([100268010], [])
    (root / 'full/99522651.jpg').unlink()
    (root / '99522651.jpg').unlink()
    assert cache.inventory() == ([100268010], [100268010])
