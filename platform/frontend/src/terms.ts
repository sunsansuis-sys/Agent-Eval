// Change display text only. Grouping, comparisons, downloads and stored plans use the original labels.
export const purchaseNames: Record<string, string> = {
  baseline: '模型自行选方案和下单时机',
  calculator: '程序推荐最低价，模型决定何时下单',
  stop: '模型选方案，核价可行就提示下单',
  candidate: '程序推荐最低价，核价可行就提示下单',
  reference: '程序推荐最低价，核价一致才提示下单',
};

const names: Record<string, string> = {
  基线: '原始方案',
  原生基线: '内置框架原始方案',
  仅计算器: purchaseNames.calculator,
  组合计算器: purchaseNames.calculator,
  仅停止规则: purchaseNames.stop,
  '计算器 + 通用停止': '程序推荐最低价，核价可行就提示下单',
  '计算器 + 条件停止': '程序推荐最低价，按核价结果提示确认或查单',
  '计算器 + 条件停止与状态机': '程序推荐最低价，按核价结果限制下一步操作',
  完整专用规则: '保留全部核价和下单提示',
  移除最优声明: '不说明推荐价已是最低价',
  移除单次限制: '不限制核价次数',
  移除金额条件: '不要求核价与推荐价一致',
  'Prompt v1': '提示模型核对写入结果',
  'Skill v1': '预先加载写入核对步骤',
  Todo: '任务清单',
  Compact: '压缩历史记录',
  StateGraph: '用流程图控制步骤',
  'Plan → Act': '先规划再执行',
  滑动窗口: '只保留最近的记录',
  工具截断: '只保留工具返回内容的开头',
  模型摘要: '让模型把历史写成摘要',
  结构化状态: '按字段保留最新值',
  '结构化状态 + 提交校验': '保留最新值，提交出错时可纠正一次',
  自适应保护: '优先保留最新要求，再按进度分配空间',
  字段检索: '按字段查找原始记录',
  检索与窗口: '相关记录和最近记录各留一半空间',
  '测试驱动修复': '按测试结果修复代码',
  '测试驱动 + 参数校验与收尾': '按测试结果修复，校验工具参数并提醒提交',
  '冷启动恢复': '从订单记录重新查进度',
  检查点恢复: '从上次保存的进度继续',
  冷启动回查: '重启后查订单还原进度',
  周期快照: '每完成一单保存进度',
  逐步检查点: '每步成功后保存进度',
  共享黑板: '各角色共用一份记录',
  角色流水线: '角色依次交接任务',
  双提案仲裁: '两方提案，第三方决定',
  滚动摘要: '每次变更后更新摘要',
  结构化档案: '分用户、分字段记录偏好',
  原策略续跑: '沿用原来的做法继续执行',
  自然续跑: '不做改动继续执行',
  等长干扰: '加入同样长的无关内容',
  补回证据: '补回缺失的关键记录',
};

// Only translate the generated suffix, leaving user-entered names and model IDs alone.
export function batchName(batch: Record<string, any>): string {
  const raw = batch.name;
  const snapshot = batch.snapshot ?? batch;
  const label = snapshot.harness?.label;
  if (typeof raw !== 'string' || !label || !raw.endsWith(' / ' + label)) return raw;
  return raw.slice(0, -label.length) + strategyName(label, snapshot.strategy?.prompt);
}

export function strategyName(label: string, prompt?: string): string {
  const alias = (part: string) => {
    if (part === '计算器 + 停止规则') {
      if (prompt === 'allocation-stop-v1') return purchaseNames.reference;
      if (prompt === 'quote-stop-v2') return purchaseNames.candidate;
      return '推荐最低价并提示何时下单';
    }
    return Object.hasOwn(names, part) ? names[part] : part;
  };
  return label.split(' · ').map((part) =>
    part.startsWith('Native') ? part.split(' + ').map(alias).join(' + ') : alias(part)
  ).join(' · ');
}
