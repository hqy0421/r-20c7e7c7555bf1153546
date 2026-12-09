import {
  badge, button, bytes, code, details, el, group, metric, section, table,
} from "./ui.js";

function capCell(team) {
  if (team.limit === null || team.limit === undefined) return "未规定";
  const node = el("span");
  node.textContent = String(team.limit);
  if (team.over) node.append(" ", badge("已超限", "warn"));
  else node.append(" ", badge("余量 " + team.remaining, "good"));
  return node;
}

function teamRows(data) {
  return data.teams.map(team => [
    el("strong", team.owner),
    team.pieces,
    bytes(team.bytes),
    capCell(team),
    team.files.map(path => code(path)).reduce((container, node, index) => {
      if (index) container.append(el("br"));
      container.append(node);
      return container;
    }, el("span")),
  ]);
}

function jointPanel(data) {
  const panel = el("div");
  if (!data.jointFiles.length) {
    panel.append(el("p", "没有由多个团队共同负责的文件；共同负责时每个团队各扣完整一份。", "empty"));
    return panel;
  }
  panel.append(table(
    ["包内文件", "完整字节", "共同责任组", "计账方式"],
    data.jointFiles.map(row => [
      code(row.path),
      bytes(row.bytes),
      row.owners.join("、"),
      badge("每组各扣 1 件 / 完整字节", "warn"),
    ]),
    "",
  ));
  return panel;
}

function crossCheckPanel(crossCheck) {
  const owners = new Set([
    ...Object.keys(crossCheck.memberBasis || {}),
    ...Object.keys(crossCheck.creditBasis || {}),
  ]);
  const rows = [...owners].sort().map(owner => [
    el("strong", owner),
    (crossCheck.memberBasis?.[owner] || []).length,
    (crossCheck.creditBasis?.[owner] || []).length,
    crossCheck.agree
      ? badge("两账一致", "good")
      : badge("两账不符", "warn"),
  ]);
  const panel = el("div");
  panel.append(group(
    "row",
    crossCheck.agree ? badge("实收文件账与来源凭证账一致", "good")
      : badge("两种独立算回结果不一致", "warn"),
  ));
  panel.append(table(
    ["责任组", "按实收成员去重", "按来源凭证行", "核对"],
    rows,
    "没有可核对的团队记录。",
  ));
  for (const diff of crossCheck.differences || []) {
    panel.append(details(
      "差异明细 · " + diff.owner,
      el("p", "仅成员账：" + (diff.memberOnly.join("、") || "无")),
      el("p", "仅凭证账：" + (diff.creditOnly.join("、") || "无")),
    ));
  }
  return panel;
}

export function renderOccupancy(data, edition, actions) {
  const root = section("版次 " + edition + " · 责任组出件占用账");
  root.append(group(
    "metrics",
    metric("去重实收文件", data.distinctFiles),
    metric("团队×文件计费份次", data.chargePairs),
    metric("共同负责文件", data.jointFiles.length),
  ));
  if ((data.breaches || []).length) {
    root.append(table(
      ["阻断判据", "责任组", "证据"],
      data.breaches.map(item => [
        badge("team-capacity", "warn"),
        code(item.subject),
        code(item.detail),
      ]),
      "",
    ));
  }
  root.append(el("h3", "每组实际出件（同一文件多入口使用只扣一次）"));
  root.append(table(
    ["责任组", "实际出件 / 件", "完整副本字节", "合同上限 / 余量", "计入的包内文件"],
    teamRows(data),
    "该版次没有团队归属记录。",
  ));
  root.append(el("h3", "共同负责文件"));
  root.append(jointPanel(data));
  root.append(el("h3", "独立双账核对"));
  root.append(crossCheckPanel(data.crossCheck || {agree: true}));
  const contractCaps = data.contract?.teamCapacity || data.teamCapacity || data.limits || {};
  if (Object.keys(contractCaps).length) {
    root.append(details(
      "合同每组出件上限",
      code(JSON.stringify(contractCaps, null, 2)),
    ));
  }
  root.append(group(
    "row",
    button("返回来源凭证", () => actions.receipt(edition)),
    button("查看入口占用", () => actions.footprint(edition)),
  ));
  return root;
}
