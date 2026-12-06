"use strict";
let updateTarget = null;
const selections = new Map();
function showSelectedFiles() {
  const summary = $("#lib-selection");
  if (summary)
    summary.textContent = selections.size
      ? "已选材料：" +
        Array.from(selections.values(), (x) => x.name + " v" + x.version).join(
          "、",
        )
      : "尚未选择库材料";
}
function composeFromSelection() {
  if (!selections.size) {
    $("#lib-status").textContent = "请先勾选至少一篇 Word 或文本材料";
    return;
  }
  if ($("#scenario-select").value !== "S2") {
    $("#scenario-select").value = "S2";
    renderForm("S2");
  }
  showSelectedFiles();
  $("#form-fields").scrollIntoView();
  $("#doc_type").focus();
}

async function downloadAttachment(url, name) {
  const response = await fetch(url, { headers: authHeaders() });
  if (!response.ok) throw new Error("下载失败，请刷新后核对身份和版本");
  const object = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  const disposition = response.headers.get("Content-Disposition") || "";
  const encoded = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
  link.href = object;
  link.download = encoded ? decodeURIComponent(encoded[1]) : name || "附件";
  link.click();
  setTimeout(() => URL.revokeObjectURL(object), 30000);
}

async function refreshLibrary() {
  const trash = $("#lib-trash").checked;
  const data = await api(
    "/v1/library?" +
      new URLSearchParams({ query: $("#lib-query").value, trash }),
  );
  const host = $("#lib-items");
  host.replaceChildren();
  for (const item of data.items) {
    const row = document.createElement("article");
    row.className = "material-row";
    row.innerHTML = `<strong>${esc(item.name)}</strong> · v${item.current} · ${item.size} 字节`;
    function action(label, run) {
      const actionButton = document.createElement("button");
      actionButton.textContent = label;
      actionButton.onclick = async () => {
        try {
          await run();
        } catch (e) {
          toast(e.message, true);
        }
      };
      row.append(" ", actionButton);
    }
    async function change(kind) {
      await api(`/v1/library/${item.id}/${kind}?expected=${item.current}`, {
        method: "POST",
      });
      await refreshLibrary();
    }
    if (trash) {
      action("恢复", () => change("restore"));
      action("彻底删除", () => {
        if (confirm("彻底删除 " + item.name + "？")) return change("purge");
      });
    } else {
      for (const version of item.versions)
        action("下载 v" + version.version, () =>
          downloadAttachment(
            `/v1/library/${item.id}/versions/${version.version}`,
            version.name,
          ),
        );
      action("更新此文件", () => {
        updateTarget = item;
        $("#lib-target").textContent = `替换「${item.name}」v${item.current}`;
        $("#lib-keep").checked = false;
        $("#lib-save").textContent = "保存更新";
        $("#lib-upload").focus();
      });
      action("移入回收站", () => change("trash"));
      if (/\.(txt|md|text|markdown|docx)$/i.test(item.name)) {
        const label = document.createElement("label"),
          check = document.createElement("input");
        check.type = "checkbox";
        check.checked = selections.has(item.id);
        check.onchange = () => {
          if (check.checked && selections.size >= 3) {
            check.checked = false;
            toast("最多选择三篇材料", true);
            return;
          }
          if (check.checked)
            selections.set(item.id, {
              id: item.id,
              version: item.current,
              name: item.name,
            });
          else selections.delete(item.id);
          showSelectedFiles();
        };
        label.append(check, " 用于 S2 起草");
        row.append(" ", label);
      }
    }
    host.append(row);
  }
  if (!data.items.length) host.textContent = "没有符合条件的文件";
}
function clearUpdate() {
  updateTarget = null;
  $("#lib-upload").value = "";
  $("#lib-keep").checked = false;
  $("#lib-target").textContent = "上传新文件";
  $("#lib-save").textContent = "上传";
}
async function saveLibraryFile() {
  const file = $("#lib-upload").files[0];
  if (!file) throw new Error("先选择本地文件");
  const target = updateTarget;
  const params = new URLSearchParams({ name: file.name });
  if (target) {
    params.set("expected", target.current);
    params.set("keep", $("#lib-keep").checked);
  }
  await api("/v1/library" + (target ? "/" + target.id : "") + "?" + params, {
    method: target ? "PUT" : "POST",
    body: file,
  });
  clearUpdate();
  $("#lib-status").textContent = "已保存 " + file.name;
  await refreshLibrary();
}
document.addEventListener("DOMContentLoaded", () => {
  if (!$("#library")) return;
  for (const [id, event, handler] of [
    ["lib-search", "click", refreshLibrary],
    ["lib-trash", "change", refreshLibrary],
    ["lib-compose", "click", composeFromSelection],
    ["lib-cancel", "click", clearUpdate],
    ["lib-save", "click", saveLibraryFile],
  ]) {
    $("#" + id).addEventListener(event, async () => {
      try {
        await handler();
      } catch (e) {
        toast(e.message, true);
      }
    });
  }
  refreshLibrary().catch((e) => toast(e.message, true));
});
