"""下载任务队列管理、批量控制与安全清理路由。"""

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.deps import Services, require_token
from app.core.models import CreateTaskRequest, DownloadTask, TasksResponse

task_router = APIRouter(prefix="/api/tasks", tags=["tasks"], dependencies=[Depends(require_token)])


class ClearInactiveRequest(BaseModel):
    """清空非下载中任务的请求参数。"""

    delete_files: bool = False


@task_router.get("")
async def list_tasks(services: Services) -> TasksResponse:
    """列出下载任务和当前队列统计。"""
    return await services.orchestrator.list_tasks()


@task_router.post("", status_code=201)
async def create_task(body: CreateTaskRequest, services: Services) -> DownloadTask:
    """提交下载任务。"""
    return await services.orchestrator.create_task(body)


@task_router.post("/pause-all")
async def pause_all(services: Services) -> dict[str, int]:
    """暂停所有排队或执行中的任务。"""
    return {"affected": await services.orchestrator.pause_all()}


@task_router.post("/resume-all")
async def resume_all(services: Services) -> dict[str, int]:
    """恢复所有已暂停的任务。"""
    return {"affected": await services.orchestrator.resume_all()}


@task_router.post("/clear-completed")
async def clear_completed(services: Services) -> dict[str, int]:
    """清理已完成与已取消的历史任务。"""
    return {"removed": await services.orchestrator.clear_completed()}


@task_router.post("/clear-inactive")
async def clear_inactive_tasks(
    services: Services,
    body: ClearInactiveRequest | None = None,
) -> dict[str, int]:
    """删除除正在下载/处理中之外的全部任务，可选按产物清单安全删除独占文件。"""
    delete_files = body.delete_files if body is not None else False
    removed, deleted_files, skipped_active = await services.orchestrator.clear_inactive(
        delete_files=delete_files,
    )
    return {
        "removed": removed,
        "deleted_files": deleted_files,
        "skipped_active": skipped_active,
    }


@task_router.post("/{task_id}/pause")
async def pause_task(task_id: str, services: Services) -> DownloadTask:
    """暂停指定任务。"""
    return await services.orchestrator.pause_task(task_id)


@task_router.post("/{task_id}/resume")
async def resume_task(task_id: str, services: Services) -> DownloadTask:
    """恢复指定任务。"""
    return await services.orchestrator.resume_task(task_id)


@task_router.post("/{task_id}/retry")
async def retry_task(task_id: str, services: Services) -> DownloadTask:
    """重试失败或已取消的任务。"""
    return await services.orchestrator.retry_task(task_id)


@task_router.delete("/{task_id}")
async def delete_task(
    task_id: str,
    services: Services,
    delete_files: bool = False,
) -> dict[str, bool | str]:
    """停止指定任务并删除队列记录，可选按产物清单删除该任务的独占文件。"""
    await services.orchestrator.delete_task(task_id, delete_files=delete_files)
    return {"ok": True, "id": task_id}
