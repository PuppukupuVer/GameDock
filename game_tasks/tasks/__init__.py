"""在此显式注册通用任务。各任务模块导入时不要连接设备或执行操作。"""
from runtime import AssistantTask, Task

TASKS: dict[str, Task | AssistantTask] = {}
