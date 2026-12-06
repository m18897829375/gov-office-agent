"""上下文装配收编层（M5-a）。

范围与边界（依据 `02-缺口与工程项.md` §C、`05-评测与指标体系.md`）：
- 本层只负责**装配、预算账目、压缩策略抽象、约束探针评分**；
- **不重复实现** DSH 已有的 `dsh-compaction-basic` / `dsh-compaction-tool-result-pruner` /
  `dsh-spill-policy`（T1 判定 C=混合，这几项属于"开+配"）；
- **不含长期记忆**（记忆属 C 子系统，需先做对比实验 T-12）；
- token 计数是**保守启发式估算**（``calibrated=False``），不是精确 tokenizer。
"""

from .assembler import (
    Assembly,
    Budget,
    HeuristicEstimator,
    Section,
    TokenEstimator,
    assemble,
    estimate_messages,
    load_budgets,
)
from .compactor import (
    CompactionReport,
    CompactionResult,
    HeadTailKeep,
    Noop,
    ObservationMasking,
    Pipeline,
    Trigger,
)
from .probes import score, load_spec

__all__ = [
    "Assembly",
    "Budget",
    "CompactionReport",
    "CompactionResult",
    "HeadTailKeep",
    "HeuristicEstimator",
    "Noop",
    "ObservationMasking",
    "Pipeline",
    "Section",
    "TokenEstimator",
    "Trigger",
    "assemble",
    "estimate_messages",
    "load_budgets",
    "load_spec",
    "score",
]
