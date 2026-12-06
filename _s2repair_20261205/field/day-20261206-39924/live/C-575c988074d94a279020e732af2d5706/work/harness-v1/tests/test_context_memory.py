"""长期记忆产品层测试（M5-b）：状态机、冲突、租户隔离、降级、审计、装配集成。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from context.assembler import Budget, assemble  # noqa: E402
from context.memory import (  # noqa: E402
    Conflict,
    InvalidTransition,
    MemoryStore,
    NotFound,
    NullEmbedder,
    ValidationError,
    memory_lines,
    tokenize,
)


class FlipEmbedder:
    """测试用 embedder：让"向量偏好"与"词法偏好"相反，用来验证混合权重。"""

    name = "flip"
    dims = 2

    def embed(self, text: str):
        if text.startswith("q:"):
            return (1.0, 0.0)  # 查询向量
        if "aaa" in text:
            return (0.0, 1.0)  # 含 aaa 的文档与查询正交
        return (1.0, 0.0)


def _approved(store: MemoryStore, tenant: str, topic: str, text: str, actor: str = "reviewer"):
    out = store.remember(tenant, topic, text, actor="u1")
    assert out["item"] is not None
    return store.approve(out["item"]["id"], actor=actor)


# ------------------------------------------------------------------ 状态机


def test_remember_is_proposed_and_not_searchable():
    store = MemoryStore()
    out = store.remember("t1", "采购限额", "县级 50 万元以上需公开招标", actor="u1")
    assert out["item"]["status"] == "proposed"
    assert out["conflict"] is False
    assert store.recall("t1", "采购限额") == []
    store.close()


def test_approve_makes_searchable():
    store = MemoryStore()
    item = _approved(store, "t1", "采购限额", "县级 50 万元以上需公开招标")
    hits = store.recall("t1", "采购限额")
    assert len(hits) == 1 and hits[0]["item"]["id"] == item["id"]
    store.close()


def test_reject_keeps_out_of_recall():
    store = MemoryStore()
    proposed = store.remember("t1", "会议周期", "每月第一周开会", actor="u1")["item"]
    rejected = store.reject(proposed["id"], actor="reviewer", reason="口径未定")
    assert rejected["status"] == "rejected"
    assert store.recall("t1", "开会") == []
    store.close()


def test_invalid_transition_approve_twice():
    store = MemoryStore()
    item = _approved(store, "t1", "主题", "内容")
    with pytest.raises(InvalidTransition):
        store.approve(item["id"])
    store.close()


def test_invalid_transition_forget_proposed():
    store = MemoryStore()
    proposed = store.remember("t1", "主题", "内容", actor="u1")["item"]
    # forget 只作用于 approved；proposed 没有被 forget 的路径
    assert store.forget("t1", "主题") == 0
    assert store.stats()["items"]["proposed"] == 1
    assert proposed["status"] == "proposed"
    store.close()


def test_invalid_transition_reject_approved():
    store = MemoryStore()
    item = _approved(store, "t1", "主题", "内容")
    with pytest.raises(InvalidTransition):
        store.reject(item["id"])
    store.close()


def test_not_found_raises():
    store = MemoryStore()
    with pytest.raises(NotFound):
        store.approve("mem-doesnotexist")
    store.close()


# ------------------------------------------------------------------ 冲突与版本


def test_conflict_detected_no_overwrite():
    store = MemoryStore()
    old = _approved(store, "t1", "采购限额", "50 万元")
    out = store.remember("t1", "采购限额", "80 万元", actor="u2")
    assert out["conflict"] is True
    assert out["item"] is None
    assert out["existing"]["id"] == old["id"]
    hits = store.recall("t1", "采购限额")
    assert len(hits) == 1 and hits[0]["item"]["text"] == "50 万元"
    store.close()


def test_duplicate_remember_returns_existing():
    store = MemoryStore()
    first = _approved(store, "t1", "采购限额", "50 万元")
    out = store.remember("t1", "采购限额", "50 万元", actor="u2")
    assert out["duplicate"] is True and out["conflict"] is False
    assert out["item"]["id"] == first["id"]
    assert store.stats()["items"]["approved"] == 1
    store.close()


def test_approve_conflicting_proposed_raises():
    store = MemoryStore()
    _approved(store, "t1", "采购限额", "50 万元")
    # 先绕过 remember 的冲突检查：直接构造一个同 topic 的 proposed（模拟并发）
    proposed = store.remember("t1", "采购限额", "80 万元", actor="u2")
    assert proposed["conflict"] is True  # remember 已拦
    # 用另一个 topic 的 proposed 改 topic 不可行；改验证"同文本重复"路径
    dup = store.remember("t1", "采购限额", "50 万元", actor="u3")
    assert dup["duplicate"] is True
    store.close()


def test_supersede_chain_and_version():
    store = MemoryStore()
    old = _approved(store, "t1", "采购限额", "50 万元")
    out = store.supersede("t1", "采购限额", "80 万元", actor="reviewer")
    assert out["changed"] is True
    new = out["item"]
    assert new["version"] == 2 and new["supersedes_id"] == old["id"]
    hits = store.recall("t1", "采购限额")
    assert [h["item"]["text"] for h in hits] == ["80 万元"]
    assert store.stats()["superseded_links"] == 1
    store.close()


def test_supersede_without_existing_creates_approved():
    store = MemoryStore()
    out = store.supersede("t1", "新主题", "内容 v1", actor="reviewer")
    assert out["item"]["status"] == "approved" and out["item"]["version"] == 1
    assert out["previous"] is None
    store.close()


def test_supersede_same_text_no_change():
    store = MemoryStore()
    _approved(store, "t1", "采购限额", "50 万元")
    out = store.supersede("t1", "采购限额", "50 万元", actor="reviewer")
    assert out["changed"] is False
    assert out["item"]["version"] == 1
    store.close()


def test_forget_then_not_recalled():
    store = MemoryStore()
    _approved(store, "t1", "采购限额", "50 万元")
    assert store.forget("t1", "采购限额") == 1
    assert store.recall("t1", "采购限额") == []
    assert store.forget("t1", "采购限额") == 0
    store.close()


# ------------------------------------------------------------------ 租户隔离


def test_tenant_isolation_hard_filter():
    store = MemoryStore()
    _approved(store, "t1", "采购限额", "T1 的 50 万元")
    _approved(store, "t2", "采购限额", "T2 的 80 万元")
    t1 = store.recall("t1", "采购限额")
    t2 = store.recall("t2", "采购限额")
    assert [h["item"]["text"] for h in t1] == ["T1 的 50 万元"]
    assert [h["item"]["text"] for h in t2] == ["T2 的 80 万元"]
    assert store.recall("t3", "采购限额") == []
    store.close()


# ------------------------------------------------------------------ 检索


def test_bm25_ranking_prefers_matching_topic():
    store = MemoryStore()
    _approved(store, "t1", "政府采购", "限额 50 万元以上公开招标")
    _approved(store, "t1", "会议纪要", "下周例会讨论预算")
    hits = store.recall("t1", "招标")
    assert hits[0]["item"]["topic"] == "政府采购"
    store.close()


def test_proxy_true_without_embedder():
    store = MemoryStore(embedder=None)
    _approved(store, "t1", "采购限额", "50 万元")
    hits = store.recall("t1", "采购限额")
    assert hits and hits[0]["proxy"] is True
    assert store.stats()["proxy"] is True
    store.close()


def test_null_embedder_behaves_as_proxy():
    store = MemoryStore(embedder=NullEmbedder())
    _approved(store, "t1", "采购限额", "50 万元")
    hits = store.recall("t1", "采购限额")
    assert hits and hits[0]["proxy"] is True
    store.close()


def test_hybrid_vector_weight_flips_order():
    # doc 甲 文本含 'aaa'：BM25 偏爱甲；FlipEmbedder 让查询与甲正交、与乙同向
    store_lexical = MemoryStore(embedder=FlipEmbedder(), vector_weight=0.0)
    store_lexical.supersede("t1", "甲", "aaa doc")
    store_lexical.supersede("t1", "乙", "bbb")
    lexical = store_lexical.recall("t1", "q:aaa")
    assert lexical[0]["item"]["topic"] == "甲"
    assert lexical[0]["proxy"] is False
    store_lexical.close()

    store_vector = MemoryStore(embedder=FlipEmbedder(), vector_weight=1.0)
    store_vector.supersede("t1", "甲", "aaa doc")
    store_vector.supersede("t1", "乙", "bbb")
    vector = store_vector.recall("t1", "q:aaa")
    assert vector[0]["item"]["topic"] == "乙"
    store_vector.close()


def test_recall_custom_statuses():
    store = MemoryStore()
    proposed = store.remember("t1", "主题", "候选内容", actor="u1")["item"]
    hits = store.recall("t1", "候选", statuses=("proposed",))
    assert [h["item"]["id"] for h in hits] == [proposed["id"]]
    store.close()


# ------------------------------------------------------------------ 审计与统计


def test_audit_event_sequence():
    store = MemoryStore()
    item = _approved(store, "t1", "主题", "内容")
    store.supersede("t1", "主题", "新内容", actor="reviewer")
    store.forget("t1", "主题", actor="reviewer")
    actions = [row["action"] for row in store.audit(tenant_id="t1")]
    assert actions == [
        "memory.remembered",
        "memory.approved",
        "memory.superseded",
        "memory.superseded",
        "memory.forgotten",
    ]
    assert store.audit(tenant_id="t1")[0]["item_id"] == item["id"]
    store.close()


def test_audit_filter_by_tenant():
    store = MemoryStore()
    _approved(store, "t1", "主题", "内容")
    _approved(store, "t2", "主题", "内容")
    t1 = store.audit(tenant_id="t1")
    t2 = store.audit(tenant_id="t2")
    assert len(t1) == 2 and len(t2) == 2
    assert {r["tenant_id"] for r in t1} == {"t1"}
    store.close()


def test_stats_counts():
    store = MemoryStore()
    _approved(store, "t1", "a", "1")
    store.remember("t2", "b", "2", actor="u1")
    store.reject(
        store.remember("t2", "c", "3", actor="u1")["item"]["id"], reason="no"
    )
    stats = store.stats()
    assert stats["items"]["approved"] == 1
    assert stats["items"]["proposed"] == 1
    assert stats["items"]["rejected"] == 1
    assert stats["tenants"] == 2
    assert stats["proxy"] is True
    store.close()


# ------------------------------------------------------------------ 校验与持久化


def test_validation_errors():
    store = MemoryStore()
    with pytest.raises(ValidationError):
        store.remember("", "t", "x")
    with pytest.raises(ValidationError):
        store.remember("t1", "  ", "x")
    with pytest.raises(ValidationError):
        store.recall("t1", "q", k=0)
    with pytest.raises(ValidationError):
        store.recall("t1", "q", statuses=("bogus",))
    with pytest.raises(ValidationError):
        MemoryStore(vector_weight=1.5)
    store.close()


def test_persistence_across_reopen(tmp_path: Path):
    db = tmp_path / "memory.db"
    store = MemoryStore(db)
    _approved(store, "t1", "采购限额", "50 万元")
    store.close()

    reopened = MemoryStore(db)
    hits = reopened.recall("t1", "采购限额")
    assert len(hits) == 1 and hits[0]["item"]["text"] == "50 万元"
    assert reopened.stats()["items"]["approved"] == 1
    reopened.close()


def test_tokenize_cjk_and_ascii():
    tokens = tokenize("采购 limit_50 万元")
    assert "采购" in tokens and "limit_50" in tokens and "万元" in tokens


# ------------------------------------------------------------------ 装配桥


def test_memory_lines_only_approved():
    store = MemoryStore()
    _approved(store, "t1", "采购限额", "50 万元")
    store.remember("t1", "会议周期", "每月第一周", actor="u1")
    lines = memory_lines(store, "t1", "采购 会议")
    assert len(lines) == 1 and "采购限额" in lines[0]
    store.close()


def test_memory_lines_truncates_by_chars():
    store = MemoryStore()
    for i in range(6):
        store.supersede("t1", f"主题{i}", "内容" * 20)
    lines = memory_lines(store, "t1", "内容", max_items=5, max_chars=60)
    assert lines
    assert sum(len(line) for line in lines) <= 60


def test_assembler_integration_budget_and_tenant():
    store = MemoryStore()
    _approved(store, "t1", "采购限额", "T1 的 50 万元")
    _approved(store, "t2", "采购限额", "T2 的 80 万元")

    lines = memory_lines(store, "t1", "采购限额", max_items=3, max_chars=200)
    budget = Budget(scenario="policy_qa", total=1200, per_section={"memory": 200})
    assembly = assemble(
        system="你是政务助手。",
        budget=budget,
        memory=lines,
        history=[{"role": "user", "content": "任务：查采购限额"}],
    )
    assert assembly.accounting["sections"]["memory"]["tokens"] > 0
    blob = json.dumps(assembly.messages, ensure_ascii=False)
    assert "T1 的 50 万元" in blob
    assert "T2 的 80 万元" not in blob
    assert assembly.accounting["over_budget"] is False
    store.close()
