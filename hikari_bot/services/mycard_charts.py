"""MyCard 历史积分图，使用独立画布避免影响其他统计图。"""
from io import BytesIO
from pathlib import Path

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.colors import to_rgba
from matplotlib.figure import Figure
from matplotlib.font_manager import FontProperties
from matplotlib.patches import Polygon
from matplotlib.ticker import MaxNLocator, ScalarFormatter


def draw_history_chart(scores, year, month):
    """保留每场真实折线，以浅色蓝主题输出 PNG；无数据时不生成图。"""
    if not scores:
        return b''

    font = FontProperties(fname=str(
        Path(__file__).resolve().parents[1] / 'resources' / 'NotoSansCJKsc-Medium.ttf'))
    blue, ink, muted = '#2563eb', '#182235', '#8591a4'
    figure = Figure(figsize=(8, 3.8), dpi=150, facecolor='white')
    FigureCanvasAgg(figure)

    def text(x, y, value, size, color, **kwargs):
        figure.text(x, y, value, fontproperties=font, fontsize=size, color=color, **kwargs)

    last = len(scores) - 1
    text(.06, .88, '积分走势', 18, ink)
    text(.06, .80, f'{year} 年 {month} 月 · {last} 场 · 最高 {max(scores):.2f}', 10, muted)
    text(.94, .88, f'{scores[-1]:.2f}', 24, ink, ha='right')
    label = '末次积分' if last else '月初积分'
    text(.94, .80, f'{label} / 较月初 {scores[-1] - scores[0]:+.2f}', 10, blue, ha='right')

    axes = figure.add_axes([.10, .16, .84, .54], facecolor='white')
    span = max(max(scores) - min(scores), 20)
    bottom, top = min(scores) - span * .18, max(scores) + span * .25
    padding = max(last * .025, .15)
    axes.set_xlim(-padding, last + padding)
    axes.set_ylim(bottom, top)
    axes.yaxis.set_major_locator(MaxNLocator(nbins=4))
    formatter = ScalarFormatter(useOffset=False)
    formatter.set_scientific(False)
    axes.yaxis.set_major_formatter(formatter)
    ticks = MaxNLocator(nbins=5, integer=True).tick_values(0, max(last, 1))
    # 最后一场始终可读，且不与相邻的自动刻度挤在一起。
    ticks = [tick for tick in ticks if 0 <= tick < last and last - tick >= max(last * .08, 1)]
    axes.set_xticks(sorted(set([0, *ticks, last])))
    axes.tick_params(axis='both', labelsize=10, colors=muted, length=0, pad=8)
    axes.grid(axis='y', color='#eaf0f7', linewidth=.8, zorder=0)
    for spine in axes.spines.values():
        spine.set_visible(False)

    x = list(range(len(scores)))
    if last:
        rgb = to_rgba(blue)[:3]
        gradient = [[(*rgb, .01 + .21 * i / 255)] for i in range(256)]
        image = axes.imshow(gradient, extent=[0, last, bottom, top],
                            origin='lower', aspect='auto', zorder=1)
        area = Polygon([(0, bottom), *zip(x, scores), (last, bottom)],
                       closed=True, transform=axes.transData)
        image.set_clip_path(area)
    axes.plot(x, scores, color=blue, linewidth=2.2, solid_capstyle='round',
              solid_joinstyle='round', zorder=3)
    endpoints = [0, last] if last else [0]
    axes.scatter(endpoints, [scores[i] for i in endpoints],
                 s=[22, 52] if last else [52], color=blue, edgecolor='white', linewidth=1.5, zorder=4)
    axes.annotate(f'{scores[0]:.2f}', (0, scores[0]), xytext=(2, 12),
                  textcoords='offset points', fontsize=10, color=muted)
    text(.94, .045, '对局场次', 9, muted, ha='right')

    buffer = BytesIO()
    figure.savefig(buffer, format='png', facecolor='white')
    return buffer.getvalue()
