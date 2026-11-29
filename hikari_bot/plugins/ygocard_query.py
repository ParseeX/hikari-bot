"""
ygocard_query.py — 游戏王卡片查询插件

功能：
  - 随机一卡、每日一卡（按用户 ID + 日期生成确定种子）
  - 卡图、卡密、效果文本查询
  - 本地卡片数据库更新
  - 共界计算器（Metaltronus）
"""

import asyncio
import base64
import io
import hashlib
from datetime import datetime

from nonebot import on_command, require
from nonebot.adapters.onebot.v11 import Bot, Message, MessageEvent, MessageSegment
from nonebot.exception import FinishedException
from nonebot.params import CommandArg
from nonebot.permission import SUPERUSER

require("nonebot_plugin_apscheduler")
from nonebot_plugin_apscheduler import scheduler

from hikari_bot.core.commands import on_cmd
from hikari_bot.core.logger import log_message
from hikari_bot.services import ygocard as card_service
from hikari_bot.services.card_catalog import AmbiguousCardName
from hikari_bot.services.card_aliases import add_alias_reply, query_alias_reply
from hikari_bot.services.card_text import format_card_effect
from hikari_bot.services.ygodeck import generate_card_list_image


# ── 随机 / 每日卡片 ────────────────────────────────────────────────────────────────────

ygo_random_card = on_command("随机一卡", priority=5, permission=SUPERUSER)
@ygo_random_card.handle()
async def _(bot: Bot, event: MessageEvent):
    image = await card_service.get_ygopic(card_service.random_card(include_artworks=True), half=False)
    if not image:
        await log_message(f"[ygo_random_card] Ramdom card image not found.")
        await ygo_random_card.finish("未找到随机卡片！")
        return
    image_base64 = base64.b64encode(image).decode('utf-8')
    await ygo_random_card.finish(Message([MessageSegment.image(f"base64://{image_base64}")]))

ygo_daily_card = on_command("每日一卡", priority=5)
@ygo_daily_card.handle()
async def _(bot: Bot, event: MessageEvent):
    today = datetime.now().strftime("%Y-%m-%d")
    seed_str = f"{event.get_user_id()}_{today}"
    seed = int.from_bytes(hashlib.sha256(seed_str.encode()).digest()[:8], 'big')
    image = await card_service.get_ygopic(card_service.random_card(seed), half=False)
    if not image:
        await log_message(f"[ygo_daily_card] Daily card image not found.")
        await ygo_daily_card.finish("未找到每日卡片！")
        return
    image_base64 = base64.b64encode(image).decode('utf-8')
    await ygo_daily_card.finish(Message([MessageSegment.image(f"base64://{image_base64}")]))


ygo_card_pic = on_cmd("卡图查询", aliases={"游戏王卡图", "卡图"}, priority=5)
@ygo_card_pic.handle()
async def _(bot: Bot, event: MessageEvent, args: Message = CommandArg()):
    if input:=args.extract_plain_text().strip():
        try:
            images = await card_service.get_card_images(input)
        except AmbiguousCardName as error:
            await ygo_card_pic.finish(str(error))
            return
        if not images:
            await ygo_card_pic.finish("未找到对应卡片！")
            return

        if not any(image for _, image in images):
            await ygo_card_pic.finish("卡图加载失败！")
            return

        message = Message()
        for index, (_, image) in enumerate(images, 1):
            if image:
                image_base64 = base64.b64encode(image).decode('utf-8')
                message += MessageSegment.image(f'base64://{image_base64}')
            else:
                message += MessageSegment.text(f'第 {index} 张卡图加载失败')
        await ygo_card_pic.finish(message)


ygo_card_id = on_cmd("卡密查询", aliases={"游戏王卡密", "卡密"}, priority=5)
@ygo_card_id.handle()
async def _(bot: Bot, event: MessageEvent, args: Message = CommandArg()):
    if input:=args.extract_plain_text().strip():
        try:
            card_info = await card_service.get_card_info(input)
        except AmbiguousCardName as error:
            await ygo_card_id.finish(str(error))
            return
        
        if not card_info:
            await ygo_card_id.finish("查询失败！")
            return

        await ygo_card_id.finish(card_info.get("passcode") or (str(card_info["id"]) if card_info["id"] else "该卡暂无卡密。"))


ygo_card_effect = on_cmd("效果查询", aliases={"游戏王效果", "效果"}, priority=5)
@ygo_card_effect.handle()
async def _(bot: Bot, event: MessageEvent, args: Message = CommandArg()):
    if input:=args.extract_plain_text().strip():
        try:
            card_info = await card_service.get_card_info(input)
        except AmbiguousCardName as error:
            await ygo_card_effect.finish(str(error))
            return

        if not card_info:
            await ygo_card_effect.finish("未找到对应卡片！")
            return

        await ygo_card_effect.finish(format_card_effect(card_info))


ygo_query_alias = on_cmd("查询别名", aliases={"别名查询", "别名"}, priority=5)
@ygo_query_alias.handle()
async def _(bot: Bot, event: MessageEvent, args: Message = CommandArg()):
    await ygo_query_alias.finish(await query_alias_reply(card_service.catalog, args.extract_plain_text().strip()))


ygo_add_alias = on_cmd("添加别名", priority=5)
@ygo_add_alias.handle()
async def _(bot: Bot, event: MessageEvent, args: Message = CommandArg()):
    await ygo_add_alias.finish(await add_alias_reply(card_service.catalog, args.extract_plain_text().strip()))


ygo_delete_alias = on_cmd("删除别名", priority=5)
@ygo_delete_alias.handle()
async def _(bot: Bot, event: MessageEvent, args: Message = CommandArg()):
    from hikari_bot.services.card_aliases import delete_alias_reply
    await ygo_delete_alias.finish(await delete_alias_reply(card_service.catalog, args.extract_plain_text().strip()))


# ── 数据库维护 ─────────────────────────────────────────────────────────────────────────
# 用法：更新数据库

ygo_update_database = on_cmd("更新数据库", priority=5)
@ygo_update_database.handle()
async def _(bot: Bot, event: MessageEvent):
    try:
        await card_service.update_cdb()
        await ygo_update_database.finish("更新完成。")
    except Exception as e:
        if not isinstance(e, FinishedException):
            await log_message(f"[ygo_update_database] Failed to update database: {e}")
            await ygo_update_database.finish("更新失败！")


@scheduler.scheduled_job("cron", hour=3, minute=0, id="ygo_update_database_daily", misfire_grace_time=1800)
async def ygo_update_database_daily_job():
    try:
        await card_service.update_cdb()
        await log_message("[ygo_update_database_daily] Updated successfully.")
    except Exception as e:
        if not isinstance(e, FinishedException):
            await log_message(f"[ygo_update_database_daily] Failed: {e}")


# ── 共界计算 ─────────────────────────────────────────────────────────────────────────
# 用法：共界计算 卡名

ygo_metaltronus_calc = on_cmd("共界计算", priority=5)
@ygo_metaltronus_calc.handle()
async def _(bot: Bot, event: MessageEvent, args: Message = CommandArg()):
    if input:=args.extract_plain_text().strip():
        try:
            card_info = await card_service.get_card_info(input)
        except AmbiguousCardName as error:
            await ygo_metaltronus_calc.finish(str(error))
            return

        if not card_info:
            await ygo_metaltronus_calc.finish("未找到对应卡片！")
            return
        
        # 使用 asyncio.to_thread 将同步的计算操作放到线程中执行，避免阻塞事件循环
        try:
            result = await asyncio.to_thread(card_service.metaltronus_calc, card_info["id"])
        except Exception as e:
            await log_message(f"[ygo_metaltronus_calc] Error during calculation for card ID {card_info['id']}: {e}")
            await ygo_metaltronus_calc.finish(f"计算过程中出现错误：{str(e)}")
            return
            
        if not result:
            await ygo_metaltronus_calc.finish("没有满足条件的卡片！")
            return
        
        image = await generate_card_list_image(result)
        if not image:
            await ygo_metaltronus_calc.finish("结果加载失败！")
            return
            
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        buffer.seek(0)
        image_base64 = base64.b64encode(buffer.read()).decode('utf-8')
        await ygo_metaltronus_calc.finish(Message([MessageSegment.image(f"base64://{image_base64}")]))

