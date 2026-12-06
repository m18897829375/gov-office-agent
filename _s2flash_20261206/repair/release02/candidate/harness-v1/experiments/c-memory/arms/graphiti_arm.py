#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""臂 C：Graphiti（知识图谱记忆）。

本环境不可用，原因（构建期实测）：
- Graphiti 依赖一个图数据库（Neo4j / FalkorDB / Kuzu），官方推荐 Docker 起 Neo4j；
- 本机无 Docker，且任务约束禁止安装系统包（不 apt、不装 jvm/neo4j）；
- 纯 Python 的 Kuzu 后端仍需额外 wheel 与图 schema 迁移，且 Graphiti 的实体/关系抽取
  需要 LLM（本环境虽有本地 moe-a3b，但缺图数据库前置）。

因此该臂记 `unavailable`，不产生任何指标数字（不伪造）。
"""
from __future__ import annotations


class GraphitiArm:
    arm = "C_graphiti"
    unavailable_reason = (
        "需要图数据库（Neo4j/FalkorDB/Kuzu）；本机无 Docker 且禁止安装系统包；"
        "未安装 graphiti-core，未运行任何查询，因此无指标数字"
    )

    def __init__(self, *_args, **_kwargs) -> None:
        raise RuntimeError(self.unavailable_reason)
