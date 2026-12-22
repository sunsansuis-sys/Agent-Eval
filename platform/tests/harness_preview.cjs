const { chromium } = require('playwright-core');
const assert = require('node:assert');
(async () => {
  const browser = await chromium.launch({ channel: process.env.EVAL_BROWSER || 'chrome', headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 992 } });
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    page.on('response', (r) => {
      if (r.status() >= 400 && r.status() != 401) console.log('error', r.url(), r.status());
    });
    page.setDefaultTimeout(50000);
    const shot = async (name, w = 1440, h = 992) => {
      await page.setViewportSize({ width: w, height: h });
      await page.waitForTimeout(350);
      await page.screenshot({ path: '.local-tmp/' + name + '.png' });
      assert(await page.evaluate(() => document.body.scrollWidth <= innerWidth));
    };
    const click = (name) => page.getByRole('button', { name, exact: true }).first().click();
    await page.goto('http://127.0.0.1:18774/');
    await page.fill('[name=name]', 'testadmin');
    await page.fill('[name=password]', 'temporary-local-test');
    await click('登录工作台');
    await click('Harness 实验室');
    await page.locator('.probe-cards').waitFor();
    await shot('probeCards');
    await page.locator('.m8-demo > summary').click();
    await page.getByLabel('查看逐轮预算').fill('25');
    await page.locator('.m8-demo').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('m8Lab');
    await page.setViewportSize({ width: 390, height: 844 });
    await page.locator('.m8-demo').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('m8Mobile', 390, 844);
    await page.setViewportSize({ width: 1440, height: 992 });
    await page.locator('.m8-demo > summary').click();
    await page.locator('.ctx-demo > summary').click();
    assert.strictEqual(await page.locator('.ctx-arm').count(), 7);
    await page.locator('.ctx-lab').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('contextLab');
    await page.getByLabel('位置热图策略').selectOption('micro');
    await page.locator('.ctx-arm').nth(4).click();
    assert.strictEqual(await page.locator('.ctx-diff [data-ok=false]').count(), 0);
    await page.setViewportSize({ width: 390, height: 844 });
    await page.locator('.ctx-lab').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('contextMobile', 390, 844);
    await page.setViewportSize({ width: 1440, height: 992 });
    await click('配置上下文工程');
    await page.getByLabel(/自适应保护/).check();
    await page.getByLabel(/动态修订/).check();
    await page.getByLabel('对照变量').selectOption('runner');
    await page.getByLabel(/^固定策略/).selectOption('adaptive');
    await click('同步并发布上下文工程集');
    await page.locator('[name=model]').first().check();
    await click('预检实验');
    await page.getByText('确认提交 18 次试验').waitFor();
    await click('返回');
    await page.locator('.adv-demo > summary').click();
    assert.strictEqual(await page.locator('.adv-row').count(), 5);
    await click('动态长程与恢复');
    assert.strictEqual(await page.locator('.adv-row').count(), 3);
    await page.getByLabel('离线案例').selectOption('1');
    await page.locator('.adv-lab').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('advancedLab');
    await page.setViewportSize({ width: 390, height: 844 });
    await page.locator('.adv-lab').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('advancedMobile', 390, 844);
    await page.setViewportSize({ width: 1440, height: 992 });
    for (const [name, count] of [
      ['记忆策略对照', 5],
      ['动态长程与恢复', 3],
      ['协作架构对照', 5],
    ]) {
      await click(name);
      await click('配置' + name);
      assert.strictEqual(await page.locator('.adv-options input:checked').count(), count);
      await page.locator('.adv-options input').first().uncheck();
      await click('同步并发布' + name + '集');
      await page.locator('[name=model]').first().check();
      await click('预检实验');
      await page.getByText('确认提交 ' + (count - 1) * 3 + ' 次试验').waitFor();
      await click('返回');
    }
    await page.locator('.swe-hub summary').click();
    assert.strictEqual(await page.locator('.swe-hub .issue-row').count(), 13);
    await page.locator('.swe-hub').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('verifiedIssues');
    await click('django/django');
    assert.strictEqual(await page.locator('.swe-hub .issue-row').count(), 5);
    await page.setViewportSize({ width: 390, height: 844 });
    await page.locator('.swe-hub').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('verifiedMobile', 390, 844);
    await page.setViewportSize({ width: 1440, height: 992 });
    await page.locator('.swe-hub summary').click();
    await click('配置开源 Issue');
    await page.getByLabel('发布规模').selectOption('13');
    await click('返回');
    await page.locator('.coding-sample > summary').click();
    await click('引入回归');
    await page.locator('.coding-sample').getByText('原有功能回归', { exact: true }).waitFor();
    await page.locator('.coding-sample').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('codingSample');
    await page.setViewportSize({ width: 390, height: 844 });
    await page.locator('.coding-sample').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('codingSampleMobile', 390, 844);
    await page.setViewportSize({ width: 1440, height: 992 });
    await click('遗漏边界');
    await page.locator('.coding-sample').getByText('隐藏用例未通过', { exact: true }).waitFor();
    await page.locator('.coding-sample > summary').click();
    await page.evaluate(() => window.scrollTo(0, 0));
    if (process.env.EVAL_SAMPLE_ONLY === '1') {
      await click('配置上下文工程');
      await page.getByLabel('发布规模').selectOption('1');
      await click('同步并发布上下文工程集');
      await page.locator('[name=model]').first().check();
      await click('预检实验');
      await click('确认提交 7 次试验');
      await page.locator('.ctx-front').waitFor();
      await page.locator('.twin .ctx-diff').first().waitFor();
      await page.locator('.ctx-front').evaluate((el) => el.scrollIntoView({ block: 'start' }));
      await shot('contextFrontier');
      await click('生成对照报告');
      await page.locator('.diagnostics').waitFor();
      await click('Harness 实验室');
      // The preview server fills these rows from the local scripted fixture.
      await click('记忆策略对照');
      await click('配置记忆策略对照');
      await page.getByLabel('发布规模').selectOption('1');
      await click('同步并发布记忆策略对照集');
      await page.locator('[name=model]').first().check();
      await click('预检实验');
      await click('确认提交 5 次试验');
      const table = page.locator('.probe-results.multi');
      await table.getByText('变更提取正确率').waitFor();
      assert.strictEqual(await table.locator('thead th').count(), 6);
      await table.evaluate((el) => el.scrollIntoView({ block: 'start' }));
      await shot('advancedResults');
      await page.locator('.twin .adv-evidence').first().waitFor();
      await click('生成对照报告');
      await page.locator('.diagnostics').waitFor();
      assert.deepStrictEqual(errors, []);
      console.log('Advanced strategies, synthetic report and coding example UI passed');
      return;
    }
    await shot('probeMobile', 390, 844);
    await page.setViewportSize({ width: 1440, height: 992 });
    for (const name of ['跨会话记忆', '长程任务', '多智能体协作']) {
      await click('配置' + name);
      await click('同步并发布' + name + '集');
      await page.locator('[name=model]').first().check();
      await click('预检实验');
      await page.getByText('确认提交 6 次试验').waitFor();
      if (name === '跨会话记忆') await shot('probeForm');
      await click('返回');
    }
    await click('人工复核');
    await page.locator('.review-form').waitFor();
    assert.strictEqual(await page.locator('.review-saved').count(), 0);
    await page.getByText('待复核 90', { exact: true }).waitFor();
    await shot('reviewDesk');
    await shot('reviewMobile', 390, 844);
    await page.setViewportSize({ width: 1440, height: 992 });
    await click('证据不足');
    await page.locator('.review-form textarea').fill('离线界面测试，未独立核验回执。');
    await click('提交并查看自动判定');
    await page.locator('.review-saved').waitFor();
    await page.getByText('待复核 89', { exact: true }).waitFor();
    await click('下一条待复核');
    await page.getByText('提交并查看自动判定', { exact: true }).waitFor();
    await click('返回实验室');
    await click('采购失败与复测');
    await page.locator('.factorial .effectstudy table').waitFor();
    await click('查看 18 对轨迹诊断');
    await page.locator('.diagnostics').waitFor();
    await page.locator('.diagnostics').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('traceAlignment');
    await page.setViewportSize({ width: 390, height: 844 });
    await page.locator('.diagnostics').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('traceAlignmentMobile', 390, 844);
    await page.setViewportSize({ width: 1440, height: 992 });
    assert.strictEqual(await page.locator('.factorial .effectstudy tbody tr').count(), 4);
    await page
      .locator('.factorial section')
      .first()
      .evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('sourcingFactorial');
    await page.locator('.archived-ci summary').click();
    await page.locator('.archived-ci').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    assert.strictEqual(await page.locator('.archived-ci tbody tr').count(), 9);
    await shot('taskIntervals');
    await shot('intervalMobile', 390, 844);
    await page.setViewportSize({ width: 1440, height: 992 });
    await page.locator('.archived-ci summary').click();
    await click('第 3 次');
    await page.locator('.orders button').nth(2).click();
    assert.strictEqual(await page.locator('.factorial .journey .arm').count(), 5);
    assert.strictEqual(await page.locator('.factorial .orders button').count(), 6);
    await page.locator('.journey details summary').nth(2).click();
    await page
      .locator('.factorial section')
      .last()
      .evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('sourcingTrials');
    await shot('sourcingTrialsMobile', 390, 844);
    await page.setViewportSize({ width: 1440, height: 992 });
    await click('查看原三组实验');
    await page.getByText('导出三组证据 ↓').waitFor();
    await page.locator('.procurement .armgrid').first().waitFor();
    await page
      .locator('.procurement section')
      .first()
      .evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('sourcing');
    await page.locator('.orders button').nth(2).click();
    await page.locator('.journey details summary').last().click();
    await page.locator('.journey').scrollIntoViewIfNeeded();
    await shot('sourcingDetail');
    await shot('sourcingMobile', 390, 844);
    await page.setViewportSize({ width: 1440, height: 992 });
    await click('返回我的实验');
    await click('查看 DeepSeek 实测');
    await page.locator('.casegrid').waitFor();
    await page
      .locator('.livecase section')
      .first()
      .evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('labReal');
    await page.locator('.livecase select').selectOption('4');
    await page.locator('.livecase .twin').scrollIntoViewIfNeeded();
    await shot('labEvidence');
    await click('返回我的实验');
    await click('新建实验');
    await click('组件消融');
    await page
      .locator('fieldset input[type="text"], fieldset input:not([type])')
      .first()
      .fill('模拟数据 · 组件消融与框架对照');
    await click('同步并发布 6 题演示集');
    await page.locator('[name=model]').first().check();
    await click('预检实验');
    await page.getByText('确认提交 72 次试验').waitFor();
    await shot('labForm');
    await click('确认提交 72 次试验');
    await page.waitForSelector('.heat');
    await shot('labResult');
    await shot('labMobile', 390, 844);
    await click('复制配置复测');
    await shot('labFormMobile', 390, 844);
    await click('交叉矩阵');
    await page.locator('[name=model]').nth(1).check();
    await click('预检实验');
    await click('确认提交 72 次试验');
    await page.waitForSelector('.heat');
    await page.waitForSelector('.twin .events');
    await shot('labMatrix');
    await page.getByText('运行状态与模型请求明细').click();
    await page.getByText('累计请求耗时').first().waitFor();
    await page.getByText('运行状态与模型请求明细').click();
    await page.locator('.twin').scrollIntoViewIfNeeded();
    await shot('labTrace');
    await page.locator('.twin .events summary').first().click();
    await page.getByText('只看通过判定不同的试验').click();
    await page.locator('.matrix .back').first().click();
    await click('返回实验与复测');
    await page.waitForSelector('.heat');
    await click('新建实验');
    await click('策略优化');
    await click('同步并发布 3 题库存回归集');
    await page.locator('[name=model]').first().check();
    await click('预检实验');
    await click('确认提交 18 次试验');
    await click('生成对照报告');
    await page.getByText('9 对有效样本', { exact: false }).waitFor();
    await page.locator('.signals button').first().click();
    await page.waitForSelector('.twin .events details[open]');
    await page.locator('.economics').scrollIntoViewIfNeeded();
    await shot('labRegression');
    await shot('labRegressionMobile', 390, 844);
    await click('新建实验');
    await click('策略优化');
    await click('同步并发布 6 题采购挑战集');
    await page.locator('[name=model]').first().check();
    await click('预检实验');
    await page.getByText('确认提交 54 次试验').waitFor();
    await page
      .locator('select')
      .filter({ has: page.locator('option[value="allocation_2x2"]') })
      .selectOption('allocation_2x2');
    await click('预检实验');
    await page.getByText('确认提交 72 次试验').waitFor();
    await page.getByText('Native · 仅停止规则', { exact: false }).first().waitFor();
    await click('返回');
    await click('自动出题');
    await page.locator('input[name=development]').fill('2');
    await page.locator('input[name=holdout]').fill('2');
    await click('预览开发题');
    await page.locator('.generated-case').waitFor();
    await page.locator('.generated-case select').selectOption('1');
    await click('发布开发集并封存隐藏集');
    await page.locator('.generated-item').waitFor();
    await page.evaluate(() => window.scrollTo(0, 0));
    await shot('taskGenerator', 1440, 1180);
    await shot('generatorMobile', 390, 844);
    await page.setViewportSize({ width: 1440, height: 992 });
    await click('配置隐藏实验');
    await page.locator('[name=model]').first().check();
    await click('预检实验');
    await page.getByText('隐藏集 · 仅限本次实验').waitFor();
    await click('确认提交 24 次试验');
    await page.getByText('隐藏集 · 仅汇总').waitFor();
    assert.strictEqual(await page.locator('.matrix .back, .twin, .events').count(), 0);
    await click('生成对照报告');
    await page.locator('.auditpanel .confidence').waitFor();
    await page.locator('.auditpanel').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('holdoutSummary');
    await shot('holdoutMobile', 390, 844);
    await page.setViewportSize({ width: 1440, height: 992 });
    await click('自动出题');
    await page.getByText('查看隐藏结果', { exact: true }).waitFor();
    await click('返回实验室');
    await click('配置多智能体协作');
    await page.locator('[name=model]').first().check();
    await click('预检实验');
    await click('确认提交 6 次试验');
    await page.locator('.probe-results').waitFor();
    await page.locator('.probe-results').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('probeResults');
    await page.setViewportSize({ width: 390, height: 844 });
    await page.locator('.probe-results').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('probeResultsMobile', 390, 844);
    assert(
      await page.locator('.probe-results .table-wrap').evaluate((el) => el.scrollWidth <= el.clientWidth),
    );
    await page.locator('.twin .verification').first().waitFor();
    await click('生成对照报告');
    await page.locator('.m5-gates summary').first().click();
    await page.locator('.m5-gates input').first().fill('1');
    await click('模拟门禁');
    await page.getByText('导出含模拟判定的报告 ↓').waitFor();
    await page.locator('.m5-gates').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('gateMobile', 390, 844);
    await page.setViewportSize({ width: 1440, height: 992 });
    await click('从检查点分叉');
    await click('预检分支');
    await page.getByText('确认提交 2 次分支试验').waitFor();
    await page
      .locator('.fork-box fieldset')
      .first()
      .evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('forkPreview');
    await click('确认提交 2 次分支试验');
    await page.getByText('返回源实验').waitFor();
    await click('生成对照报告');
    await page.getByText('分支干预收益').waitFor();
    await click('返回源实验');
    await click('复制配置复测');
    await click('预检实验');
    await page.getByText('确认提交 6 次试验').waitFor();
    await click('返回');
    await click('配置Coding Agent');
    await page.getByLabel('发布规模').selectOption('1');
    await click('同步并发布Coding Agent集');
    await page.locator('[name=model]').first().check();
    await click('预检实验');
    await page.getByText('确认提交 2 次试验').waitFor();
    await shot('codingForm');
    await click('确认提交 2 次试验');
    await page.locator('.twin .code-evidence').first().waitFor();
    assert.strictEqual(await page.locator('.twin .code-evidence').count(), 2);
    await page
      .locator('.twin .code-evidence')
      .first()
      .evaluate((el) => el.scrollIntoView({ block: 'center' }));
    await shot('codingEvidence');
    await page.setViewportSize({ width: 390, height: 844 });
    await page
      .locator('.twin .code-evidence')
      .first()
      .evaluate((el) => el.scrollIntoView({ block: 'center' }));
    await shot('codingEvidenceMobile', 390, 844);
    await click('生成对照报告');
    await page.locator('.diagnostics').waitFor();
    assert.deepStrictEqual(errors, []);
    console.log('Lab UI passed');
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
