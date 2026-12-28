"""按目标解析页面的通用输入方式偏好。"""
from __future__ import annotations

INPUT_MODES = ("front", "postmessage")
DEFAULT_INPUT = "front"
GAME_DEFAULT_INPUT = {}
GAME_INPUTS = {}


def validate_input(value, label="input"):
    if value not in INPUT_MODES:
        raise ValueError(f"{label} 必须是 front 或 postmessage")
    return value


def validate_games(value, *, ignore_unknown=False):
    if not isinstance(value, dict):
        raise ValueError("game_input 必须是 JSON 对象")
    result = {}
    for key, mode in value.items():
        if not isinstance(key, str) or not key.strip():
            if ignore_unknown:
                continue
            raise ValueError("游戏输入键必须是非空字符串")
        result[key] = validate_input(mode, f"game_input.{key}")
    return result


def from_targets(targets, key, target=None, task_default=None):
    """优先读取 game_input[key]，否则兼容目标名的 input，最后使用任务默认值。"""
    if not isinstance(targets, dict):
        raise ValueError("目标配置应为 JSON 对象")
    games = validate_games(targets.get("game_input", {}), ignore_unknown=True)
    if key in games:
        return validate_input(games[key])
    if target is not None:
        config = targets.get(target, {})
        if not isinstance(config, dict):
            raise ValueError("目标配置应为 JSON 对象")
        if "input" in config:
            return validate_input(config["input"])
    if task_default is None:
        task_default = GAME_DEFAULT_INPUT.get(key, DEFAULT_INPUT)
    return validate_input(task_default)


def apply_input(key, mode):
    """未受页面控制的任务保持 front，偏好只保存在配置中。"""
    validate_input(mode)
    game = GAME_INPUTS.get(key)
    if game is not None and not game.get("managed"):
        return DEFAULT_INPUT
    return mode


def target_with_input(targets, key, target, task_default=None):
    """返回传给运行器的目标配置，并注入有效输入策略。"""
    stored = targets.get(target, {})
    if not isinstance(stored, dict):
        raise ValueError("目标配置应为 JSON 对象")
    config = dict(stored)
    mode = from_targets(targets, key, target, task_default)
    config["input"] = apply_input(key, mode)
    return config


def public_games():
    return []
