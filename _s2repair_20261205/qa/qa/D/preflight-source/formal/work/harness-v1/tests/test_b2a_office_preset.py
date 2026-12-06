"""WP13-B2A：DSH 业务 profile 变成「office 岗位」的回归测试。

锁定的四件事（都不启动 DSH、不跑模型）：

1. **profile 工具面**：`biz` profile 开 `agent-instructions` / `skill` /
   `skill-filesystem` / `tool-skill` 与 `tool-ask-user`，同时危险工具
   （fs/bash/pwsh/web/subagent/workflow/goal/plan/plugin-manager…）仍然 `disabled: true`，
   6 个业务 MCP 与 L1/L2 插件仍在；
2. **技能是知识不是执行器**：`dsh/skills/{s1,s2,s3}` 三个 `SKILL.md` 存在、frontmatter 合法、
   正文含检查单/禁区/口径，且**不含** `_INITIAL_STEPS` 那种编号命令脚本；
3. **`biz_read_context` / `biz_task_status` 带 `contract` + `allowed_tools`**（见
   `tests/test_business_mcp.py` 的同名用例，那里用真 HTTP 夹具）；
4. **`setup_home` 在临时 home 生成技能根并通过 `--check`**（含漂移检测与清单清理）。

“为什么开/为什么关”的判据写在 `dsh/profile/cordis.patch.yml` 的注释与 `dsh/README.md` §7；
本文件只锁结果，不重复讲道理。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

setup_home = pytest.importorskip(
    "dsh.setup_home", reason="dsh/ 不在离线包内（SA-2B2 负责打包）"
)

ROOT = Path(setup_home.ROOT)
TEMPLATE = ROOT / "dsh" / "profile" / "cordis.patch.yml"
SKILLS_SRC = ROOT / "dsh" / "skills"

SKILL_NAMES = ("s1-policy-qa", "s2-doc-draft", "s3-minutes")

#: 必须保持关闭的“绕开网关/越界”能力（B2A 不允许为了开技能把它们放回来）。
MUST_STAY_DISABLED = (
    "tool-fs",
    "tool-fs-search",
    "tool-bash",
    "tool-pwsh",
    "tool-jobs",
    "tool-working-directory",
    "tool-web",
    "web",
    "web-search-deepseek",
    "web-deepseek-api",
    "web-fetch-http",
    "tool-subagent",
    "tool-subagent-fork",
    "tool-subagent-control",
    "subagent",
    "subagent-spawn-in-process",
    "subagent-fork-in-process",
    "agent-team",
    "tool-agent-team",
    "tool-workflow",
    "workflow-ptc",
    "ptc-runtime",
    "tool-executor-ptc",
    "plan-mode",
    "tool-todo",
    "goal",
    "goal-round-driver",
    "tool-goal",
    "command-goal",
    "tool-plugin-manager",
)


class _JsLoader(yaml.SafeLoader):
    """把 `!!js` 当字符串读：profile 的运行期表达式不在这里求值。"""


def _js(loader: yaml.Loader, node: yaml.Node) -> str:
    return "!!js " + str(loader.construct_scalar(node))


_JsLoader.add_constructor("tag:yaml.org,2002:js", _js)
_JsLoader.add_constructor("!js", _js)


def profile_rows() -> list[dict]:
    return yaml.load(TEMPLATE.read_text(encoding="utf-8"), Loader=_JsLoader)


def patched() -> dict[str, dict]:
    return {str(row["id"]): row for row in profile_rows() if "id" in row}


def inserted() -> dict[str, dict]:
    rows: dict[str, dict] = {}
    for row in profile_rows():
        for item in row.get("insert") or []:
            rows[str(item.get("id"))] = item
    return rows


def is_disabled(row: dict | None) -> bool:
    return bool(row and row.get("disabled") is True)


# ---------------------------------------------------------------------------
# 1. profile：office 岗位的工具面
# ---------------------------------------------------------------------------
def test_profile_enables_project_instructions() -> None:
    row = patched().get("agent-instructions")
    assert row is not None, "agent-instructions 必须出现在 profile 里（业务契约进上下文）"
    assert not is_disabled(row), "agent-instructions 必须开启"
    config = row.get("config") or {}
    # patch 的 config 是整段替换：maxBytes 必须重述，否则模型上下文没有预算
    assert isinstance(config.get("maxBytes"), int) and config["maxBytes"] > 0
    markers = config.get("projectRootMarkers") or []
    assert "AGENTS.md" in markers, "项目根要认 AGENTS.md（本仓库没有 .git）"
    assert "AGENTS.md" in (config.get("instructionFileCandidates") or [])


def test_profile_enables_skill_triplet() -> None:
    rows = patched()
    assert not is_disabled(rows.get("skill")), "skill 注册表必须开启"
    assert rows.get("skill", {}).get("disabled") is False, "skill 应显式 disabled: false"

    fs = rows.get("skill-filesystem")
    assert fs is not None and not is_disabled(fs)
    config = fs.get("config") or {}
    # 白名单：只扫业务技能根，不把宿主/通用技能混进岗位目录
    assert config.get("includeDefaultRoots") is False
    dirs = config.get("customSkillDirs") or []
    assert len(dirs) == 1, dirs
    assert "GOV_DSH_HOME" in dirs[0] and "/skills" in dirs[0], dirs[0]
    assert config.get("watch") is False

    tool_skill = rows.get("tool-skill")
    assert tool_skill is not None and not is_disabled(tool_skill)
    assert isinstance(
        (tool_skill.get("config") or {}).get("catalogDescriptionMaxLength"), int
    )


def test_profile_inserts_ask_user_and_keeps_no_finalize() -> None:
    rows = inserted()
    ask = rows.get("tool-ask-user")
    assert ask is not None, "tool-ask-user 必须 insert 进来（dsh-base 没有它）"
    assert ask.get("name") == "@deepseek-ai/dsh-tool-ask-user"
    # 没有 answerer 时阻塞式调用立即失败 → 不要配 timed（那会白等超时）
    assert "config" not in ask or (ask["config"] or {}).get("mode") in (None, "legacy")
    text = TEMPLATE.read_text(encoding="utf-8")
    assert "finalize" not in "".join(
        str(row.get("name") or "") for row in rows.values()
    ), "工具面里不允许出现 finalize/approve 一类的写工具"


def test_profile_keeps_dangerous_tools_disabled() -> None:
    rows = patched()
    still_enabled = [name for name in MUST_STAY_DISABLED if not is_disabled(rows.get(name))]
    assert not still_enabled, f"这些能力必须保持 disabled: {still_enabled}"


def test_profile_keeps_business_mcp_and_two_layer_plugins() -> None:
    rows = inserted()
    mcp = rows.get("mcp-business") or {}
    config = mcp.get("config") or {}
    assert config.get("serverName") == "business"
    assert config.get("transport") == "stdio"
    assert "gov-pre-execute" in rows, "L1 确定性闸门不能掉"
    assert "gov-approval" in rows, "L2 审批 answerer 不能掉"


def test_profile_says_why_open_and_why_closed() -> None:
    text = TEMPLATE.read_text(encoding="utf-8")
    assert "`biz` = office 岗位" in text or "biz` = office 岗位" in text
    # 每个开关都要有理由：开/关两组的标题就是评审入口
    assert "3.1 关闭" in text and "3.2 开启" in text
    assert "3.3 开启" in text and "3.4 开启" in text
    # tool-office 是“实测有包但不适合本链路”，必须写明而不是静默缺席
    assert "tool-office" in text and "3.5 未开" in text


def test_profile_overrides_persona_to_office_role() -> None:
    """headless 默认 persona 是 coding agent；业务 profile 必须改成 office 起草岗。"""
    row = patched().get("system-prompt")
    assert row is not None, "persona 是契约四源之一，profile 必须覆盖它"
    prefix = str((row.get("config") or {}).get("personaPrefix") or "")
    assert "{{model}}" in prefix, "保留 headless 的模型名插值口径"
    assert "office" in prefix
    for needle in ("起草", "人做", "编造", "定稿"):
        assert needle in prefix, f"persona 缺铁律：{needle}"


# ---------------------------------------------------------------------------
# 2. 技能：存在、frontmatter 合法、是知识不是执行器
# ---------------------------------------------------------------------------
def skill_text(name: str) -> str:
    return (SKILLS_SRC / name / "SKILL.md").read_text(encoding="utf-8")


def frontmatter(text: str) -> dict:
    assert text.startswith("---\n"), "SKILL.md 必须以 YAML frontmatter 开头"
    head = text.split("---", 2)[1]
    return yaml.safe_load(head) or {}


def test_three_skills_exist_with_valid_frontmatter() -> None:
    for name in SKILL_NAMES:
        path = SKILLS_SRC / name / "SKILL.md"
        assert path.is_file(), f"缺技能文件：{path}"
        meta = frontmatter(path.read_text(encoding="utf-8"))
        assert meta.get("name") == name
        assert str(meta.get("description") or "").strip(), f"{name} 缺 description"
        extra = set(meta) - {
            "name",
            "description",
            "whenToUse",
            "metadata",
            "disable-model-invocation",
            "user-invocable",
        }
        assert not extra, f"{name} frontmatter 有未知键：{sorted(extra)}"
        assert meta.get("whenToUse"), f"{name} 缺 whenToUse（目录只按描述路由）"


def test_skills_carry_shared_business_rules() -> None:
    for name in SKILL_NAMES:
        text = skill_text(name)
        assert "编造" in text, f"{name} 必须写「不得编造」"
        assert "人审" in text or "人工" in text, f"{name} 必须写人审/人工"
        assert "自批" in text, f"{name} 必须写「不得自批」"
        # 修订用 revise，不新建初稿：技能里要能查到这两个工具名
        assert "biz_revision_revise" in text and "biz_draft_write" in text


def test_s2_skill_locks_assembly_and_no_contact() -> None:
    text = skill_text("s2-doc-draft")
    for needle in ("联系方式", "装配器", "主送", "依据", "文号", "妥否，请批示"):
        assert needle in text, f"S2 技能缺：{needle}"


def test_s3_skill_locks_attendee_and_deadline() -> None:
    text = skill_text("s3-minutes")
    for needle in ("参会名单", "逐条", "待定", "YYYY-MM-DD", "责任人"):
        assert needle in text, f"S3 技能缺：{needle}"


def test_s1_skill_locks_verbatim_citation_and_refusal() -> None:
    text = skill_text("s1-policy-qa")
    for needle in ("逐字", "拒答", "doc_id", "quote", "95%"):
        assert needle in text, f"S1 技能缺：{needle}"
    assert "文档外知识" in text


def test_skills_are_knowledge_not_execution_scripts() -> None:
    """技能是“知识”，执行顺序归任务书（B2B 会删掉 `_INITIAL_STEPS`）。"""
    for name in SKILL_NAMES:
        text = skill_text(name)
        # 不写死 DSH 暴露名 + JSON 参数模板（那是任务书 `_INITIAL_STEPS` 的写法）
        assert "mcp__business__" not in text, f"{name} 不应写死 DSH 工具暴露名"
        assert "{{" not in text and "}}" not in text, f"{name} 不应含 prompt 占位符"
        assert "_dsh" not in text, f"{name} 不应携带会话令牌模板"
        assert not re.search(r"^\s*\d+\.\s*调\s*`", text, re.MULTILINE), (
            f"{name} 出现了“逐条编号调用工具”的执行脚本写法"
        )
        assert "DONE" not in text


# ---------------------------------------------------------------------------
# 3. setup_home：把 dsh/skills 同步到 home 的技能根
# ---------------------------------------------------------------------------
def test_setup_home_syncs_skills_into_temp_home(tmp_path, capsys) -> None:
    home = tmp_path / "dsh-home"
    result = setup_home.setup(home)
    skills = result["skills"]
    assert skills["source_present"] is True
    assert skills["files"] == len(SKILL_NAMES)
    assert skills["skills"] == list(SKILL_NAMES)

    for name in SKILL_NAMES:
        target = home / "skills" / name / "SKILL.md"
        assert target.is_file(), f"技能没同步到 home：{target}"
        assert target.read_bytes() == (SKILLS_SRC / name / "SKILL.md").read_bytes()

    manifest = home / "skills" / setup_home.SKILLS_MANIFEST
    assert manifest.is_file()
    listed = setup_home.read_skills_manifest(manifest)
    assert sorted(listed) == sorted(f"{name}/SKILL.md" for name in SKILL_NAMES)

    # 幂等 + --check 通过
    assert all(
        action.startswith("unchanged") for action in setup_home.setup(home)["actions"]
    )
    assert setup_home.main(["--home", str(home), "--check"]) == 0

    capsys.readouterr()
    assert setup_home.main(["--home", str(home), "--check", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["skills"]["skills"] == list(SKILL_NAMES)
    assert payload["skills"]["files"] == len(SKILL_NAMES)


def test_setup_home_detects_skill_drift_and_repairs_it(tmp_path) -> None:
    home = tmp_path / "dsh-home"
    setup_home.setup(home)
    target = home / "skills" / "s2-doc-draft" / "SKILL.md"
    target.write_text(target.read_text(encoding="utf-8") + "\n手工改过\n", encoding="utf-8")

    drift = setup_home.setup(home, check=True)
    assert drift["ok"] is False
    assert any(
        action.startswith("drift") and "s2-doc-draft" in action
        for action in drift["actions"]
    ), drift["actions"]

    setup_home.setup(home)  # 重新部署即修复（内容摘要判据）
    assert setup_home.setup(home, check=True)["ok"] is True
    assert target.read_bytes() == (SKILLS_SRC / "s2-doc-draft" / "SKILL.md").read_bytes()


def test_setup_home_removes_only_managed_stale_skills(tmp_path) -> None:
    """删“上次托管、这次没有”的技能；运维自己塞的文件不动。"""
    home = tmp_path / "dsh-home"
    setup_home.setup(home)
    skills_root = home / "skills"
    stale = skills_root / "old-skill" / "SKILL.md"
    stale.parent.mkdir(parents=True)
    stale.write_text("---\nname: old-skill\ndescription: x\n---\n", encoding="utf-8")
    manual = skills_root / "manual.md"
    manual.write_text("# 运维自己的技能\n", encoding="utf-8")

    manifest = skills_root / setup_home.SKILLS_MANIFEST
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["files"]["old-skill/SKILL.md"] = setup_home.sha256_file(stale)
    manifest.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True), encoding="utf-8")

    drift = setup_home.setup(home, check=True)
    assert drift["ok"] is False
    assert any("old-skill" in action and action.startswith("drift") for action in drift["actions"])

    setup_home.setup(home)
    assert not stale.exists(), "托管清单里的旧技能必须被清掉"
    assert manual.is_file(), "非托管文件不能被删"
    assert setup_home.setup(home, check=True)["ok"] is True
