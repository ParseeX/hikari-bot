"""出框图同步与可重复评估：默认只读试跑，--apply 才写入缓存和自动映射。"""
import argparse
import asyncio
import json
from pathlib import Path

from hikari_bot.core.config import settings
from hikari_bot.services.mycard_archive.overframe import OVERFRAME_IMAGES
from hikari_bot.services.mycard_archive.overframe_match import MIN_SCORE
from hikari_bot.services.mycard_archive.overframe_sync import ROOT, save_json, sync


def benchmark(results, expected):
    by_code = {row['base']: row for row in results}
    metrics = {}
    for name, codes in [('calibration', [code for code in expected if code % 2 == 0]),
                        ('holdout', [code for code in expected if code % 2 == 1]),
                        ('all', list(expected))]:
        accepted, errors, false_positives = [], [], []
        for code in codes:
            result = by_code.get(code, {})
            if result.get('image') is not None:
                accepted.append(code)
                if result['image'] != expected[code]:
                    errors.append(code)
            # 移除正确图后剩余任何候选达到绝对阈值，均记录为危险反例。
            if any(row['image'] != expected[code] and row['score'] >= MIN_SCORE for row in result.get('scores', [])):
                false_positives.append(code)
        metrics[name] = {'total': len(codes), 'accepted': len(accepted),
                         'correct': len(accepted) - len(errors), 'errors': errors,
                         'abstained': len(codes) - len(accepted),
                         'precision': (len(accepted) - len(errors)) / len(accepted) if accepted else None,
                         'coverage': len(accepted) / len(codes),
                         'missing_correct_false_positives': false_positives}
    return metrics


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--evaluate', action='store_true')
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--catalog-path', type=Path, default=settings.card_catalog_path)
    parser.add_argument('--price-path', type=Path)
    args = parser.parse_args()
    if args.apply and args.evaluate:
        parser.error('评估不能同时发布')
    summary = await sync(args.catalog_path, price_path=args.price_path, root=args.root, apply=args.apply,
                         codes=set(OVERFRAME_IMAGES) if args.evaluate else None)
    if args.evaluate:
        results = json.loads((Path(summary['run']) / 'decisions.json').read_text())
        summary['benchmark'] = benchmark(results, OVERFRAME_IMAGES)
        save_json(Path(summary['run']) / 'evaluation.json', summary['benchmark'])
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    asyncio.run(main())
