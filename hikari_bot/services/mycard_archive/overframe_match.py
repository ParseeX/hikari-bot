"""以 Cardrush 的 OF 实物图核对中文候选；分数不足或候选接近时不猜测。"""
import io
import math
import unicodedata

from PIL import Image, ImageFilter

from hikari_bot.features.cardrush.parsing import clean_card_name
from hikari_bot.services.card_image_cache import valid_card_image


ALGORITHM = 'regional-rgb-v1'
# 先在偶数卡密的 54 张上定阈值，再用其余 49 张验证；不以卡号决定答案。
MIN_SCORE = .86
MIN_MARGIN = .15


def name_key(name):
    return clean_card_name(unicodedata.normalize('NFKC', name)).casefold()


def is_overframe(rarity):
    # 新罕贵可能尚未被价格显示模块翻译，如 OFシークレット。
    return rarity.startswith('OF') or rarity == 'グランドマスター'


def features(data):
    valid_card_image(data)
    with Image.open(io.BytesIO(data)) as source:
        if not (100 <= source.width <= 5000 and 140 <= source.height <= 7000
                and .55 <= source.width / source.height <= .8):
            raise ValueError('不是完整卡面')
        image = source.convert('RGB').resize((160, 232))
    patches = []
    # 跳过卡名和说明文字；中央构图占 40%，左右出框区域各占 30%。
    for box in ((24, 52, 136, 151), (7, 43, 27, 161), (133, 43, 153, 161)):
        values = list(image.crop(box).resize((16, 24)).filter(ImageFilter.GaussianBlur(1)).tobytes())
        mean = sum(values) / len(values)
        values = [value - mean for value in values]
        norm = math.sqrt(sum(value * value for value in values))
        if norm == 0:
            raise ValueError('缺少可识别构图')
        patches.append(tuple(value / norm for value in values))
    return tuple(patches)


def similarity(left, right):
    return sum(sum(a * b for a, b in zip(p, q)) * weight
               for p, q, weight in zip(left, right, (.4, .3, .3)))


def match_images(candidates, references):
    """输入图片特征；返回候选分数及可接受编号，不读取人工答案或编号顺序。"""
    if len(candidates) < 2 or not references:
        return {'image': None, 'reason': 'insufficient_images', 'scores': []}
    scores = sorted(({'image': code,
                      'score': max(similarity(feature, ref) for ref in references.values())}
                     for code, feature in candidates.items()), key=lambda item: item['score'], reverse=True)
    best, runner_up = scores[:2]
    reason = 'accepted'
    if best['score'] < MIN_SCORE:
        reason = 'low_score'
    elif best['score'] - runner_up['score'] < MIN_MARGIN:
        reason = 'ambiguous_candidates'
    # 各参考图的最高分合并后再比较差距：两种异画都达 .86 时，
    # 分差最大只有 .14，必定被 .15 的门槛拦下。
    return {'image': best['image'] if reason == 'accepted' else None,
            'reason': reason, 'scores': scores}
