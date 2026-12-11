# anonyfiles/anonyfiles_api/routers/websocket_status.py

import asyncio
import uuid

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status

from ..auth import websocket_has_valid_api_key
from ..core_config import logger
from ..job_utils import TERMINAL_JOB_STATUSES, Job

router = APIRouter()


@router.websocket("/ws/{job_id}")
async def websocket_job_status(websocket: WebSocket, job_id: str) -> None:
    """Send real-time job status updates over a WebSocket connection.

    Args:
        websocket: Active WebSocket connection to the client.
        job_id: Identifier of the job to monitor.
    """
    if not websocket_has_valid_api_key(websocket):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    # Identifiant non-UUID refusé : Job() construit un chemin à partir de
    # job_id, on n'accepte donc que la forme générée par l'API.
    try:
        job_id = str(uuid.UUID(job_id))
    except ValueError:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await websocket.accept()
    job = Job(job_id)
    if not await job.check_exists_async():
        await websocket.close(code=1008)
        return

    last_payload = None
    try:
        while True:
            status_payload = await job.get_status_async()
            if status_payload is None:
                status_payload = {"status": "error", "error": "status not found"}
                await websocket.send_json(status_payload)
                break
            if status_payload != last_payload:
                await websocket.send_json(status_payload)
                last_payload = status_payload
            if status_payload.get("status") in TERMINAL_JOB_STATUSES:
                break
            await asyncio.sleep(1)
    except WebSocketDisconnect:
        logger.info(f"Client WebSocket déconnecté pour la tâche {job_id}")
    finally:
        await websocket.close()
