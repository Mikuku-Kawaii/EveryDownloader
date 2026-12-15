"""任务实时事件 WebSocket 路由，含 20 秒心跳 Ping/Pong 与 5 秒发送超时保护。"""

import asyncio
import json
import logging
from time import monotonic

from fastapi import APIRouter, WebSocket
from starlette.websockets import WebSocketDisconnect

from app.api.deps import ApiServices

logger = logging.getLogger(__name__)

ws_router = APIRouter()

_HEARTBEAT_INTERVAL = 20.0
_SEND_TIMEOUT = 5.0
_MAX_MISSED_PONGS = 3


@ws_router.websocket("/ws/tasks")
async def task_events(websocket: WebSocket) -> None:
    """先推送任务快照，再推送实时事件，并周期发送心跳保活及超时释放半开连接。"""
    services: ApiServices = websocket.app.state.services
    if not services.token_matches(websocket.query_params.get("token")):
        await websocket.close(code=1008, reason="会话 Token 无效或缺失")
        return

    await websocket.accept()
    orchestrator = services.orchestrator
    queue = await orchestrator.subscribe()
    missed_pongs = 0
    send_lock = asyncio.Lock()

    async def safe_send(payload: dict) -> bool:
        """在 5 秒超时保护下发送一帧 JSON，超时或断连时返回 False。"""
        try:
            async with send_lock:
                await asyncio.wait_for(websocket.send_json(payload), timeout=_SEND_TIMEOUT)
            return True
        except (TimeoutError, WebSocketDisconnect, RuntimeError, OSError):
            return False

    async def send_events() -> None:
        """顺序发送事件队列消息，空闲满 20 秒发送心跳 Ping。"""
        nonlocal missed_pongs
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=_HEARTBEAT_INTERVAL)
            except TimeoutError:
                if missed_pongs >= _MAX_MISSED_PONGS:
                    logger.debug("WebSocket 心跳连续超时未响应，主动关闭半开连接")
                    await websocket.close(code=1001, reason="心跳超时")
                    return
                missed_pongs += 1
                if not await safe_send({"type": "ping", "ts": round(monotonic(), 3)}):
                    return
                continue

            if event is None:
                await websocket.close(code=1013, reason="事件接收超时，请重新连接")
                return
            if not await safe_send(event):
                return

    async def watch_disconnect() -> None:
        """感知客户端断开，同时处理应用层 Ping/Pong 心跳回应。"""
        nonlocal missed_pongs
        while True:
            frame = await websocket.receive()
            if frame["type"] == "websocket.disconnect":
                return
            missed_pongs = 0
            text = frame.get("text")
            if isinstance(text, str) and text.strip():
                try:
                    msg = json.loads(text)
                except ValueError:
                    msg = None
                if isinstance(msg, dict) and msg.get("type") == "ping":
                    await safe_send({"type": "pong", "ts": round(monotonic(), 3)})

    workers = [asyncio.create_task(send_events()), asyncio.create_task(watch_disconnect())]
    try:
        done, _ = await asyncio.wait(workers, return_when=asyncio.FIRST_COMPLETED)
        for worker in done:
            worker.result()
    except WebSocketDisconnect:
        pass
    finally:
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        await orchestrator.events.disconnect(queue)
