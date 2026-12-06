"""训练支撑：轨迹数据集导出（SFT + 偏好对），脱敏先于一切落盘。"""

from .dataset import (
    DatasetError,
    build_pairs,
    build_sft,
    export_jsonl,
    make_demo_pair,
    redact,
)
from .flywheel import Flywheel, FlywheelError
from .rollout import RolloutError, build_record_command, record, replay

__all__ = [
    "DatasetError",
    "Flywheel",
    "FlywheelError",
    "RolloutError",
    "build_pairs",
    "build_record_command",
    "build_sft",
    "export_jsonl",
    "make_demo_pair",
    "record",
    "redact",
    "replay",
]
